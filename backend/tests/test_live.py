"""The public /live totals for the website's dashboard (#430)."""

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from artlens_ai import embedding
from artlens_api import activity, live, main
from conftest import test_settings as base_settings

INSTALL = "3f2a9c1e-1111-4222-8333-444455556666"
NOW = datetime(2026, 12, 22, 15, 0, 0)
PHONE = f'install={INSTALL} model="iPhone 13" app=1.0.0 ip=192.168.68.105'


def scan(result="match", ms=100, at=NOW) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S} event=scan result={result} artwork=met:436535 status=200 ms={ms} {PHONE}\n"


def error(status, path="scan", at=NOW, key="ok") -> str:
    fields = f'reason="photo unreadable" path={path} status={status} ms=2 key={key}'
    return f"{at:%Y-%m-%d %H:%M:%S} event=error {fields} {PHONE}\n"


@pytest.fixture
def folder(clients):
    logs = clients["ai"].data_dir / "logs"
    logs.mkdir()
    return logs


def write(path, lines, at=NOW):
    path.write_text("".join(lines))
    os.utime(path, (at.timestamp(), at.timestamp()))


def today(clients):
    return live.today(clients["ai"].data_dir, NOW)


# ---------- the totals ----------


def test_counts_todays_scans_their_match_rate_and_times(clients, folder):
    lines = [scan("match", ms) for ms in range(1, 16)]
    lines += [scan("candidates", ms) for ms in range(16, 19)] + [scan("no_match", ms) for ms in (19, 20)]
    write(folder / "api.log", lines)
    totals = today(clients)
    assert (totals["scans"], totals["match_rate"], totals["errors"]) == (20, 0.75, 0)
    assert (totals["p50_ms"], totals["p95_ms"]) == (10, 19)


def test_one_scan_too_few_leaves_out_the_rate_and_the_times(clients, folder):
    write(folder / "api.log", [scan()] * (live.MIN_SCANS - 1) + [error(422)] * 5)
    totals = today(clients)
    assert (totals["scans"], totals["errors"]) == (live.MIN_SCANS - 1, 5)
    assert (totals["match_rate"], totals["p50_ms"], totals["p95_ms"]) == (None, None, None)


def test_only_today_counts_across_the_log_and_its_backups(clients, folder):
    midnight = NOW.replace(hour=0)
    write(folder / "api.log.2", [scan(at=NOW - timedelta(days=2))], NOW - timedelta(days=2))
    write(folder / "api.log.1", [scan(at=midnight - timedelta(seconds=1)), scan(at=midnight)])
    write(folder / "api.log", [scan()])
    assert today(clients)["scans"] == 2


def test_errors_are_failed_scans_with_a_key_and_server_errors(clients, folder):
    lines = [error(422), error(429), error(503, key="none"), error(404, path="image")]
    lines += [error(status, key="none") for status in (400, 401, 413, 422, 429)]
    write(folder / "api.log", lines)
    assert today(clients)["errors"] == 3


def test_lines_that_are_not_the_logs_are_skipped(clients, folder):
    write(folder / "api.log", ["2026-12-22 event=scan \n", "noise\n", scan(ms="x"), scan()])
    assert today(clients)["scans"] == 1


def test_no_log_yet_is_zero_scans(clients):
    totals = today(clients)
    assert (totals["scans"], totals["errors"], totals["match_rate"]) == (0, 0, None)


def test_a_log_that_rotates_away_mid_read_is_skipped(clients, folder, monkeypatch):
    write(folder / "api.log", [scan()])
    monkeypatch.setattr(live.team, "log_files", lambda _dir: [folder / "gone.log", folder / "api.log"])
    assert today(clients)["scans"] == 1


def test_times_carry_their_time_zone(clients):
    totals = today(clients)
    assert datetime.fromisoformat(totals["updated_at"]) == NOW.astimezone()
    assert datetime.fromisoformat(totals["since"]) == NOW.replace(hour=0).astimezone()


def test_the_lines_the_api_really_writes_are_counted(clients, folder, caplog):
    """The real log format, so a change to it can't silently empty the dashboard."""
    headers = {"x-device-model": "x event=error path=scan status=500 y", "x-install-id": INSTALL}
    request = SimpleNamespace(
        headers=headers,
        client=SimpleNamespace(host="10.0.0.9"),
        url=SimpleNamespace(path="/v1/scan"),
        state=SimpleNamespace(scan=("match", "met:1", "vector, nearest from vector+light"), stages={}, api_key_id=1),
    )
    with caplog.at_level(logging.INFO, logger="artlens.activity"):
        activity.record(request, 200, 0.0)
        activity.record(request, 422, 0.0)
    write(folder / "api.log", [f"{NOW:%Y-%m-%d %H:%M:%S} {message}\n" for message in caplog.messages])
    totals = today(clients)
    assert (totals["scans"], totals["errors"]) == (1, 1)


# ---------- the endpoint ----------


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(main, "_live", {"checked_at": -float("inf"), "body": None})
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(main, "_now", lambda: clock.now)
    return clock


@pytest.fixture
def in_use(monkeypatch):
    monkeypatch.setattr(main, "_artlens_status", lambda _clients: {"in_use": True})


def test_anyone_gets_the_totals_and_nothing_private(client, folder, clock, in_use):
    now = datetime.now()
    write(folder / "api.log", [scan(at=now)] * 25 + [error(422, at=now)], now)
    response = client.get("/live")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "since", "updated_at", "scans", "errors", "match_rate", "p50_ms", "p95_ms", "min_scans", "model"
    }  # fmt: skip
    assert body["model"] == {"name": "ArtLens-1", "version": embedding.MODEL_SHA256[:12]}
    text = json.dumps(body)
    for private in (INSTALL, INSTALL[:8], "iPhone", "192.168", "436535", "unreadable", "1.0.0"):
        assert private not in text


def test_no_model_in_use_is_said(client, clock, monkeypatch):
    monkeypatch.setattr(main, "_artlens_status", lambda _clients: {"in_use": False})
    assert client.get("/live").json()["model"] is None


def test_many_requests_read_the_log_once_per_cache_window(client, clock, in_use, monkeypatch):
    runs = []
    monkeypatch.setattr(main.live, "today", lambda *_: runs.append(clock.now) or {"scans": len(runs)})
    for now in (1000.0, 1000.0 + main.LIVE_CACHE_SECONDS - 0.01):
        clock.now = now
        assert [client.get("/live").json()["scans"] for _ in range(10)] == [1] * 10
    clock.now = 1000.0 + main.LIVE_CACHE_SECONDS
    assert client.get("/live").json()["scans"] == 2
    assert len(runs) == 2


def test_a_request_during_a_refresh_gets_the_last_answer_at_once(client, clock, in_use):
    first = client.get("/live").json()
    clock.now += main.LIVE_CACHE_SECONDS
    with main._live_lock:
        assert client.get("/live").json() == first


def test_a_request_during_the_very_first_refresh_waits_for_it(client, clock, in_use):
    main._live_lock.acquire()
    threading.Timer(0.2, main._live_lock.release).start()
    assert client.get("/live").status_code == 200


def test_a_failure_is_a_plain_503_and_is_not_rerun_on_every_request(client, clock, in_use, monkeypatch, caplog):
    runs = []

    def broken(*_):
        runs.append(1)
        raise RuntimeError("/srv/secret/path")

    monkeypatch.setattr(main.live, "today", broken)
    with caplog.at_level(logging.ERROR):
        for _ in range(5):
            response = client.get("/live")
            assert response.status_code == 503
            assert "secret" not in response.text
    assert len(runs) == 1
    assert "secret" not in caplog.text
    monkeypatch.undo()


def test_the_dashboards_own_calls_are_not_in_the_activity_log_or_the_ceiling(client, clock, in_use, monkeypatch):
    monkeypatch.setattr(main.activity, "record", lambda *_: pytest.fail("logged"))
    monkeypatch.setattr(main, "REQUESTS_PER_MINUTE", 0)
    assert client.get("/live").status_code == 200


def test_the_website_may_read_it(client, clock, in_use):
    site = "https://image-regonization.vercel.app"
    main.app.dependency_overrides[main.get_settings] = lambda: base_settings().model_copy(update={"cors_origins": site})
    response = client.get("/live", headers={"Origin": site})
    assert response.headers["access-control-allow-origin"] == site
