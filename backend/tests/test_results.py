"""What is new on the public dashboard before a merge (#434): GET /updates and POST /v1/results."""

import json
import logging
import multiprocessing
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from artlens_ai import eval as evaluation
from artlens_ai import speed
from artlens_ai.api_keys import hash_key
from artlens_api import github, main, ratelimit, results
from artlens_api.config import get_settings
from conftest import test_settings as base_settings
from helpers_api import GALLERY_API_KEY, TEST_API_KEY

RESULTS_KEY = "r" * 43
TEAM_KEY = "m" * 43
CHECKS = {"state": "passed", "at": "2026-12-31T09:56:39Z"}
RELEASE = {"tag": "v1.85.0", "date": "2026-12-31"}


def ago(**time) -> str:
    return f"{datetime.now(UTC) - timedelta(**time):%Y-%m-%dT%H:%M:%SZ}"


def eval_run(**changes) -> dict:
    run = {"kind": "test", "source": "eval", "at": ago(hours=1), "scans": 1600, "p50_ms": 98.7, "p95_ms": 1309.3}
    return run | {"recall": 0.937, "wrong": 0, "artworks": 10046} | changes


def phone_run(**changes) -> dict:
    return {"kind": "test", "source": "phone", "at": ago(hours=1), "scans": 12, "p50_ms": 227, "p95_ms": 378} | changes


def model_test(**changes) -> dict:
    counts = {"photos": 1400, "right": 1311, "sure": 1262, "wrong": 1, "unknown_photos": 200, "unknown_wrong": 0}
    unseen = {"unseen_photos": 197, "unseen_right": 187}
    return {
        "kind": "model",
        "name": "dinov3-strong",
        "at": ago(hours=1),
        **counts,
        **unseen,
        "verdict": "same",
        "baseline_at": "2026-12-22T08:43:50Z",
    } | changes


@pytest.fixture(autouse=True)
def results_keys(monkeypatch):
    """The results keys' own table. Tests may add or revoke."""
    store = {hash_key(RESULTS_KEY): 1}
    monkeypatch.setattr(main, "find_results_key", lambda _settings, digest: store.get(digest))
    return store


@pytest.fixture
def stored(clients):
    def read() -> list[dict]:
        path = clients["ai"].data_dir / results.FILE
        return json.loads(path.read_text()) if path.exists() else []

    return read


def send(client, body, key: str | None = RESULTS_KEY, **headers):
    if key is not None:
        headers["X-Results-Key"] = key
    if isinstance(body, bytes):
        return client.post("/v1/results", content=body, headers={"Content-Type": "application/json"} | headers)
    return client.post("/v1/results", json=body, headers=headers)


# ---------- sending a result ----------


@pytest.mark.parametrize("make", [eval_run, phone_run, model_test])
def test_a_valid_result_is_stored_and_shown_to_anyone(client, stored, make):
    body = make()
    answer = send(client, body)
    assert (answer.status_code, answer.json()) == (201, {"status": "stored"})
    [row] = stored()
    assert body.items() <= row.items()
    [seen] = client.get("/updates").json()["results"]
    assert body.items() <= seen.items()
    assert seen.get("label") == ("DINOv3 strong" if make is model_test else None)


@pytest.mark.parametrize("key", [None, "", "wrong" * 8, "x" * 257, TEST_API_KEY, GALLERY_API_KEY, TEAM_KEY])
def test_without_a_results_key_nothing_is_stored(client, stored, monkeypatch, key):
    monkeypatch.setattr(main, "find_team_key", lambda _s, digest: 1 if digest == hash_key(TEAM_KEY) else None)
    answer = send(client, eval_run(), key)
    assert (answer.status_code, answer.json()) == (401, {"detail": "Invalid or missing results key"})
    assert stored() == []


@pytest.mark.parametrize("header", ["X-API-Key", "X-Team-Key", "Authorization"])
def test_the_key_counts_only_in_its_own_header(client, stored, header):
    assert send(client, eval_run(), None, **{header: RESULTS_KEY}).status_code == 401
    assert client.post(f"/v1/results?key={RESULTS_KEY}", json=eval_run()).status_code == 401
    assert stored() == []


def test_with_no_results_key_made_nobody_can_send(client, stored, results_keys):
    results_keys.clear()
    assert send(client, eval_run()).status_code == 401
    assert stored() == []


def test_a_revoked_key_stops_at_once(client, stored, results_keys):
    assert send(client, eval_run()).status_code == 201
    results_keys.clear()
    assert send(client, model_test()).status_code == 401
    assert len(stored()) == 1


def test_a_results_key_opens_nothing_else(client):
    assert client.get("/v1/galleries", headers={"X-API-Key": RESULTS_KEY}).status_code == 401


def test_a_key_store_that_is_down_refuses(client, stored, monkeypatch, caplog):
    def down(*_):
        raise psycopg.OperationalError("password=secret")

    monkeypatch.setattr(main, "find_results_key", down)
    assert send(client, eval_run()).status_code == 503
    assert stored() == []
    assert "secret" not in caplog.text and RESULTS_KEY not in caplog.text


def test_the_key_is_looked_up_by_its_hash_and_never_logged(client, clients, monkeypatch, caplog):
    asked = []
    monkeypatch.setattr(main, "find_results_key", lambda _s, digest: asked.append(digest) or 1)
    with caplog.at_level(logging.DEBUG):
        send(client, eval_run())
        send(client, {"kind": RESULTS_KEY})
    assert set(asked) == {hash_key(RESULTS_KEY)}
    assert RESULTS_KEY not in caplog.text
    assert RESULTS_KEY not in str(clients["valkey"].counts)
    assert RESULTS_KEY not in (clients["ai"].data_dir / results.FILE).read_text()


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        None,
        "test",
        {"kind": "other"},
        eval_run(note="<script>alert(1)</script>"),
        eval_run(source="<b>eval</b>"),
        eval_run(source="demo"),
        eval_run(scans=0),
        eval_run(scans=100_001),
        eval_run(scans="1600"),
        eval_run(scans=True),
        eval_run(p50_ms=0),
        eval_run(p50_ms=2000),
        eval_run(p95_ms=600_001),
        eval_run(recall=1.01),
        eval_run(recall=-0.1),
        eval_run(recall=None),
        eval_run(wrong=-1),
        eval_run(wrong=1601),
        eval_run(artworks=0),
        phone_run(recall=0.9),
        eval_run(at="yesterday"),
        eval_run(at=ago(hours=1) + "\n"),
        eval_run(at="2026-02-31T00:00:00Z"),
        eval_run(at=ago(days=31)),
        eval_run(at=ago(hours=-1)),
        {key: value for key, value in eval_run().items() if key != "at"},
        model_test(name="<img src=x onerror=alert(1)>"),
        model_test(name="gpt"),
        model_test(label="My model"),
        model_test(right=1401),
        model_test(sure=1312),
        model_test(wrong=300),
        model_test(unknown_wrong=2),
        model_test(unseen_right=198),
        model_test(unseen_photos=1401),
        model_test(verdict="great"),
        {key: value for key, value in model_test().items() if key != "verdict"},
        {key: value for key, value in model_test().items() if key != "baseline_at"},
        model_test(verdict=None),
        model_test(baseline_at=None),
        model_test(baseline_at="yesterday"),
    ],
)
def test_a_result_that_makes_no_sense_is_refused(client, stored, body):
    assert send(client, body).status_code == 422
    assert stored() == []


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_numbers_json_does_not_have_are_refused(client, stored, number):
    body = json.dumps(eval_run()).replace("98.7", number).encode()
    answer = send(client, body)
    assert (answer.status_code, type(answer.json()["detail"])) == (422, str)  # the value is not repeated back
    assert stored() == []


@pytest.mark.parametrize("key", [None, RESULTS_KEY])
def test_broken_json_is_refused(client, stored, key):
    assert send(client, b'{"kind": ', key).status_code in (401, 422)
    assert stored() == []


def test_an_oversized_result_is_refused_declared_or_not(client, stored):
    big = json.dumps(eval_run(note="x" * main.MAX_RESULT_BYTES)).encode()
    assert send(client, big).status_code == 413
    headers = {"X-Results-Key": RESULTS_KEY, "Content-Type": "application/json"}
    chunks = (big[i : i + 1000] for i in range(0, len(big), 1000))
    assert client.post("/v1/results", content=chunks, headers=headers).status_code == 413
    assert stored() == []


def test_a_key_can_send_only_so_many_an_hour(client, monkeypatch):
    monkeypatch.setattr(main, "RESULTS_PER_HOUR", 2)
    assert [send(client, eval_run()).status_code for _ in range(3)] == [201, 201, 429]


def test_guessing_keys_is_limited_per_network(client, monkeypatch):
    monkeypatch.setattr(main, "KEY_LOOKUPS_PER_MINUTE", 2)
    assert [send(client, eval_run(), "w" * 43).status_code for _ in range(3)] == [401, 401, 429]


def test_a_full_disk_is_a_503_and_keeps_the_old_results(client, stored, monkeypatch):
    send(client, eval_run())

    def full(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(results.Path, "replace", full)
    assert send(client, model_test()).status_code == 503
    assert len(stored()) == 1


# ---------- what is kept ----------


def test_the_same_result_sent_again_replaces_the_first(client, stored):
    at = ago(hours=2)
    send(client, eval_run(at=at, wrong=1))
    send(client, eval_run(at=at, wrong=0))
    send(client, phone_run(at=at))
    assert [(row["source"], row["wrong"]) for row in stored()] == [("eval", 0), ("phone", None)]


def test_only_the_newest_test_of_a_model_is_kept(client, stored):
    send(client, model_test(at=ago(hours=1), right=1310))
    late = send(client, model_test(at=ago(hours=5), right=1300))
    assert (late.status_code, late.json()) == (409, {"detail": "Not stored: newer results are already shown"})
    send(client, model_test(name="dinov2-strong"))
    assert sorted((row["name"], row["right"]) for row in stored()) == [("dinov2-strong", 1311), ("dinov3-strong", 1310)]


def test_only_the_newest_test_runs_are_kept_oldest_first(client, clients):
    now = datetime.now(UTC)
    for hours in range(results.KEEP_TESTS + 3):
        results.save(clients["ai"].data_dir, results.TestResult(**phone_run(at=ago(hours=hours))), now)
    shown = [row["at"] for row in client.get("/updates").json()["results"]]
    assert len(shown) == results.KEEP_TESTS and shown == sorted(shown)
    assert shown[-1] >= ago(minutes=1)
    assert send(client, phone_run(at=ago(hours=results.KEEP_TESTS + 1))).status_code == 409
    assert [row["at"] for row in client.get("/updates").json()["results"]] == shown


def _save_from_another_worker(folder, name, start):
    load = results._load
    results._load = lambda *args: (load(*args), time.sleep(0.02))[0]  # time for the others to get in between
    start.wait(60)
    for minutes in range(5):
        result = results.ModelResult(**model_test(name=name, at=ago(minutes=5 - minutes)))
        results.save(folder, result, datetime.now(UTC))


def test_results_sent_to_several_workers_at_once_are_all_kept(tmp_path):
    processes = multiprocessing.get_context("spawn")  # nothing shared, like the API's workers
    start = processes.Event()
    workers = [processes.Process(target=_save_from_another_worker, args=(tmp_path, m, start)) for m in results.MODELS]
    for worker in workers:
        worker.start()
    start.set()
    for worker in workers:
        worker.join(60)
    assert [worker.exitcode for worker in workers] == [0] * len(workers)
    assert {row["name"] for row in results.shown(tmp_path, datetime.now(UTC))} == set(results.MODELS)


def test_old_and_damaged_rows_are_never_shown(client, clients):
    rows = [eval_run(), eval_run(at=ago(days=31)), model_test(name="<b>x</b>"), "x", None, {"kind": "test"}]
    (clients["ai"].data_dir / results.FILE).write_text(json.dumps(rows))
    assert [row["at"] for row in client.get("/updates").json()["results"]] == [rows[0]["at"]]


@pytest.mark.parametrize("content", ["{broken", "{}", "null", '"x"'])
def test_a_damaged_file_shows_nothing_and_the_next_result_repairs_it(client, clients, content):
    (clients["ai"].data_dir / results.FILE).write_text(content)
    assert client.get("/updates").json()["results"] == []
    assert send(client, eval_run()).status_code == 201
    assert len(client.get("/updates").json()["results"]) == 1


def test_a_file_that_cannot_be_read_is_no_results(client, clients):
    (clients["ai"].data_dir / results.FILE).mkdir()
    answer = client.get("/updates")
    assert (answer.status_code, answer.json()["results"]) == (200, [])


# ---------- GitHub ----------


class FakeGitHub:
    """Answers like GitHub's API and counts what was asked."""

    def __init__(self):
        self.asked: list[str] = []
        self.runs: object = {"workflow_runs": [self.run()]}
        self.jobs: object = {
            "jobs": [{"name": "4 · Tests", "conclusion": "failure"}, {"name": "CI status", "conclusion": "failure"}]
        }
        self.release: object = {"tag_name": "v1.85.0", "published_at": "2026-12-31T10:12:07Z", "body": "notes"}
        self.answer = None  # replaces every answer when set

    @staticmethod
    def run(conclusion="success", at="2026-12-31T09:56:39Z", **more) -> dict:
        return {
            "id": 7,
            "conclusion": conclusion,
            "updated_at": at,
            "head_branch": "main",
            "display_title": "secret",
        } | more

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        assert request.url.host == "api.github.com" and "authorization" not in request.headers
        if self.answer is not None:
            return self.answer(request)
        if "/jobs" in str(request.url):
            return httpx.Response(200, json=self.jobs)
        return httpx.Response(200, json=self.release if "releases" in str(request.url) else self.runs)


@pytest.fixture
def hub(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(github, "_transport", httpx.MockTransport(fake))
    return fake


@pytest.fixture
def clock(monkeypatch):
    time = {"now": 1000.0}
    monkeypatch.setattr(github, "_now", lambda: time["now"])
    return time


def test_shows_the_last_checks_and_release_and_nothing_else(client, hub):
    answer = client.get("/updates")
    assert answer.json() == {"checks": CHECKS, "release": RELEASE, "results": []}
    assert answer.headers["cache-control"] == "no-store"
    assert hub.asked == [github.CHECKS_URL, github.RELEASE_URL]


def test_github_is_asked_once_per_five_minutes(client, hub, clock):
    for _ in range(5):
        client.get("/updates")
    clock["now"] += github.CACHE_SECONDS - 1
    client.get("/updates")
    assert len(hub.asked) == 2
    clock["now"] += 1
    client.get("/updates")
    assert len(hub.asked) == 4


def test_more_workers_ask_less_often_each(hub, clock):
    github.latest(4)
    clock["now"] += github.CACHE_SECONDS * 4 - 1
    github.latest(4)
    assert len(hub.asked) == 2


@pytest.mark.parametrize(
    ("conclusions", "state"),
    [
        (["failure", "success"], "failed"),
        (["timed_out"], "failed"),
        (["cancelled", "skipped", None, "success"], "passed"),
    ],
)
def test_the_newest_run_that_passed_or_failed_counts(hub, conclusions, state):
    hub.runs = {"workflow_runs": [hub.run(conclusion) for conclusion in conclusions]}
    assert github.latest()["checks"]["state"] == state


@pytest.mark.parametrize(
    ("jobs", "state"),
    [
        ([("CI status", "success"), ("6 · SonarCloud", "failure")], "passed"),  # nothing a merge needs failed
        ([("CI status", "failure"), ("6 · SonarCloud", "skipped")], "failed"),
        ([("Pick runner", "failure")], "failed"),
        ([], "failed"),
    ],
)
def test_a_failed_run_counts_as_failed_only_when_the_required_check_did(hub, jobs, state):
    hub.runs = {"workflow_runs": [hub.run("failure")]}
    hub.jobs = {"jobs": [{"name": name, "conclusion": conclusion} for name, conclusion in jobs]}
    assert github.latest()["checks"] == CHECKS | {"state": state}
    assert hub.asked == [github.CHECKS_URL, f"{github.REPO}/actions/runs/7/jobs?per_page=100", github.RELEASE_URL]


@pytest.mark.parametrize("run", [{"id": "../../x"}, {"id": None}])
def test_an_odd_run_number_is_never_asked_for(hub, run):
    hub.runs = {"workflow_runs": [hub.run("failure", **run)]}
    assert github.latest() == {"checks": None, "release": RELEASE}
    assert hub.asked == [github.CHECKS_URL, github.RELEASE_URL]


def test_a_failed_run_whose_jobs_cannot_be_read_keeps_the_last_answer(hub, clock):
    github.latest()
    clock["now"] += github.CACHE_SECONDS
    hub.runs, hub.jobs = {"workflow_runs": [hub.run("failure", at="2026-12-31T11:00:00Z")]}, {"message": "rate limit"}
    assert github.latest()["checks"] == CHECKS


def test_a_run_of_another_branch_never_counts(hub):
    hub.runs = {"workflow_runs": [hub.run("failure", head_branch="fix"), hub.run()]}
    assert github.latest()["checks"] == CHECKS


def _timeout(request):
    raise httpx.ReadTimeout("slow", request=request)


def _refused(request):
    raise httpx.ConnectError("down", request=request)


ODD = {
    "down": _refused,
    "slow": _timeout,
    "rate limited": lambda _: httpx.Response(403, json={"message": "rate limit"}),
    "a redirect": lambda _: httpx.Response(301, headers={"Location": "https://evil.example/"}),
    "not JSON": lambda _: httpx.Response(200, text="<html>"),
    "null": lambda _: httpx.Response(200, json=None),
    "a list": lambda _: httpx.Response(200, json=[]),
    "empty": lambda _: httpx.Response(200, json={}),
    "no runs": lambda _: httpx.Response(200, json={"workflow_runs": []}),
    "deeply nested": lambda _: httpx.Response(200, text="[" * 200_000),
    "too large": lambda _: httpx.Response(200, text=" " * (github.MAX_BYTES + 1)),
    "hostile": lambda _: httpx.Response(
        200,
        json={
            "workflow_runs": [FakeGitHub.run(at="<b>now</b>")],
            "tag_name": "v1.0.0<script>",
            "published_at": "2026-12-31T10:12:07Z",
        },
    ),
}


@pytest.mark.parametrize("answer", ODD.values(), ids=ODD)
def test_when_github_fails_the_last_good_answer_stays(client, hub, clock, answer):
    hub.answer = answer
    send(client, phone_run())
    nothing = client.get("/updates")
    assert nothing.status_code == 200
    assert (nothing.json()["checks"], nothing.json()["release"], len(nothing.json()["results"])) == (None, None, 1)
    client.get("/updates")
    assert len(hub.asked) == 2  # a failure is not retried at once
    hub.answer = None
    clock["now"] += github.CACHE_SECONDS
    assert client.get("/updates").json()["checks"] == CHECKS
    hub.answer = answer
    clock["now"] += github.CACHE_SECONDS
    kept = client.get("/updates").json()
    assert (kept["checks"], kept["release"]) == (CHECKS, RELEASE)


def test_an_answer_that_trickles_in_is_cut_off(hub, clock):
    def trickle(_request):
        def chunks():
            for _ in range(100):
                clock["now"] += 1
                yield b" "

        return httpx.Response(200, content=chunks())

    hub.answer = trickle
    started = clock["now"]
    assert github.latest() == {"checks": None, "release": None}
    assert clock["now"] - started <= 2 * (github.MAX_SECONDS + 1)


def test_one_part_failing_does_not_hide_the_other(hub):
    hub.release = {"message": "Not Found"}
    assert github.latest() == {"checks": CHECKS, "release": None}


def test_while_one_request_refreshes_the_others_get_the_last_answer(hub, clock):
    github.latest()
    clock["now"] += github.CACHE_SECONDS
    inside, go_on = threading.Event(), threading.Event()

    def wait(_request):
        inside.set()
        go_on.wait(5)
        return httpx.Response(500)

    hub.answer = wait
    refresher = threading.Thread(target=github.latest)
    refresher.start()
    assert inside.wait(5)
    asked = len(hub.asked)
    assert github.latest() == {"checks": CHECKS, "release": RELEASE}
    assert len(hub.asked) == asked
    go_on.set()
    refresher.join(5)


def test_the_page_can_be_read_by_the_website_but_results_not_sent_from_one(client, hub):
    site = "https://image-regonization.vercel.app"
    main.app.dependency_overrides[get_settings] = lambda: base_settings().model_copy(update={"cors_origins": site})
    answer = client.get("/updates", headers={"Origin": site})
    assert answer.headers["access-control-allow-origin"] == site
    asked = {"Origin": site, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-results-key"}
    assert client.options("/v1/results", headers=asked).status_code == 400


def test_the_limits_hold_while_valkey_is_down(client, clients, monkeypatch):
    import redis

    class Down:
        def pipeline(self):
            raise redis.ConnectionError

    ratelimit.clear_local()
    clients["valkey"] = Down()
    monkeypatch.setattr(main, "RESULTS_PER_HOUR", 1)
    assert [send(client, eval_run()).status_code for _ in range(2)] == [201, 429]
    ratelimit.clear_local()


# ---------- what the scripts send ----------


def test_the_scripts_send_what_the_api_accepts():
    """The two sides are written apart, so this holds them together."""
    row = {"at": "2026-12-31T05:49:36Z", "queries": 1600, "p50_ms": 98.7, "p95_ms": 1309.3, "stage": "a name"}
    row |= {"recall_overall": 0.937, "false_matches": 0, "indexed_artworks": 10046, "what_changed": "a note"}
    sent = evaluation.dashboard_result(row, [])
    assert results.TestResult(**sent).model_dump() == sent
    scans = [{"matched": True, "ms": ms, "stages": {}, "at": "2026-12-31 05:49:36"} for ms in (100, 300)]
    new = speed.row("phone", "a name", scans, "#1", "a file")
    sent = speed.dashboard_result(new)
    accepted = results.TestResult(**sent)
    assert (accepted.source, accepted.scans, accepted.at, accepted.recall) == ("phone", 2, new["at"], None)
    assert "a name" not in str(sent) and "a file" not in str(sent)
