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
    assert response.json() == {
        "status": "ok",
        "services": {"postgres": "up", "valkey": "up", "qdrant": "up"},
    }


def test_one_service_down_reports_degraded_without_details(local, monkeypatch):
    def down(_):
        raise ConnectionError("password=hunter2 host=db.internal")

    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: None, "valkey": down, "qdrant": lambda _: None})
    response = local.get("/health")
    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "services": {"postgres": "up", "valkey": "down", "qdrant": "up"},
    }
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
