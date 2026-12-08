import math
import os
from types import SimpleNamespace

import pytest
from artlens_api import health, main
from artlens_api.config import Settings
from artlens_api.health import CHECKS
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError


@pytest.fixture
def local(client):
    """A caller on this machine: the only kind /health answers."""
    return TestClient(main.app, raise_server_exceptions=False, client=("127.0.0.1", 50000))


def test_all_services_up(local, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {name: lambda _: None for name in CHECKS})
    response = local.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["services"]) == ("ok", {"postgres": "up", "valkey": "up", "qdrant": "up"})


def test_one_service_down_reports_degraded_without_details(local, monkeypatch):
    def down(_):
        raise ConnectionError("password=hunter2 host=db.internal")

    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: None, "valkey": down, "qdrant": lambda _: None})
    response = local.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert (body["status"], body["services"]) == ("degraded", {"postgres": "up", "valkey": "down", "qdrant": "up"})
    assert "hunter2" not in response.text


def test_health_needs_no_api_key(local, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {})
    assert local.get("/health").status_code == 200


@pytest.mark.parametrize("host", ["::1", "127.0.0.1", "::ffff:127.0.0.1"])
def test_health_answers_this_machine(client, monkeypatch, host):
    monkeypatch.setattr(main, "CHECKS", {})
    caller = TestClient(main.app, raise_server_exceptions=False, client=(host, 50000))
    assert caller.get("/health").status_code == 200


@pytest.mark.parametrize("host", ["203.0.113.9", "10.0.0.5", "::ffff:203.0.113.9", "testclient"])
def test_health_is_hidden_from_other_callers(client, monkeypatch, host):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    caller = TestClient(main.app, raise_server_exceptions=False, client=(host, 50000))
    response = caller.get("/health")
    assert response.status_code == 404
    assert "postgres" not in response.text


def test_a_caller_with_no_address_is_not_local():
    # A Unix socket gives no client address: refused (fail closed), never treated as local.
    assert main.is_local(SimpleNamespace(client=None)) is False


def test_a_forwarded_for_header_cannot_make_a_caller_local(client, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    caller = TestClient(main.app, raise_server_exceptions=False, client=("203.0.113.9", 50000))
    spoofed = {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Forwarded": "for=127.0.0.1"}
    assert caller.get("/health", headers=spoofed).status_code == 404


def test_the_postgres_check_connects_as_the_api_role(monkeypatch):
    used = {}

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, _sql):
            pass

    def connect(**kwargs):
        used.update(kwargs)
        return Connection()

    monkeypatch.setattr(health.psycopg, "connect", connect)
    settings = Settings(
        _env_file=None,
        postgres_db="d",
        api_postgres_password="api-secret",
        valkey_password="v",
        valkey_api_password="w",
    )
    health.check_postgres(settings)
    assert used["user"] == "artlens_api"
    assert used["password"] == "api-secret"


def test_the_api_starts_without_the_owner_credentials(monkeypatch):
    for name in ("POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(
        _env_file=None, postgres_db="d", api_postgres_password="a", valkey_password="v", valkey_api_password="w"
    )
    assert not hasattr(settings, "postgres_password")
    assert isinstance(settings.api_postgres_password, SecretStr)


def test_missing_required_setting_stops_startup(monkeypatch):
    for name in ("POSTGRES_DB", "API_POSTGRES_PASSWORD", "VALKEY_PASSWORD", "VALKEY_API_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_the_api_has_no_shared_api_key_setting():
    settings = Settings(
        _env_file=None, postgres_db="d", api_postgres_password="a", valkey_password="v", valkey_api_password="w"
    )
    assert not hasattr(settings, "api_key")


@pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")
def test_real_services_are_reachable():
    settings = Settings()
    for check in CHECKS.values():
        check(settings)


# Public /status for uptime monitors, and ArtLens-1 status on /health (#255).


@pytest.fixture
def fresh_status(monkeypatch):
    monkeypatch.setattr(main, "_status", {"checked_at": -float("inf"), "healthy": False})
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(main, "_now", lambda: clock.now)
    return clock


@pytest.mark.parametrize("host", ["203.0.113.9", "127.0.0.1"])
def test_status_answers_anyone_with_only_ok(client, monkeypatch, fresh_status, host):
    monkeypatch.setattr(main, "CHECKS", {name: lambda _: None for name in CHECKS})
    caller = TestClient(main.app, raise_server_exceptions=False, client=(host, 50000))
    response = caller.get("/status")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"


def test_status_says_degraded_without_naming_the_service_or_its_error(client, monkeypatch, fresh_status):
    def down(_):
        raise ConnectionError("password=hunter2 host=db.internal")

    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: None, "valkey": down})
    response = client.get("/status")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded"}
    for secret in ("valkey", "postgres", "hunter2", "db.internal"):
        assert secret not in response.text


def test_status_needs_no_api_key(client, monkeypatch, fresh_status):
    monkeypatch.setattr(main, "CHECKS", {})
    assert client.get("/status", headers={}).status_code == 200


def test_status_runs_the_checks_at_most_once_per_cache_window(client, monkeypatch, fresh_status):
    runs = []
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: runs.append(fresh_status.now)})
    for now in (1000.0, 1001.0, 1000.0 + main.STATUS_CACHE_SECONDS - 0.01):
        fresh_status.now = now
        for _ in range(20):
            assert client.get("/status").status_code == 200
    assert runs == [1000.0]
    fresh_status.now = 1000.0 + main.STATUS_CACHE_SECONDS
    client.get("/status")
    assert runs == [1000.0, 1000.0 + main.STATUS_CACHE_SECONDS]


def test_a_cached_degraded_answer_stays_degraded_until_rechecked(client, monkeypatch, fresh_status):
    state = {"up": False}

    def postgres(_):
        if not state["up"]:
            raise ConnectionError("down")

    monkeypatch.setattr(main, "CHECKS", {"postgres": postgres})
    assert client.get("/status").status_code == 503
    state["up"] = True
    assert client.get("/status").status_code == 503  # still cached
    fresh_status.now += main.STATUS_CACHE_SECONDS
    assert client.get("/status").status_code == 200


def test_a_check_that_crashes_fails_closed_and_is_not_rerun_on_every_request(client, monkeypatch, fresh_status, caplog):
    runs = []

    def broken(_):
        runs.append(1)
        raise RuntimeError("bug")

    monkeypatch.setattr(main, "CHECKS", {"postgres": broken})
    for _ in range(3):
        response = client.get("/status")
        assert (response.status_code, response.json()) == (503, {"status": "degraded"})
        assert response.headers["cache-control"] == "no-store"
    assert len(runs) == 1
    assert "RuntimeError" in caplog.text and "bug" not in caplog.text


def test_while_one_request_refreshes_the_others_get_the_last_answer_at_once(client, monkeypatch, fresh_status):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: None})
    assert client.get("/status").status_code == 200
    fresh_status.now += main.STATUS_CACHE_SECONDS  # due for a refresh...
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("waited for the refresh")})
    main._status_lock.acquire()  # ...that another request is running right now
    try:
        response = client.get("/status")
    finally:
        main._status_lock.release()
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_the_first_request_during_a_refresh_is_degraded_not_ok(client, monkeypatch, fresh_status):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("ran")})
    main._status_lock.acquire()
    try:
        assert client.get("/status").status_code == 503
    finally:
        main._status_lock.release()


class FakeQdrant:
    def __init__(self, vectors, artworks, has_collection=True):
        self.vectors, self.artworks, self.has_collection = vectors, artworks, has_collection

    def collection_exists(self, name):
        return self.has_collection

    def count(self, name, exact):
        from artlens_ai import index

        return SimpleNamespace(count=self.vectors if name == index.EMBEDDINGS_COLLECTION else self.artworks)


@pytest.mark.parametrize(
    ("model", "qdrant", "expected"),
    [
        (True, FakeQdrant(1000, 1000), {"model": "loaded", "vectors": 1000, "artworks": 1000, "in_use": True}),
        (True, FakeQdrant(989, 1000), {"model": "loaded", "vectors": 989, "artworks": 1000, "in_use": False}),
        (True, FakeQdrant(990, 1000), {"model": "loaded", "vectors": 990, "artworks": 1000, "in_use": True}),
        (False, FakeQdrant(1000, 1000), {"model": "missing", "vectors": 1000, "artworks": 1000, "in_use": False}),
        (
            True,
            FakeQdrant(0, 1000, has_collection=False),
            {"model": "loaded", "vectors": 0, "artworks": 1000, "in_use": False},
        ),
        (True, FakeQdrant(0, 0), {"model": "loaded", "vectors": 0, "artworks": 0, "in_use": False}),
    ],
    ids=["in-use", "just-under-the-share", "exactly-the-share", "no-model", "no-collection", "empty-catalogue"],
)
def test_health_shows_whether_artlens_is_in_use(local, clients, monkeypatch, model, qdrant, expected):
    monkeypatch.setattr(main, "CHECKS", {})
    monkeypatch.setattr(main.embedding, "available", lambda settings: model)
    clients["qdrant"] = qdrant
    assert local.get("/health").json()["artlens"] == expected


def test_health_still_answers_when_qdrant_cannot_count(local, clients, monkeypatch, caplog):
    class Down(FakeQdrant):
        def count(self, name, exact):
            raise TimeoutError("qdrant at 10.0.0.3 slow")

    monkeypatch.setattr(main, "CHECKS", {})
    monkeypatch.setattr(main.embedding, "available", lambda settings: True)
    clients["qdrant"] = Down(0, 0)
    response = local.get("/health")
    assert response.status_code == 200
    assert response.json()["artlens"] == {"model": "loaded", "vectors": None, "artworks": None, "in_use": False}
    assert "TimeoutError" in caplog.text and "10.0.0.3" not in caplog.text + response.text


def test_status_does_not_expose_artlens_details(client, monkeypatch, fresh_status):
    monkeypatch.setattr(main, "CHECKS", {})
    monkeypatch.setattr(main.embedding, "available", lambda settings: pytest.fail("model checked"))
    assert client.get("/status").json() == {"status": "ok"}


def test_the_in_use_boundary_follows_the_matchers_own_share(local, clients, monkeypatch):
    from artlens_ai import search

    monkeypatch.setattr(main, "CHECKS", {})
    monkeypatch.setattr(main.embedding, "available", lambda settings: True)
    total = 10_000
    at = math.ceil(total * search.EMBEDDINGS_READY_SHARE)
    for stored, used in ((at - 1, False), (at, True)):
        clients["qdrant"] = FakeQdrant(stored, total)
        assert local.get("/health").json()["artlens"]["in_use"] is used


def test_an_unreadable_model_file_is_reported_missing_not_a_500(local, clients, monkeypatch, caplog):
    def unreadable(settings):
        raise PermissionError("/srv/secret/path/artlens-1.onnx")

    monkeypatch.setattr(main, "CHECKS", {})
    monkeypatch.setattr(main.embedding, "available", unreadable)
    clients["qdrant"] = FakeQdrant(1000, 1000)
    response = local.get("/health")
    assert response.status_code == 200
    assert response.json()["artlens"] == {"model": "missing", "vectors": 1000, "artworks": 1000, "in_use": False}
    assert "PermissionError" in caplog.text and "/srv/secret" not in caplog.text + response.text


def test_the_fake_status_clock_leaves_the_real_clock_alone(fresh_status):
    import time

    fresh_status.now = 5.0
    assert main._now() == 5.0
    assert time.monotonic() != 5.0
