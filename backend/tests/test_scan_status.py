"""GET /status/scans, the yes or no an uptime monitor turns into an email (#374)."""

import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from artlens_api import live, main
from conftest import test_settings as base_settings
from pydantic import ValidationError
from test_live import INSTALL, NOW, PHONE, error, scan, write

ROOT = Path(__file__).resolve().parents[2]
OK, DEGRADED = (200, {"status": "ok"}), (503, {"status": "degraded"})


@pytest.fixture
def folder(clients):
    logs = clients["ai"].data_dir / "logs"
    logs.mkdir()
    return logs


def well(clients, lines, folder, **settings):
    write(folder / "api.log", lines)
    return live.scans_go_well(clients["ai"].data_dir, NOW, base_settings().model_copy(update=settings))


def uploaded(ms, body) -> str:
    fields = f"stages=decode:9 parts=body:{body},unpack:3,match:190 photo=w:1024"
    return f"{NOW:%Y-%m-%d %H:%M:%S} event=scan result=match artwork=met:1 status=200 ms={ms} {fields} {PHONE}\n"


# ---------- the rule ----------


@pytest.mark.parametrize(("missed", "expected"), [(10, True), (11, False)])
def test_more_than_half_missed_is_not_well(clients, folder, missed, expected):
    lines = [scan("no_match")] * (missed - 5) + [scan("candidates")] * 5 + [scan()] * (20 - missed)
    assert well(clients, lines, folder) is expected


def test_scans_the_server_failed_are_misses_and_refused_ones_are_not(clients, folder):
    assert well(clients, [error(500)] * 11 + [scan()] * 9, folder) is False
    refused = [error(status) for status in (401, 413, 415, 422, 429)] * 20
    assert well(clients, refused + [error(500, path="image")] * 20 + [scan()] * 20, folder) is True


@pytest.mark.parametrize(("ms", "expected"), [(2000, True), (2001, False)])
def test_the_slowest_five_percent_over_two_seconds_is_not_well(clients, folder, ms, expected):
    assert well(clients, [scan(ms=ms)] * 20, folder) is expected


def test_one_slow_scan_is_not_a_slow_server(clients, folder):
    assert well(clients, [scan(ms=100)] * 19 + [scan(ms=9000)], folder) is True


def test_the_photos_upload_does_not_count(clients, folder):
    assert well(clients, [uploaded(9000, 8500)] * 20, folder) is True
    assert well(clients, [uploaded(9000, 500)] * 20, folder) is False


@pytest.mark.parametrize("bad", [scan("no_match"), scan(ms=9000), error(503)])
def test_too_few_scans_are_not_judged(clients, folder, bad):
    assert well(clients, [bad] * 19, folder) is True
    assert well(clients, [bad] * 20, folder) is False


def test_only_the_last_day_counts_across_midnight_and_the_backups(clients, folder):
    old, recent = NOW - timedelta(hours=24, seconds=1), NOW - timedelta(hours=24)
    write(folder / "api.log.1", [scan("no_match", at=old)] * 30 + [scan("no_match", at=recent)] * 10)
    assert well(clients, [scan("no_match")] * 9, folder) is True
    assert well(clients, [scan("no_match")] * 10, folder) is False


def test_new_good_scans_end_the_alert(clients, folder):
    assert well(clients, [scan("no_match", ms=9000)] * 200 + [scan()] * 50, folder) is True


def test_no_log_or_noise_in_it_is_well(clients, folder):
    assert live.scans_go_well(clients["ai"].data_dir, NOW, base_settings()) is True
    assert well(clients, ["noise event=scan result=no_match x ms=9000 \n", "\n"] * 50, folder) is True


def test_the_limits_can_be_changed(clients, folder):
    lines = [scan("no_match", ms=3000)] * 6 + [scan(ms=3000)] * 4
    limits = {"scan_alert_min_scans": 10, "scan_alert_miss_rate": 0.6, "scan_alert_p95_ms": 3000}
    assert well(clients, lines, folder, **limits) is True
    assert well(clients, lines, folder, **limits | {"scan_alert_miss_rate": 0.5}) is False
    assert well(clients, lines, folder, **limits | {"scan_alert_p95_ms": 2999}) is False


@pytest.mark.parametrize(
    "wrong",
    [{"scan_alert_hours": 0}, {"scan_alert_min_scans": 51}, {"scan_alert_miss_rate": 0}, {"scan_alert_p95_ms": 1}],
)
def test_limits_that_make_no_sense_stop_the_start(wrong):
    with pytest.raises(ValidationError):
        type(base_settings())(**(base_settings().model_dump() | wrong), _env_file=None)


def test_the_limits_are_the_same_everywhere():
    """One definition: the Prometheus alert, the dashboard's minimum, .env.example and the defaults agree."""
    settings = base_settings()
    alert = re.search(r"SlowScans.*?\[15m\]\)\)\) > ([\d.]+)", (ROOT / "infra/metrics/alerts.yml").read_text(), re.S)
    assert settings.scan_alert_p95_ms == float(alert[1]) * 1000
    assert settings.scan_alert_min_scans == live.MIN_SCANS
    example = dict(re.findall(r"^(SCAN_ALERT_\w+)=(\S+)$", (ROOT / ".env.example").read_text(), re.M))
    names = [name for name in type(settings).model_fields if name.startswith("scan_alert_")]
    assert {name: float(example.pop(name.upper())) for name in names} == {n: getattr(settings, n) for n in names}
    assert not example


# ---------- the endpoint ----------


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(main, "_scans", {"checked_at": -float("inf"), "well": True})
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(main, "_now", lambda: clock.now)
    return clock


def answer(client):
    response = client.get("/status/scans")
    assert response.headers["cache-control"] == "no-store"
    return response.status_code, response.json()


def test_anyone_gets_yes_or_no_and_nothing_else(client, folder, clock):
    now = datetime.now()
    write(folder / "api.log", [scan(at=now)] * 25, now)
    assert answer(client) == OK
    write(folder / "api.log", [scan("no_match", ms=9000, at=now)] * 25, now)
    clock.now += main.STATUS_CACHE_SECONDS
    response = client.get("/status/scans")
    assert (response.status_code, response.json()) == DEGRADED
    sent = response.text + str(response.headers)
    for private in (INSTALL[:8], "iPhone", "192.168", "9000", "no_match", "slow"):
        assert private not in sent


def test_a_quiet_server_is_ok(client, clock):
    assert answer(client) == OK


def test_many_requests_read_the_log_once_per_cache_window(client, clock, monkeypatch):
    runs = []
    monkeypatch.setattr(main.live, "scans_go_well", lambda *_: runs.append(1) or len(runs) > 1)
    for now in (1000.0, 1000.0 + main.STATUS_CACHE_SECONDS - 0.01):
        clock.now = now
        assert [answer(client) for _ in range(10)] == [DEGRADED] * 10
    clock.now = 1000.0 + main.STATUS_CACHE_SECONDS
    assert answer(client) == OK
    assert len(runs) == 2


def test_a_log_that_cannot_be_read_is_ok_and_is_not_retried_at_once(client, clock, monkeypatch, caplog):
    runs = []

    def broken(*_):
        runs.append(1)
        raise RuntimeError("/srv/secret/path")

    monkeypatch.setattr(main.live, "scans_go_well", broken)
    with caplog.at_level(logging.ERROR):
        assert [answer(client) for _ in range(5)] == [OK] * 5
    assert len(runs) == 1
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_a_request_during_a_refresh_gets_the_last_answer_at_once(client, clock, monkeypatch):
    monkeypatch.setattr(main.live, "scans_go_well", lambda *_: pytest.fail("waited for the refresh"))
    main._scans["well"] = False
    with main._scans_lock:
        assert answer(client) == DEGRADED


def test_a_refresh_does_not_clear_the_last_answer_while_it_reads(client, clock, monkeypatch):
    seen = []
    monkeypatch.setattr(main.live, "scans_go_well", lambda *_: seen.append(main._scans["well"]) or True)
    main._scans["well"] = False
    assert answer(client) != DEGRADED
    assert seen == [False]  # what another request got during the refresh


def test_bad_scans_never_make_status_fail(client, folder, clock, monkeypatch):
    now = datetime.now()
    write(folder / "api.log", [scan("no_match", at=now)] * 25, now)
    monkeypatch.setattr(main, "_status", {"checked_at": -float("inf"), "healthy": False})
    monkeypatch.setattr(main, "CHECKS", {})
    assert answer(client) == DEGRADED
    assert client.get("/status").status_code == 200


def test_it_is_not_in_the_activity_log_or_the_request_ceiling(client, clock, monkeypatch):
    monkeypatch.setattr(main.activity, "record", lambda *_: pytest.fail("logged"))
    monkeypatch.setattr(main, "REQUESTS_PER_MINUTE", 0)
    assert answer(client) == OK
