"""The read-only team endpoints (#304): team keys only, allow-listed fields, bounded reads."""

from datetime import datetime, timedelta

import pytest
from artlens_ai.api_keys import hash_key
from artlens_api import keys, main, team
from artlens_api.config import get_settings
from artlens_api.main import app
from conftest import test_settings as base_settings
from helpers_api import GALLERY_API_KEY, TEST_API_KEY

TEAM_KEY = "m" * 43
SITE = "https://image-regonization.vercel.app"
ENDPOINTS = ["/v1/team/scans", "/v1/team/calls", "/v1/team/slowest", "/v1/team/devices", "/v1/team/openapi.json"]
INSTALL = "3f2a9c1e-1111-4222-8333-444455556666"


@pytest.fixture(autouse=True)
def team_keys(monkeypatch):
    """The team key store: TEAM_KEY is team key 7. Tests may revoke it."""
    store = {hash_key(TEAM_KEY): 7}
    monkeypatch.setattr(main, "find_team_key", lambda _settings, digest: store.get(digest))
    keys.clear_cache()
    team.clear_cache()
    yield store
    keys.clear_cache()
    team.clear_cache()


@pytest.fixture
def member():
    return {"X-Team-Key": TEAM_KEY}


def _ago(now: datetime, **delta) -> str:
    return (now - timedelta(**delta)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def log(clients):
    """An activity log with a backup: two scans, an error, an image read and a new device."""
    now = datetime.now()
    folder = clients["ai"].data_dir / "logs"
    folder.mkdir()
    (folder / "api.log.1").write_text(
        f'{_ago(now, days=3)} device=new install={INSTALL} model="iPhone 13" app=1.0.0 ip=192.168.68.105\n'
        f"{_ago(now, days=3)} event=scan result=match artwork=met:1 status=200 ms=300 stages=decode:9 "
        f'route=artlens_fast install={INSTALL} model="iPhone 13" app=1.0.0 ip=192.168.68.105\n'
    )
    (folder / "api.log").write_text(
        "not an activity line\n"
        f'{_ago(now, hours=2)} event=error reason="photo too large" path=scan status=413 ms=4 '
        f"install={INSTALL} model=Pixel app=1.1.0 ip=10.0.0.9\n"
        f"{_ago(now, hours=1)} event=scan result=no_match artwork=- status=200 ms=500 stages=- "
        "install=unknown model=unknown app=1.1.0 ip=10.0.0.9\n"
        f"{_ago(now, minutes=5)} event=image status=200 ms=20 install={INSTALL} model=Pixel app=1.1.0 ip=10.0.0.9\n"
    )
    return folder


# ---------- who may read ----------


@pytest.mark.parametrize("path", ENDPOINTS)
def test_a_team_key_opens_every_team_endpoint(client, member, log, path):
    assert client.get(path, headers=member).status_code == 200


@pytest.mark.parametrize("path", ENDPOINTS)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Team-Key": "wrong" * 9},
        {"X-Team-Key": ""},
        {"X-Team-Key": "k" * (keys.MAX_KEY_LENGTH + 1)},
        {"X-Team-Key": TEST_API_KEY},  # an install's scan key
        {"X-Team-Key": GALLERY_API_KEY},  # a gallery's upload key
        {"X-API-Key": TEST_API_KEY},  # the right header for scans, not for the team
    ],
)
def test_anything_but_a_team_key_is_refused(client, path, headers):
    response = client.get(path, headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or missing team key"}


@pytest.mark.parametrize("path", ENDPOINTS)
def test_a_team_key_in_the_url_is_never_read(client, path):
    assert client.get(f"{path}?x_team_key={TEAM_KEY}&x-team-key={TEAM_KEY}").status_code == 401


def test_a_revoked_team_key_stops_working(client, member, log, team_keys):
    assert client.get("/v1/team/calls", headers=member).status_code == 200
    team_keys.clear()  # revoked in the database
    keys.clear_cache()  # the cache would otherwise keep it for up to CACHE_SECONDS
    assert client.get("/v1/team/calls", headers=member).status_code == 401


def test_a_team_key_cannot_scan_or_read_the_catalogue(client):
    assert client.get("/v1/galleries", headers={"X-API-Key": TEAM_KEY}).status_code == 401


def test_a_cached_install_key_is_never_taken_for_a_team_key(client, auth):
    assert client.get("/v1/galleries", headers=auth).status_code != 401  # now in the install cache
    assert client.get("/v1/team/calls", headers={"X-Team-Key": TEST_API_KEY}).status_code == 401


def test_each_team_key_has_a_read_limit(client, member, log, clients):
    clients["valkey"].counts = {}
    for _ in range(main.TEAM_READS_PER_MINUTE):
        assert client.get("/v1/team/calls", headers=member).status_code == 200
    assert client.get("/v1/team/calls", headers=member).status_code == 429


def test_the_key_store_down_refuses_everyone(client, member, monkeypatch):
    import psycopg

    def down(*_):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(main, "find_team_key", down)
    assert client.get("/v1/team/calls", headers=member).status_code == 503


def test_team_answers_are_never_cached(client, member, log):
    assert client.get("/v1/team/scans", headers=member).headers["cache-control"] == "no-store"


# ---------- what they show ----------


def test_scans_are_newest_first_with_only_the_allowed_fields(client, member, log):
    scans = client.get("/v1/team/scans", headers=member).json()["scans"]
    assert [s["result"] for s in scans] == ["no_match", "error", "match"]
    assert set(scans[0]) == {"at", "result", "artwork", "reason", "status", "ms", "stages", "route", "app", "install"}
    assert scans[1] | {"at": None} == {
        "at": None, "result": "error", "artwork": None, "reason": "photo too large", "status": 413,
        "ms": 4, "stages": None, "route": None, "app": "1.1.0", "install": "3f2a9c1e",
    }  # fmt: skip
    assert scans[2]["artwork"] == "met:1" and scans[2]["stages"] == "decode:9"
    assert scans[2]["route"] == "artlens_fast"  # which path answered (#269)
    assert scans[0]["route"] is None  # a line logged before routes were recorded
    assert scans[0]["install"] is None  # "unknown" is not shown as an install


def test_no_ip_or_phone_model_ever_leaves_the_team_endpoints(client, member, log):
    for path in ["/v1/team/scans", "/v1/team/calls", "/v1/team/slowest", "/v1/team/devices"]:
        text = client.get(path, headers=member).text
        for private in ("192.168", "10.0.0.9", "iPhone", "Pixel", INSTALL):
            assert private not in text, (path, private)


@pytest.mark.parametrize(
    ("query", "results"),
    [
        ("result=match", ["match"]),
        ("result=error", ["error"]),
        ("app=1.0.0", ["match"]),
        ("limit=1", ["no_match"]),
    ],
)
def test_scan_filters(client, member, log, query, results):
    scans = client.get(f"/v1/team/scans?{query}", headers=member).json()["scans"]
    assert [s["result"] for s in scans] == results


def test_scans_by_date(client, member, log):
    today = datetime.now().date()
    recent = client.get(f"/v1/team/scans?since={today - timedelta(days=1)}", headers=member).json()["scans"]
    assert "match" not in [s["result"] for s in recent]
    old = client.get(f"/v1/team/scans?until={today - timedelta(days=2)}", headers=member).json()["scans"]
    assert [s["result"] for s in old] == ["match"]


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        f"limit={team.MAX_ROWS + 1}",
        "result=everything",
        "since=yesterday",
        "app=1.0;drop",
        "app=" + "1" * 21,
    ],
)
def test_bad_filters_are_refused(client, member, log, query):
    assert client.get(f"/v1/team/scans?{query}", headers=member).status_code == 422


def test_scans_never_return_more_than_the_cap(clients):
    now = datetime.now()
    log = [{"at": now, "event": "scan", "result": "match"}] * (team.MAX_ROWS + 50)
    assert len(team.scans(log, limit=10_000)) == team.MAX_ROWS


def test_calls_per_kind_with_errors_and_times(client, member, log):
    body = client.get("/v1/team/calls?window=24h", headers=member).json()
    assert body["window"] == "24h"
    by_kind = {row["endpoint"]: row for row in body["calls"]}
    assert by_kind["scan"] == {
        "endpoint": "scan", "calls": 2, "errors": 1, "errors_by_reason": {"photo too large": 1},
        "p50_ms": 252, "p95_ms": 475, "routes": {},
    }  # fmt: skip
    assert by_kind["image"]["calls"] == 1 and by_kind["image"]["p50_ms"] == 20
    week = {row["endpoint"]: row for row in client.get("/v1/team/calls?window=7d", headers=member).json()["calls"]}
    assert week["scan"]["calls"] == 3  # the backup log counts too
    assert week["scan"]["routes"] == {"artlens_fast": 1}  # lines from before routes count no path


def test_a_route_with_a_comma_and_spaces_reads_back_whole():
    line = (
        '2026-12-15 10:00:00 event=scan result=no_match status=200 ms=9 route="vector, nearest from vector+light" app=1'
    )
    assert team.parse(line)["route"] == "vector, nearest from vector+light"


def test_each_path_is_counted_under_one_label_with_zero_fast_answers():
    now = datetime.now()
    at = _ago(now, minutes=5)
    log = [
        team.parse(f"{at} event=scan result=match status=200 ms=90 route=vector"),
        team.parse(f'{at} event=scan result=no_match status=200 ms=900 route="vector, nearest from vector+light"'),
        team.parse(f"{at} event=scan result=match status=200 ms=400 route=vector+light"),
        team.parse(f"{at} event=error reason=busy path=scan status=503 ms=4"),
    ]
    (scan,) = team.calls(log, "24h", now)
    assert scan["calls"] == 4
    assert scan["routes"] == {"vector": 2, "vector+light": 1}  # no artlens_fast key: zero fast answers


def test_calls_refuse_an_unknown_window(client, member):
    assert client.get("/v1/team/calls?window=1y", headers=member).status_code == 422


def test_slowest_scans_come_first_with_where_the_time_went(client, member, clients):
    now = datetime.now()
    folder = clients["ai"].data_dir / "logs"
    folder.mkdir()
    (folder / "api.log").write_text(
        f"{_ago(now, days=6)} event=scan result=match artwork=met:1 status=200 ms=1620 "
        f"stages=decode:9,verify:240,words:95 parts=body:910,match:600,reply:4 photo=w:1024 "
        f"install={INSTALL} model=Pixel app=1.2.0 ip=10.0.0.9\n"
        f"{_ago(now, hours=2)} event=scan result=no_match artwork=- status=200 ms=2400 stages=wide:1500 "
        "parts=body:300,match:2000 install=unknown model=unknown app=unknown ip=10.0.0.9\n"
        f"{_ago(now, hours=1)} event=scan result=match artwork=met:2 status=200 ms=90 stages=- app=1.0.0 ip=10.0.0.9\n"
        f"{_ago(now, minutes=5)} event=error reason=busy path=scan status=503 ms=9000 app=1.2.0 ip=10.0.0.9\n"
        f"{_ago(now, minutes=4)} event=image status=200 ms=8000 app=1.2.0 ip=10.0.0.9\n"
        f"{_ago(now, days=8)} event=scan result=match artwork=met:3 status=200 ms=7000 app=1.2.0 ip=10.0.0.9\n"
    )
    body = client.get("/v1/team/slowest", headers=member).json()
    assert body["window"] == "7d"
    # Not in the list: a failed scan, an image read, and a scan from before the window.
    assert [scan["ms"] for scan in body["scans"]] == [2400, 1620, 90]
    assert body["scans"][1] | {"at": None} == {
        "at": None, "ms": 1620, "part": "body", "part_ms": 910, "stage": "verify", "stage_ms": 240,
        "result": "match", "artwork": "met:1", "app": "1.2.0", "install": "3f2a9c1e",
    }  # fmt: skip
    assert (body["scans"][0]["part"], body["scans"][0]["stage"]) == ("match", "wide")
    assert [body["scans"][0][name] for name in ("artwork", "app", "install")] == [None, None, None]
    old = body["scans"][2]  # logged before the times were recorded
    assert [old[name] for name in ("part", "part_ms", "stage", "stage_ms")] == [None] * 4

    day = client.get("/v1/team/slowest?window=24h&limit=1", headers=member).json()["scans"]
    assert [scan["ms"] for scan in day] == [2400]


@pytest.mark.parametrize("query", ["window=1y", "limit=0", "limit=51"])
def test_slowest_refuses_bad_values(client, member, query):
    assert client.get(f"/v1/team/slowest?{query}", headers=member).status_code == 422


def test_devices_new_and_active(client, member, log):
    body = client.get("/v1/team/devices", headers=member).json()
    assert len(body["new_installs"]) == 30
    assert sum(day["count"] for day in body["new_installs"]) == 1
    assert body["active_24h"] == 1 and body["active_7d"] == 1


def test_with_no_log_yet_every_endpoint_answers_empty(client, member):
    assert client.get("/v1/team/scans", headers=member).json() == {"scans": []}
    assert client.get("/v1/team/calls", headers=member).json()["calls"] == []
    assert client.get("/v1/team/slowest", headers=member).json()["scans"] == []
    assert client.get("/v1/team/devices", headers=member).json()["active_7d"] == 0


def test_the_openapi_document_lists_the_api_for_the_team_only(client, member):
    spec = client.get("/v1/team/openapi.json", headers=member).json()
    assert "/v1/scan" in spec["paths"] and "/v1/team/scans" in spec["paths"]
    assert client.get("/openapi.json").status_code == 404  # the public one stays off


# ---------- the log reader ----------


@pytest.mark.parametrize(
    "line",
    ["", "garbage", "2026-13-40 99:99:99 event=scan", "2026-11-12 16:40:02", "2026-11-12 16:40:02 no fields here"],
)
def test_lines_that_are_not_activity_lines_are_skipped(line):
    assert team.parse(line) is None


def test_a_quoted_value_keeps_its_spaces():
    entry = team.parse('2026-11-12 16:40:09 event=error reason="wrong API key" status=401')
    assert entry == {
        "at": datetime(2026, 11, 12, 16, 40, 9),
        "event": "error",
        "reason": "wrong API key",
        "status": "401",
    }


def test_only_the_log_and_its_backups_are_read_oldest_first(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    for name in ["api.log", "api.log.1", "api.log.3", "api.log.9", "other.log"]:
        (folder / name).write_text("")
    assert [p.name for p in team.log_files(tmp_path)] == ["api.log.3", "api.log.1", "api.log"]


# ---------- browsers ----------


def test_the_dashboard_site_may_send_the_team_key(client):
    app.dependency_overrides[get_settings] = lambda: base_settings().model_copy(update={"cors_origins": SITE})
    preflight = {"Origin": SITE, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "x-team-key"}
    response = client.options("/v1/team/scans", headers=preflight)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == SITE
    assert "access-control-allow-credentials" not in response.headers
    other = client.options("/v1/team/scans", headers={**preflight, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


# ---------- review follow-ups ----------


def test_the_per_ip_lookup_limit_also_guards_team_keys(client, clients):
    for n in range(main.KEY_LOOKUPS_PER_MINUTE):
        assert client.get("/v1/team/calls", headers={"X-Team-Key": f"guess-{n:04d}" * 4}).status_code == 401
    assert client.get("/v1/team/calls", headers={"X-Team-Key": "guess-last" * 4}).status_code == 429


def test_since_after_until_gives_no_scans(client, member, log):
    today = datetime.now().date()
    query = f"since={today}&until={today - timedelta(days=1)}"
    assert client.get(f"/v1/team/scans?{query}", headers=member).json() == {"scans": []}


def test_date_filters_include_both_end_days():
    day = datetime(2026, 12, 1, 23, 59, 59)
    log = [{"at": day, "event": "scan", "result": "match"}]
    assert len(team.scans(log, since=day.date(), until=day.date())) == 1


class Clock:
    """A stand-in for time.monotonic that tests move forward by hand."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(keys.time, "monotonic", fake)
    monkeypatch.setattr(team.time, "monotonic", fake)
    return fake


def test_a_team_key_is_cached_for_team_cache_seconds_and_an_install_key_for_longer(clock):
    lookups = []

    def find(digest):
        lookups.append(digest)
        return 7

    assert keys.key_id(TEAM_KEY, find, team=True) == 7
    assert keys.key_id(TEAM_KEY, find) == 7  # the install pool is separate: its own lookup
    assert len(lookups) == 2
    clock.now += keys.TEAM_CACHE_SECONDS - 0.5
    keys.key_id(TEAM_KEY, find, team=True)
    keys.key_id(TEAM_KEY, find)
    assert len(lookups) == 2  # both still cached
    clock.now += 1  # just past the team time
    keys.key_id(TEAM_KEY, find, team=True)
    assert len(lookups) == 3  # the team key is looked up again
    keys.key_id(TEAM_KEY, find)
    assert len(lookups) == 3  # the install entry still lives for CACHE_SECONDS
    clock.now += keys.CACHE_SECONDS
    keys.key_id(TEAM_KEY, find)
    assert len(lookups) == 4


def test_a_miss_in_one_pool_is_never_a_miss_in_the_other(clock):
    assert keys.key_id(TEAM_KEY, lambda _d: None, team=True) is None  # a team miss is remembered
    assert keys.key_id(TEAM_KEY, lambda _d: 3) == 3  # but the install pool still looks it up
    keys.clear_cache()
    assert keys.key_id(TEAM_KEY, lambda _d: None) is None  # an install miss is remembered
    assert keys.key_id(TEAM_KEY, lambda _d: 7, team=True) == 7  # but the team pool still looks it up


def test_a_revoked_team_key_works_until_the_team_cache_time_then_gets_401(client, member, log, team_keys, clock):
    assert client.get("/v1/team/calls", headers=member).status_code == 200
    team_keys.clear()  # revoked in the database; the cache is not cleared
    clock.now += keys.TEAM_CACHE_SECONDS - 0.5
    assert client.get("/v1/team/calls", headers=member).status_code == 200
    clock.now += 1
    assert client.get("/v1/team/calls", headers=member).status_code == 401


def test_team_lookups_have_their_own_per_second_budget(clock):
    for n in range(keys.MAX_LOOKUPS_PER_SECOND):
        keys.key_id(f"bad-team-key-{n:04d}", lambda _d: None, team=True)
    with pytest.raises(keys.TooManyLookups):
        keys.key_id("one-more-team-key", lambda _d: None, team=True)
    assert keys.key_id(TEST_API_KEY, lambda _d: 1) == 1  # the app's lookups are untouched


def test_the_log_is_parsed_once_while_it_does_not_change(clients, log, monkeypatch):
    calls = []
    real = team.parse
    monkeypatch.setattr(team, "parse", lambda line: calls.append(line) or real(line))
    first = team.entries(clients["ai"].data_dir)
    parsed = len(calls)
    assert team.entries(clients["ai"].data_dir) is first
    assert len(calls) == parsed  # the second call parsed nothing
    with (log / "api.log").open("a") as handle:
        handle.write(f"{_ago(datetime.now(), seconds=1)} event=image status=200 ms=5\n")
    assert len(team.entries(clients["ai"].data_dir)) == len(first) + 1  # a change is read at once


def test_the_parsed_log_is_read_again_once_the_cache_time_passes(clients, log, clock, monkeypatch):
    calls = []
    real = team.parse
    monkeypatch.setattr(team, "parse", lambda line: calls.append(line) or real(line))
    team.entries(clients["ai"].data_dir)
    parsed = len(calls)
    clock.now += team.CACHE_SECONDS - 0.5
    team.entries(clients["ai"].data_dir)
    assert len(calls) == parsed  # unchanged and within the time: not read again
    clock.now += 1
    team.entries(clients["ai"].data_dir)
    assert len(calls) == 2 * parsed  # unchanged but the time passed: read again


def test_a_log_file_that_disappears_between_calls_is_dropped(clients, log, clock):
    before = team.entries(clients["ai"].data_dir)
    (log / "api.log.1").unlink()  # rotated away
    after = team.entries(clients["ai"].data_dir)  # the files changed, so it is read again at once
    assert len(after) == len(before) - 2


def test_a_log_file_that_rotates_away_mid_read_is_skipped(clients, log, monkeypatch):
    real_open = type(log).open

    def vanishing(path, *args, **kwargs):
        if path.name == "api.log.1":
            raise FileNotFoundError(path)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(type(log), "open", vanishing)
    found = team.entries(clients["ai"].data_dir)
    assert found and all(entry["at"] > datetime.now() - timedelta(days=1) for entry in found)


def test_the_team_dashboards_own_reads_are_not_counted(client, member, log):
    now = datetime.now()
    with (log / "api.log").open("a") as handle:
        handle.write(f"{_ago(now, seconds=3)} event=team status=200 ms=9 install=aaaaaaaa-0000 app=web ip=1.2.3.4\n")
        handle.write(
            f'{_ago(now, seconds=2)} event=error reason="wrong API key" path=team status=401 ms=1 install=bbbbbbbb\n'
        )
    team.clear_cache()
    kinds = {row["endpoint"] for row in client.get("/v1/team/calls", headers=member).json()["calls"]}
    assert "team" not in kinds and "other" not in kinds
    assert client.get("/v1/team/devices", headers=member).json()["active_24h"] == 1  # only the app's install


def test_a_team_request_is_logged_as_team(client, member, log, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="artlens.activity"):
        client.get("/v1/team/calls", headers=member)
        client.get("/v1/team/calls", headers={"X-Team-Key": "wrong" * 9})
    lines = [record.getMessage() for record in caplog.records]
    assert any(line.startswith("event=team status=200") for line in lines)
    assert any("event=error" in line and "path=team status=401" in line for line in lines)


def test_percentiles_of_no_one_and_many_values():
    assert team.percentile([], 0.5) is None
    assert team.percentile([7], 0.5) == 7 and team.percentile([7], 0.95) == 7
    values = list(range(1, 101))  # 1..100
    assert team.percentile(values, 0.5) == 50
    assert team.percentile(values, 0.95) == 95
    assert team.percentile([10, 20, 30], 0.5) == 20


def test_a_request_line_without_ms_counts_as_a_call_but_not_in_the_times():
    now = datetime.now()
    log = [
        {"at": now, "event": "error", "path": "scan", "reason": "server error"},  # no ms=
        {"at": now, "event": "scan", "result": "match", "ms": "40"},
    ]
    (row,) = team.calls(log, "24h", now + timedelta(seconds=1))
    assert row["calls"] == 2 and row["errors"] == 1 and row["p50_ms"] == 40 and row["p95_ms"] == 40
    only_errors = team.calls(log[:1], "24h", now + timedelta(seconds=1))
    assert only_errors[0]["p50_ms"] is None and only_errors[0]["p95_ms"] is None


def test_an_install_announced_again_after_a_restart_is_new_only_once():
    now = datetime(2026, 12, 10, 12, 0)
    log = [
        {"at": now - timedelta(days=40), "device": "new", "install": INSTALL},  # installed long ago
        {"at": now - timedelta(days=2), "device": "new", "install": INSTALL},  # restart
        {"at": now - timedelta(hours=1), "device": "new", "install": INSTALL},  # another worker
        {"at": now - timedelta(hours=1), "device": "new", "install": "aaaaaaaa-new-phone"},
        {"at": now - timedelta(hours=1), "device": "new", "install": "aaaaaaaa-new-phone"},
    ]
    body = team.devices(log, now)
    assert sum(day["count"] for day in body["new_installs"]) == 1  # only the new phone, once
    assert body["new_installs"][-1] == {"date": "2026-12-10", "count": 1}
