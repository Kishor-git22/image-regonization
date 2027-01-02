"""InstaBox behind our own server (#711): it answers scans and browsing, and saves nothing."""

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from artlens_api import main, standby
from artlens_api.config import Settings, get_settings
from artlens_api.main import app, get_clients
from conftest import test_settings as base_settings
from fastapi.testclient import TestClient
from helpers_api import TEST_API_KEY, make_image
from pydantic import ValidationError

KEY = {"X-API-Key": TEST_API_KEY}
CANT_SAVE = {"detail": "ArtLens can't save this right now. Try again later."}
NO_COPY = {"detail": "ArtLens is not available right now. Try again in a few minutes."}


def note(clients, hours_old: float = 1) -> None:
    taken_at = datetime.now(UTC) - timedelta(hours=hours_old)
    (clients["ai"].data_dir / "standby.json").write_text(
        json.dumps({"snapshot": "a", "taken_at": taken_at.isoformat()})
    )


@pytest.fixture
def api(clients, monkeypatch):
    """A standby server with a copy one hour old. `api.settings` may be replaced."""
    settings = {
        "now": base_settings().model_copy(
            update={"standby": True, "registration_enabled": True, "photo_contributions_enabled": True}
        )
    }
    app.dependency_overrides[get_settings] = lambda: settings["now"]
    app.dependency_overrides[get_clients] = lambda: clients
    monkeypatch.setattr(main, "_service_states", lambda _: {"postgres": "up"})
    monkeypatch.setitem(main._status, "checked_at", float("-inf"))
    note(clients)
    client = TestClient(app)
    client.settings = settings
    yield client
    app.dependency_overrides.clear()


def refused(response, body) -> bool:
    return (response.status_code, response.json(), response.headers["Retry-After"]) == (503, body, "600")


def writes() -> list[tuple[str, str]]:
    """Every method and path of the API that is not plain reading, a scan excepted."""
    found = []
    for route in app.routes:
        for method in sorted((getattr(route, "methods", None) or set()) - set(standby.READS)):
            if (method, route.path) != ("POST", "/v1/scan"):
                found.append((method, route.path))
    return found


def test_the_list_of_writes_is_not_empty():
    assert {("POST", "/v1/register"), ("POST", "/v1/contributions"), ("POST", "/v1/results")} <= set(writes())
    assert len(writes()) >= 7


@pytest.mark.parametrize(("method", "path"), writes())
def test_everything_that_saves_is_refused_in_plain_words(api, method, path):
    response = api.request(method, path.replace("{", "").replace("}", ""), headers=KEY, content=b"x" * 100)
    assert refused(response, CANT_SAVE)
    assert response.headers["Cache-Control"] == "no-store" and "Strict-Transport-Security" in response.headers


@pytest.mark.parametrize(
    ("method", "path"), [("PUT", "/v1/scan"), ("DELETE", "/v1/scan"), ("PATCH", "/v1/new"), ("POST", "/status")]
)
def test_a_method_nobody_thought_of_is_refused_too(api, method, path):
    assert refused(api.request(method, path, headers=KEY), CANT_SAVE)


@pytest.mark.parametrize("path", ["/v1/team/photos", "/v1/team/photos/2026-12-31-abc"])
def test_sent_photos_are_not_here(api, path):
    assert refused(api.get(path, headers={"X-Team-Key": "k"}), NO_COPY)


def test_a_scan_is_answered(api, no_match):
    response = api.post("/v1/scan", files={"image": ("photo.jpg", make_image())}, headers=KEY)
    assert (response.status_code, response.json()["status"]) == (200, "no_match")


def test_photos_are_not_asked_for(api):
    assert api.get("/v1/contributions", headers=KEY).json()["open"] is False


def test_a_key_newer_than_the_copy_is_told_to_wait_so_the_app_does_not_sign_up_again(api):
    assert refused(api.get("/v1/contributions", headers={"X-API-Key": "a-key-made-after-the-copy"}), NO_COPY)
    assert api.get("/v1/contributions").status_code == 401  # no key at all
    assert api.post("/v1/scan").status_code == 401


@pytest.mark.parametrize(
    "broken",
    [None, "", "{", "[]", "{}", '{"taken_at": 5}', '{"taken_at": "soon"}', '{"taken_at": "2027-01-02T10:00:00"}'],
)
def test_without_a_complete_copy_nothing_is_answered(api, clients, broken, caplog):
    path = clients["ai"].data_dir / "standby.json"
    path.unlink()
    if broken is not None:
        path.write_text(broken)
    with caplog.at_level(logging.WARNING):
        assert refused(api.post("/v1/scan", headers=KEY), NO_COPY)
    assert "no usable note" in caplog.text
    assert api.get("/status").status_code == 503


@pytest.mark.parametrize(("hours", "limit", "status"), [(167, 168, 200), (169, 168, 503), (25, 24, 503)])
def test_a_copy_that_is_too_old_answers_nothing(api, clients, hours, limit, status):
    api.settings["now"] = api.settings["now"].model_copy(update={"standby_max_age_hours": limit})
    note(clients, hours)
    assert api.get("/v1/contributions", headers=KEY).status_code == status
    assert api.get("/status").status_code == status


def test_status_tells_a_missing_copy_from_a_broken_service(api, clients, monkeypatch):
    """deploy.sh goes by it: an update must be possible while the copy is too old, but not while a service is down."""
    note(clients, 169)
    assert api.get("/status").json() == {"status": "degraded", "copy": "missing or too old"}
    monkeypatch.setitem(main._status, "checked_at", float("-inf"))
    monkeypatch.setattr(main, "_service_states", lambda _: {"postgres": "down"})
    assert api.get("/status").json() == {"status": "degraded"}


def test_a_server_that_is_no_standby_needs_no_copy_and_saves(api, clients):
    api.settings["now"] = api.settings["now"].model_copy(update={"standby": False})
    (clients["ai"].data_dir / "standby.json").unlink()
    assert api.get("/v1/contributions", headers=KEY).json()["open"] is True
    assert api.get("/v1/contributions", headers={"X-API-Key": "unknown"}).status_code == 401
    assert api.post("/v1/register", headers={"X-Install-Id": "no-uuid"}).status_code == 422
    assert api.get("/status").status_code == 200


def test_off_unless_switched_on_and_the_age_has_a_ceiling(monkeypatch):
    monkeypatch.delenv("STANDBY", raising=False)
    assert base_settings().standby is False and base_settings().standby_max_age_hours == 168
    with pytest.raises(ValidationError):
        Settings(**base_settings().model_dump() | {"standby_max_age_hours": 721})
