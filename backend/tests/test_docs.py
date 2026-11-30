"""The interactive API docs are off unless API_DOCS turns them on."""

import pytest
from artlens_api.config import Settings, get_settings
from artlens_api.main import app

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


def settings_with(docs: bool) -> Settings:
    return Settings(
        _env_file=None,
        postgres_db="db",
        api_postgres_password="api-password",
        valkey_password="password",
        valkey_api_password="w",
        api_docs=docs,
    )


@pytest.mark.parametrize("path", DOC_PATHS)
def test_the_docs_are_not_served_by_default(client, path):
    response = client.get(path)
    unknown = client.get("/no-such-page")
    assert response.status_code == unknown.status_code == 404
    assert response.json() == unknown.json()  # indistinguishable from a path that doesn't exist


def test_the_setting_is_off_unless_turned_on(monkeypatch):
    monkeypatch.delenv("API_DOCS", raising=False)
    settings = Settings(
        _env_file=None, postgres_db="db", api_postgres_password="a", valkey_password="v", valkey_api_password="w"
    )
    assert settings.api_docs is False
    monkeypatch.setenv("API_DOCS", "true")
    assert (
        Settings(
            _env_file=None, postgres_db="db", api_postgres_password="a", valkey_password="v", valkey_api_password="w"
        ).api_docs
        is True
    )


@pytest.mark.parametrize("path", DOC_PATHS)
def test_the_docs_are_served_when_turned_on(client, path):
    app.dependency_overrides[get_settings] = lambda: settings_with(True)
    response = client.get(path)
    assert response.status_code == 200


def test_the_schema_lists_the_scan_endpoint_when_turned_on(client):
    app.dependency_overrides[get_settings] = lambda: settings_with(True)
    assert "/v1/scan" in client.get("/openapi.json").json()["paths"]
