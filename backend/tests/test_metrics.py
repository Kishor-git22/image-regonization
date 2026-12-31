"""The Prometheus numbers (#532): right counts, nothing personal, and never on the public API."""

import re
import socket
import urllib.request
from pathlib import Path

import pytest
from artlens_ai.search import Result
from artlens_api import main, metrics
from artlens_api.config import Settings
from artlens_api.main import app
from conftest import test_settings as make_settings
from helpers_api import make_image
from prometheus_client import generate_latest
from pydantic import ValidationError

PHONE = {"X-Install-Id": "3f2a9c1e-1111", "X-Device-Model": "iPhone 13", "X-App-Version": "1.0.0"}


def _value(name: str, **labels: str) -> float:
    return metrics.registry.get_sample_value(name, labels) or 0.0


def _scan(client, headers):
    return client.post("/v1/scan", headers=headers, files={"image": ("p.jpg", make_image())})


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _read(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as answer:
        return answer.read().decode()


def test_a_scan_is_counted_with_its_result_and_times(client, auth, no_match):
    before = _value("artlens_scans_total", result="no_match")
    seconds = _value("artlens_scan_seconds_count", result="no_match")
    parts = _value("artlens_scan_part_seconds_count", part="match")
    assert _scan(client, auth).status_code == 200
    assert _value("artlens_scans_total", result="no_match") == before + 1
    assert _value("artlens_scan_seconds_count", result="no_match") == seconds + 1
    assert _value("artlens_scan_part_seconds_count", part="match") == parts + 1


def test_each_matching_stage_is_timed_in_seconds():
    count = _value("artlens_scan_stage_seconds_count", stage="words")
    total = _value("artlens_scan_stage_seconds_sum", stage="words")
    metrics.observe_scan("match", 300, {"match": 250.0}, {"words": 80.0})
    assert _value("artlens_scan_stage_seconds_count", stage="words") == count + 1
    assert _value("artlens_scan_stage_seconds_sum", stage="words") - total == pytest.approx(0.08)


def test_a_refused_scan_is_an_error_and_not_a_result(client, no_match):
    before = _value("artlens_requests_total", kind="scan", status="401")
    results = sum(_value("artlens_scans_total", result=r) for r in ("match", "candidates", "no_match"))
    assert _scan(client, {"X-API-Key": "wrong"}).status_code == 401
    assert _value("artlens_requests_total", kind="scan", status="401") == before + 1
    assert results == sum(_value("artlens_scans_total", result=r) for r in ("match", "candidates", "no_match"))


def test_the_public_api_never_serves_the_metrics(client, auth):
    for path in ("/metrics", "/metrics/", "/v1/metrics"):
        assert client.get(path).status_code == 404
        assert client.get(path, headers=auth).status_code == 404
    assert not [route.path for route in app.routes if "metrics" in getattr(route, "path", "")]


def test_the_metrics_hold_nothing_personal(client, auth, monkeypatch):
    monkeypatch.setattr(main.search, "search", lambda *_: Result(status="no_match", confidence=0.0, route="words"))
    _scan(client, auth | PHONE)
    client.get("/v1/artworks/met:436535/image", headers=auth | PHONE)
    text = generate_latest(metrics.registry).decode()
    for private in ("3f2a9c1e", "iPhone", "met:", "testclient", auth["X-API-Key"]):
        assert private not in text
    assert set(re.findall(r'(\w+)="', text)) <= {"kind", "status", "result", "part", "stage", "le"}


def test_the_metrics_have_a_port_of_their_own_and_it_closes():
    port = _free_port()
    stop = metrics.serve(make_settings().model_copy(update={"metrics_port": port}))
    try:
        assert "artlens_scans_total" in _read(port)
    finally:
        stop()
    with pytest.raises(OSError):
        _read(port)


def test_a_busy_metrics_port_does_not_stop_the_api(caplog):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        metrics.serve(make_settings().model_copy(update={"metrics_port": port}))()
    assert f"cannot open 127.0.0.1:{port}" in caplog.text


def test_failures_count_from_the_first_one_after_a_restart():
    text = generate_latest(metrics.registry).decode()
    for status in ("500", "503"):
        assert f'artlens_requests_total{{kind="scan",status="{status}"}}' in text
    for result in ("match", "candidates", "no_match"):
        assert f'artlens_scans_total{{result="{result}"}}' in text


def test_a_slow_upload_is_not_the_servers_time():
    total = _value("artlens_scan_server_seconds_sum")
    metrics.observe_scan("match", 5300, {"body": 5000.0, "match": 250.0}, {})
    assert _value("artlens_scan_server_seconds_sum") - total == pytest.approx(0.3)


def test_the_dashboard_and_alerts_only_ask_for_metrics_the_api_has():
    folder = Path(__file__).parents[2] / "infra" / "metrics"
    asked = (folder / "grafana/dashboards/scans.json").read_text() + (folder / "alerts.yml").read_text()
    served = set(re.findall(r"^(artlens_\w+?)(?:\{| )", generate_latest(metrics.registry).decode(), re.MULTILINE))
    for metric in metrics.registry.collect():  # a metric with labels has no line before its first use
        ends = ["_total"] if metric.type == "counter" else ["_bucket", "_sum", "_count"]
        served |= {metric.name + end for end in ends}
    names = set(re.findall(r"\bartlens_\w+", asked))
    assert names and names <= served


def test_an_empty_metrics_port_is_off():
    assert Settings(**_required(), metrics_port="").metrics_port == 0


def test_the_metrics_are_off_unless_a_port_is_set(monkeypatch):
    monkeypatch.setattr(metrics, "start_http_server", lambda *_, **__: pytest.fail("started"))
    metrics.serve(make_settings())()


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "172.31.0.5", "8.8.8.8", "example.org", ""])  # noqa: S104
def test_the_metrics_refuse_an_address_others_can_reach(host):
    with pytest.raises(ValidationError, match="METRICS_HOST"):
        Settings(**_required(), metrics_host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "172.17.0.1"])
def test_the_metrics_accept_this_machines_own_addresses(host):
    assert Settings(**_required(), metrics_host=host).metrics_host == host


def _required() -> dict:
    return {
        "_env_file": None,
        "postgres_db": "db",
        "api_postgres_password": "a",
        "valkey_password": "v",
        "valkey_api_password": "w",
    }
