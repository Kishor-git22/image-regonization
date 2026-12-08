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


TOKEN = "t" * 32


@pytest.fixture
def with_token(client):
    """The API with HEALTH_TOKEN set (#263)."""
    from conftest import test_settings

    main.app.dependency_overrides[main.get_settings] = lambda: test_settings().model_copy(
        update={"health_token": SecretStr(TOKEN)}
    )


def test_health_with_the_right_token_answers_this_machine(local, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {})
    response = local.get("/health", headers={"X-Health-Token": TOKEN})
    assert response.status_code == 200
    assert TOKEN not in response.text


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Health-Token": ""},
        {"X-Health-Token": "wrong"},
        {"X-Health-Token": TOKEN[:-1]},
        {"X-Health-Token": TOKEN + "x"},
    ],
    ids=["missing", "empty", "wrong", "one-short", "one-long"],
)
def test_health_without_the_right_token_is_hidden_even_locally(local, with_token, monkeypatch, headers):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    response = local.get("/health", headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}  # the same answer as for an outside caller


def test_a_remote_caller_with_the_right_token_is_still_refused(client, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    caller = TestClient(main.app, raise_server_exceptions=False, client=("203.0.113.9", 50000))
    assert caller.get("/health", headers={"X-Health-Token": TOKEN}).status_code == 404


@pytest.mark.parametrize(("given", "expected"), [("wrong", False), (TOKEN, True)])
def test_the_token_is_compared_only_in_constant_time(monkeypatch, given, expected):
    seen = []
    real = main.hmac.compare_digest
    monkeypatch.setattr(main.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))
    settings = _settings(health_token=TOKEN)
    request = SimpleNamespace(headers={"x-health-token": given})
    assert main.has_health_token(request, settings) is expected
    assert seen == [(given.encode(), TOKEN.encode())]  # one call, the exact bytes, no shortcut before it


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP"])
def test_without_a_token_a_proxied_request_is_refused_even_from_loopback(local, monkeypatch, header):
    # A proxy that connects from 127.0.0.1 adds these; a forgotten HEALTH_TOKEN must not expose /health.
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    response = local.get("/health", headers={header: "203.0.113.9"})
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


def test_with_a_token_a_proxied_request_with_it_is_answered(local, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {})
    headers = {"X-Health-Token": TOKEN, "X-Forwarded-For": "203.0.113.9"}
    assert local.get("/health", headers=headers).status_code == 200


def test_status_never_needs_the_health_token(local, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {name: lambda _: None for name in CHECKS})
    monkeypatch.setattr(main, "_status", {"checked_at": -math.inf, "healthy": False})
    response = local.get("/status")  # no X-Health-Token
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def _settings(**extra):
    return Settings(
        _env_file=None,
        postgres_db="d",
        api_postgres_password="a",
        valkey_password="v",
        valkey_api_password="w",
        **extra,
    )


def test_no_health_token_by_default(monkeypatch):
    monkeypatch.delenv("HEALTH_TOKEN", raising=False)
    assert _settings().health_token is None
    assert _settings(health_token="").health_token is None


def test_an_empty_health_token_in_the_environment_means_unset(monkeypatch):
    monkeypatch.setenv("HEALTH_TOKEN", "")
    assert _settings().health_token is None


def test_an_empty_health_token_line_in_env_file_means_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("HEALTH_TOKEN", raising=False)
    env = tmp_path / ".env"
    env.write_text("HEALTH_TOKEN=\n")
    settings = Settings(
        _env_file=env, postgres_db="d", api_postgres_password="a", valkey_password="v", valkey_api_password="w"
    )
    assert settings.health_token is None


def test_a_health_token_from_the_environment_is_used(monkeypatch):
    monkeypatch.setenv("HEALTH_TOKEN", TOKEN)
    assert _settings().health_token.get_secret_value() == TOKEN


def test_a_short_health_token_stops_startup_without_showing_it():
    with pytest.raises(ValidationError) as error:
        _settings(health_token="s3cret-but-only-31-chars-long!!")
    assert "at least 32 characters" in str(error.value)
    assert "s3cret" not in str(error.value)


def test_a_health_token_of_exactly_32_characters_is_accepted():
    settings = _settings(health_token=TOKEN)
    assert isinstance(settings.health_token, SecretStr)
    assert TOKEN not in repr(settings) and TOKEN not in str(settings.model_dump())


@pytest.mark.parametrize("value", [" " * 32, TOKEN + " ", " " + TOKEN])
def test_a_health_token_with_outer_spaces_stops_startup(value):
    with pytest.raises(ValidationError) as error:
        _settings(health_token=value)
    assert "must not start or end with spaces" in str(error.value)


def test_a_non_ascii_token_header_is_refused_not_a_crash(local, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    response = local.get("/health", headers=[(b"X-Health-Token", "é".encode("latin-1") * 32)])
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


def test_a_second_token_header_cannot_get_in(local, with_token, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: pytest.fail("a check ran")})
    response = local.get("/health", headers=[("X-Health-Token", "wrong"), ("X-Health-Token", TOKEN)])
    assert response.status_code == 404
