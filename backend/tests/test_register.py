"""POST /v1/register: a new app install gets its own scan key, with nothing typed in (#272)."""

import logging
import os

import psycopg
import pytest
from artlens_ai.api_keys import hash_key
from artlens_api import keys, main
from artlens_api.config import get_settings
from artlens_api.main import app
from artlens_api.ratelimit import RateLimitUnavailable
from conftest import test_settings as base_settings
from helpers_api import make_image

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")
REAL_CATALOG_CONNECTION = main.catalog_connection
INSTALL = "3f2a9c1e-1b2c-4d5e-8f90-0123456789ab"
HEADERS = {"X-Install-Id": INSTALL}


class FakeConnection:
    """Records the INSERT and gives each new key the next id."""

    def __init__(self, store, next_id=100):
        self.store = store
        self.next_id = next_id
        self.inserts = []
        self.revoked_labels: set[str] = set()
        self.committed = False
        self._row = None

    def execute(self, query, params):
        if query == keys.REVOKED_INSTALL:
            self._row = (1,) if params[0] in self.revoked_labels else None
            return self
        self.inserts.append((query, params))
        self.store[params[1]] = self.next_id
        self._row = (self.next_id,)
        return self

    def fetchone(self):
        return self._row

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def registry(client, active_keys, monkeypatch):
    """Registration switched on, with a fake key store behind the API role."""
    connection = FakeConnection(active_keys)
    monkeypatch.setattr(main, "catalog_connection", lambda _settings: connection)
    app.dependency_overrides[get_settings] = lambda: base_settings().model_copy(update={"registration_enabled": True})
    return connection


def test_a_new_install_gets_a_key_that_scans(client, registry, no_match):
    response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    key = response.json()["api_key"]
    assert len(key) >= 43
    query, params = registry.inserts[0]
    assert query == keys.REGISTER
    assert params == (f"auto: {INSTALL}", hash_key(key))
    assert registry.committed
    scan = client.post("/v1/scan", headers={"X-API-Key": key}, files={"image": ("a.jpg", make_image(), "image/jpeg")})
    assert scan.status_code == 200


def test_every_registration_gets_a_different_key(client, registry):
    first = client.post("/v1/register", headers=HEADERS).json()["api_key"]
    second = client.post("/v1/register", headers=HEADERS).json()["api_key"]
    assert first != second


def test_the_insert_writes_exactly_the_label_and_hash(client, registry):
    """A self-registered key is scan-only: the exact statement, with two parameters, never gallery_id."""
    key = client.post("/v1/register", headers=HEADERS).json()["api_key"]
    assert registry.inserts == [
        ("INSERT INTO api_keys (label, key_hash) VALUES (%s, %s) RETURNING id", (f"auto: {INSTALL}", hash_key(key)))
    ]


def test_a_registered_key_cannot_upload_to_a_gallery(client, registry):
    key = client.post("/v1/register", headers=HEADERS).json()["api_key"]
    response = client.post(
        "/v1/events/1/artworks",
        headers={"X-API-Key": key},
        files=[("images", ("0.jpg", make_image(), "image/jpeg"))],
        data={"details": "[]", "rights_confirmed": "true"},
    )
    assert response.status_code == 403


def test_switched_off_by_default_it_is_not_there(client, monkeypatch):
    monkeypatch.setattr(main, "catalog_connection", lambda *_: pytest.fail("a key was made"))
    assert base_settings().registration_enabled is False
    response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "install",
    [
        None,
        "",
        "not-a-uuid",
        "3f2a9c1e1b2c4d5e8f900123456789ab",
        INSTALL + "0",
        "z" * 36,
        "3f2a9c1e-1b2c-4d5e-8f90-0123456789a\n",
        "a" * 65,  # over the header's 64-character cap
        INSTALL + " " * 30,  # within 64 once padded, but not a UUID: only outer spaces are trimmed
    ],
)
def test_a_missing_or_malformed_install_id_is_refused_before_counting(client, registry, monkeypatch, install):
    monkeypatch.setattr(main, "allow", lambda *_a, **_k: pytest.fail("counted"))
    headers = {} if install is None else {"X-Install-Id": install}
    response = client.post("/v1/register", headers=headers)
    assert response.status_code == 422
    assert registry.inserts == []


def test_outer_spaces_around_the_install_id_are_trimmed(client, registry):
    response = client.post("/v1/register", headers={"X-Install-Id": f"  {INSTALL}  "})
    assert response.status_code == 201
    assert registry.inserts[0][1][0] == f"auto: {INSTALL}"


def test_an_uppercase_install_id_is_accepted_as_lowercase(client, registry):
    response = client.post("/v1/register", headers={"X-Install-Id": INSTALL.upper()})
    assert response.status_code == 201
    assert registry.inserts[0][1][0] == f"auto: {INSTALL}"


def test_limits_are_per_network_then_per_install_then_overall(client, registry, monkeypatch):
    seen = []

    def record(cache, bucket, limit=None, fail_closed=False, window=60):
        seen.append((bucket, limit, fail_closed, window))
        return True

    monkeypatch.setattr(main, "allow", record)
    assert client.post("/v1/register", headers=HEADERS).status_code == 201
    assert seen == [
        ("register-ip:testclient", main.REGISTRATIONS_PER_CLIENT_PER_HOUR, True, 3600),
        (f"register-install:{INSTALL}", main.REGISTRATIONS_PER_INSTALL_PER_HOUR, True, 3600),
        ("register-all", main.REGISTRATIONS_PER_MINUTE, True, 60),
    ]


@pytest.mark.parametrize("refused", ["register-ip:", "register-install:", "register-all"])
def test_over_any_limit_gets_429_and_no_key(client, registry, monkeypatch, refused):
    monkeypatch.setattr(main, "allow", lambda _c, bucket, *_a, **_k: not bucket.startswith(refused))
    response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 429
    assert registry.inserts == []


def test_a_refused_network_does_not_use_up_the_overall_limit(client, registry, monkeypatch):
    counted = []

    def refuse_network(_cache, bucket, *_a, **_k):
        counted.append(bucket)
        return not bucket.startswith("register-ip:")

    monkeypatch.setattr(main, "allow", refuse_network)
    client.post("/v1/register", headers=HEADERS)
    assert counted == ["register-ip:testclient"]


def test_the_real_limit_stops_the_fourth_registration_from_one_install(client, registry):
    codes = [client.post("/v1/register", headers=HEADERS).status_code for _ in range(4)]
    assert codes == [201, 201, 201, 429]
    assert len(registry.inserts) == 3


def test_it_fails_closed_when_the_rate_limit_store_is_down(client, registry, monkeypatch):
    def down(*_a, **_k):
        raise RateLimitUnavailable

    monkeypatch.setattr(main, "allow", down)
    response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 503
    assert registry.inserts == []


def test_it_fails_closed_when_the_key_store_is_down(client, registry, monkeypatch):
    def broken(_settings):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(main, "catalog_connection", broken)
    response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 503
    assert "api_key" not in response.text


def test_the_key_never_reaches_the_logs(client, registry, caplog):
    with caplog.at_level(logging.DEBUG):
        key = client.post("/v1/register", headers=HEADERS).json()["api_key"]
    assert key not in caplog.text
    assert hash_key(key) not in caplog.text
    assert f"install registered: id=100 install={INSTALL}" in caplog.text


def test_new_install_key_refuses_a_bad_install_id():
    with pytest.raises(ValueError):
        keys.new_install_key(FakeConnection({}), "x'; DROP TABLE api_keys; --")


@integration
def test_the_api_role_can_add_an_install_key_but_never_a_gallery_or_revoke():
    """On the real database (setup_api_user run): the API role inserts label and key_hash only."""
    from artlens_ai.db import connect
    from artlens_ai.settings import Settings as AiSettings

    settings = AiSettings()
    with REAL_CATALOG_CONNECTION(settings) as api:
        key_id, key = keys.new_install_key(api, INSTALL)
    try:
        with REAL_CATALOG_CONNECTION(settings) as api:
            assert api.execute(keys.LOOKUP, (hash_key(key),)).fetchone() == (key_id,)
            assert not keys.install_was_revoked(api, INSTALL)
        with connect(settings) as owner:
            owner.execute("UPDATE api_keys SET revoked_at = now() WHERE id = %s", (key_id,))
            owner.commit()
        with REAL_CATALOG_CONNECTION(settings) as api:
            assert keys.install_was_revoked(api, INSTALL)
        # Once revoked, the install may hold a new live key again (the API refuses it with 403 first).
        with REAL_CATALOG_CONNECTION(settings) as api:
            keys.new_install_key(api, INSTALL)
        with REAL_CATALOG_CONNECTION(settings) as api, pytest.raises(psycopg.errors.UniqueViolation):
            keys.new_install_key(api, INSTALL)  # but never two live ones
        for statement, params in [
            ("INSERT INTO api_keys (label, key_hash, gallery_id) VALUES (%s, %s, 1)", ("x", "a" * 64)),
            ("UPDATE api_keys SET revoked_at = now() WHERE id = %s", (key_id,)),
            ("DELETE FROM api_keys WHERE id = %s", (key_id,)),
        ]:
            with REAL_CATALOG_CONNECTION(settings) as api, pytest.raises(psycopg.errors.InsufficientPrivilege):
                api.execute(statement, params)
    finally:
        with connect(settings) as owner:
            owner.execute("DELETE FROM api_keys WHERE label = %s", (f"auto: {INSTALL}",))
            owner.commit()


def test_a_revoked_install_gets_no_new_key(client, registry, caplog):
    registry.revoked_labels.add(f"auto: {INSTALL}")
    with caplog.at_level(logging.INFO):
        response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 403
    assert "api_key" not in response.text
    assert registry.inserts == []
    assert f"registration refused: install={INSTALL} was revoked" in caplog.text


def test_another_install_still_signs_up_when_one_was_revoked(client, registry):
    registry.revoked_labels.add("auto: 00000000-0000-4000-8000-000000000000")
    assert client.post("/v1/register", headers=HEADERS).status_code == 201


def test_the_overall_limit_being_reached_is_logged_as_a_warning(client, registry, monkeypatch, caplog):
    monkeypatch.setattr(main, "allow", lambda _c, bucket, *_a, **_k: bucket != "register-all")
    with caplog.at_level(logging.WARNING):
        assert client.post("/v1/register", headers=HEADERS).status_code == 429
    assert "registration: the overall limit of 30 a minute is reached" in caplog.text


def test_a_network_refusal_is_not_logged_as_the_overall_limit(client, registry, monkeypatch, caplog):
    monkeypatch.setattr(main, "allow", lambda _c, bucket, *_a, **_k: not bucket.startswith("register-ip:"))
    with caplog.at_level(logging.WARNING):
        client.post("/v1/register", headers=HEADERS)
    assert "overall limit" not in caplog.text


def test_the_hourly_limits_really_expire_after_an_hour(client, registry, clients):
    """Through the real allow(): the per-network and per-install buckets get a 3600 s expiry."""
    windows = []
    cache = clients["valkey"]
    cache.expire = lambda _key, seconds, **_k: windows.append(seconds) or cache
    assert client.post("/v1/register", headers=HEADERS).status_code == 201
    assert windows == [3600, 3600, 60]


def test_the_local_fallback_uses_the_given_window():
    from artlens_api import ratelimit

    ratelimit.clear_local()
    try:
        assert ratelimit._allow_locally("b", 1, now=0.0, window=3600)
        assert not ratelimit._allow_locally("b", 1, now=3599.0, window=3600)
        assert ratelimit._allow_locally("b", 1, now=3600.0, window=3600)
    finally:
        ratelimit.clear_local()


def test_an_install_that_already_has_a_live_key_gets_409(client, registry, monkeypatch, caplog):
    """One live key per install (migration 008): the database refuses a second one."""

    def duplicate(_connection, _install):
        raise psycopg.errors.UniqueViolation("duplicate key value violates unique constraint")

    monkeypatch.setattr(keys, "new_install_key", duplicate)
    with caplog.at_level(logging.INFO):
        response = client.post("/v1/register", headers=HEADERS)
    assert response.status_code == 409
    assert "api_key" not in response.text
    assert "duplicate key" not in response.text
    assert f"install={INSTALL} already has a key" in caplog.text


def test_the_migration_allows_one_live_key_per_install_only():
    from pathlib import Path

    sql = (Path(__file__).parents[2] / "ai/artlens_ai/migrations/008_one_install_key.sql").read_text()
    assert "CREATE UNIQUE INDEX" in sql
    assert "ON api_keys (label)" in sql
    assert "WHERE revoked_at IS NULL AND label LIKE 'auto: %'" in sql
