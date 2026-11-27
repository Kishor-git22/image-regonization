"""Scan and upload limits per network (IPv4 address or IPv6 /64), next to the per-install limits."""

import json

import conftest
import pytest
from artlens_ai.api_keys import hash_key
from artlens_api import main
from artlens_api.config import get_settings
from artlens_api.main import app, get_clients
from artlens_api.ratelimit import MAX_SCANS_PER_WINDOW
from fastapi.testclient import TestClient
from helpers_api import GALLERY_API_KEY, TEST_API_KEY, make_image

GOOD = {"title": "Sunrise", "artist": "A. Painter", "medium": "Oil on canvas"}


@pytest.fixture
def caller(clients):
    """A test client that connects from the given address."""
    app.dependency_overrides[get_settings] = conftest.test_settings
    app.dependency_overrides[get_clients] = lambda: clients
    yield lambda host: TestClient(app, raise_server_exceptions=False, client=(host, 50000))
    app.dependency_overrides.clear()


@pytest.fixture
def many_keys(active_keys):
    """Enough active install keys that the per-install limit never decides."""
    keys = [f"key-{n:04d}-" + "k" * 22 for n in range(main.SCANS_PER_CLIENT_PER_MINUTE // MAX_SCANS_PER_WINDOW + 1)]
    for n, key in enumerate(keys, start=2):
        active_keys[hash_key(key)] = n
    return keys


def scan(client, key):
    return client.post("/v1/scan", headers={"X-API-Key": key}, files={"image": ("photo.jpg", make_image())})


def spread_scans(client, keys, count):
    """`count` scans from one network, each key used up to its own limit and no further."""
    return [scan(client, keys[n // MAX_SCANS_PER_WINDOW]).status_code for n in range(count)]


def test_one_network_is_refused_at_its_limit_even_with_many_keys(caller, many_keys, no_match):
    venue = caller("203.0.113.7")
    assert set(spread_scans(venue, many_keys, main.SCANS_PER_CLIENT_PER_MINUTE)) == {200}
    response = scan(venue, many_keys[-1])
    assert response.status_code == 429
    assert response.json() == {"detail": "Too many scans. Try again shortly."}


def test_another_network_is_not_affected(caller, many_keys, no_match):
    statuses = spread_scans(caller("203.0.113.7"), many_keys, main.SCANS_PER_CLIENT_PER_MINUTE + 1)
    assert statuses[-1] == 429
    assert scan(caller("198.51.100.9"), many_keys[-1]).status_code == 200


def test_an_ipv4_mapped_address_counts_as_its_ipv4_network(caller, many_keys, no_match):
    spread_scans(caller("203.0.113.7"), many_keys, main.SCANS_PER_CLIENT_PER_MINUTE)
    assert scan(caller("::ffff:203.0.113.7"), many_keys[-1]).status_code == 429


def test_addresses_in_one_ipv6_64_share_the_scan_limit(caller, many_keys, no_match):
    spread_scans(caller("2001:db8:1:2::1"), many_keys, main.SCANS_PER_CLIENT_PER_MINUTE)
    assert scan(caller("2001:db8:1:2::ffff"), many_keys[-1]).status_code == 429
    assert scan(caller("2001:db8:1:3::1"), many_keys[-1]).status_code == 200


def test_a_client_sent_forwarded_header_does_not_change_the_bucket(caller, many_keys, no_match):
    venue = caller("203.0.113.7")
    spread_scans(venue, many_keys, main.SCANS_PER_CLIENT_PER_MINUTE)
    response = venue.post(
        "/v1/scan",
        headers={"X-API-Key": many_keys[-1], "X-Forwarded-For": "198.51.100.9"},
        files={"image": ("photo.jpg", make_image())},
    )
    assert response.status_code == 429


def test_the_per_install_limit_still_applies_on_its_own(caller, no_match):
    client = caller("203.0.113.7")
    statuses = [scan(client, TEST_API_KEY).status_code for _ in range(MAX_SCANS_PER_WINDOW + 1)]
    assert statuses[:-1] == [200] * MAX_SCANS_PER_WINDOW
    assert statuses[-1] == 429


def upload(client):
    return client.post(
        "/v1/events/1/artworks",
        headers={"X-API-Key": GALLERY_API_KEY},
        files=[("images", ("photo.jpg", make_image(), "image/jpeg"))],
        data={"details": json.dumps([GOOD]), "rights_confirmed": "false"},
    )


def test_addresses_in_one_ipv6_64_share_the_upload_limit(caller, monkeypatch):
    monkeypatch.setattr(main, "gallery_connection", lambda settings: pytest.fail("database touched"))
    for n in range(main.UPLOADS_PER_MINUTE):
        assert upload(caller(f"2001:db8:5:6::{n + 1:x}")).status_code == 422
    assert upload(caller("2001:db8:5:6::abcd")).status_code == 429
    assert upload(caller("2001:db8:5:7::1")).status_code == 422  # another /64 is unaffected


class ValkeyDown:
    def pipeline(self):
        return self

    def incr(self, _):
        return self

    def expire(self, *_, **__):
        return self

    def execute(self):
        import redis

        raise redis.ConnectionError("cache down")


@pytest.fixture
def valkey_down(clients):
    from artlens_api import ratelimit

    ratelimit.clear_local()
    clients["valkey"] = ValkeyDown()
    yield
    ratelimit.clear_local()


def test_with_valkey_down_scans_are_still_limited_per_install(caller, valkey_down, no_match):
    client = caller("203.0.113.7")
    statuses = [scan(client, TEST_API_KEY).status_code for _ in range(MAX_SCANS_PER_WINDOW + 1)]
    assert statuses[:-1] == [200] * MAX_SCANS_PER_WINDOW
    assert statuses[-1] == 429


def test_with_valkey_down_uploads_are_refused_and_nothing_is_decoded(caller, valkey_down, monkeypatch):
    monkeypatch.setattr(main, "gallery_connection", lambda settings: pytest.fail("database touched"))
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    response = upload(caller("203.0.113.7"))
    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable. Try again shortly."}


def test_with_valkey_down_reads_are_still_limited(caller, valkey_down, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(main, "READS_PER_MINUTE", 2)
    monkeypatch.setattr(main.galleries, "list_galleries", lambda _connection: [])
    monkeypatch.setattr(main, "catalog_connection", lambda *_: nullcontext(object()))
    client = caller("203.0.113.7")
    codes = [client.get("/v1/galleries", headers={"X-API-Key": TEST_API_KEY}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


class ValkeyFailsOnSecondCall:
    """Answers the first limit (per address) and fails on the next (per key)."""

    def __init__(self):
        self.calls = 0

    def pipeline(self):
        return self

    def incr(self, _):
        return self

    def expire(self, *_, **__):
        return self

    def execute(self):
        import redis

        self.calls += 1
        if self.calls > 1:
            raise redis.ConnectionError("cache down")
        return [1, True]


def test_the_per_key_upload_limit_fails_closed_too(caller, clients, monkeypatch):
    from artlens_api import ratelimit

    ratelimit.clear_local()
    clients["valkey"] = ValkeyFailsOnSecondCall()
    monkeypatch.setattr(main, "gallery_connection", lambda settings: pytest.fail("database touched"))
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    response = upload(caller("203.0.113.7"))
    assert response.status_code == 503
    assert clients["valkey"].calls == 2  # the per-address limit answered; the per-key one failed
    assert not ratelimit._local  # nothing fell back to counting in memory


def test_with_valkey_down_key_lookups_are_still_limited_per_address(caller, valkey_down, monkeypatch):
    monkeypatch.setattr(main, "KEY_LOOKUPS_PER_MINUTE", 2)
    client = caller("203.0.113.7")
    codes = [
        client.get("/v1/galleries", headers={"X-API-Key": f"unknown-key-{n}-" + "x" * 20}).status_code for n in range(3)
    ]
    assert codes == [401, 401, 429]


def test_with_valkey_down_the_per_network_scan_limit_still_holds(caller, valkey_down, many_keys, no_match):
    venue = caller("203.0.113.7")
    statuses = spread_scans(venue, many_keys, main.SCANS_PER_CLIENT_PER_MINUTE + 1)
    assert statuses[-1] == 429
