import os

import pytest
from artlens_api import main
from artlens_api.config import Settings
from artlens_api.health import CHECKS
from pydantic import ValidationError


def test_all_services_up(client, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {name: lambda _: None for name in CHECKS})
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "services": {"postgres": "up", "valkey": "up", "qdrant": "up"},
    }


def test_one_service_down_reports_degraded_without_details(client, monkeypatch):
    def down(_):
        raise ConnectionError("password=hunter2 host=db.internal")

    monkeypatch.setattr(main, "CHECKS", {"postgres": lambda _: None, "valkey": down, "qdrant": lambda _: None})
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "services": {"postgres": "up", "valkey": "down", "qdrant": "up"},
    }
    assert "hunter2" not in response.text


def test_health_needs_no_api_key(client, monkeypatch):
    monkeypatch.setattr(main, "CHECKS", {})
    assert client.get("/health").status_code == 200


def test_missing_required_setting_stops_startup(monkeypatch):
    for name in ("API_KEY", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "VALKEY_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_short_api_key_is_refused():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            api_key="short",
            postgres_user="u",
            postgres_password="p",
            postgres_db="d",
            valkey_password="v",
        )


@pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")
def test_real_services_are_reachable():
    settings = Settings()
    for check in CHECKS.values():
        check(settings)
