"""Every /v1 read route is rate-limited per API key, apart from scans."""

import pytest
from artlens_api import main

READ_ROUTES = [
    "/v1/artworks/met:1/image",
    "/v1/artworks/met:1/skeleton",
    "/v1/galleries",
    "/v1/galleries/1/events",
]


@pytest.mark.parametrize("route", READ_ROUTES)
def test_a_read_over_the_limit_gets_429_before_any_work(client, auth, monkeypatch, route):
    seen = []

    def over_limit(cache, key, limit=None):
        if key.startswith("key-lookup-ip:"):  # the key check's own limit, before this one
            return True
        seen.append((key, limit))
        return False

    monkeypatch.setattr(main, "allow", over_limit)
    monkeypatch.setattr(main, "catalog_connection", lambda *_: pytest.fail("the database was used"))
    monkeypatch.setattr(main, "stored_file", lambda *_: pytest.fail("a file was looked up"))
    response = client.get(route, headers=auth)
    assert response.status_code == 429
    assert seen == [(f"read:{auth['X-API-Key']}", main.READS_PER_MINUTE)]


@pytest.mark.parametrize("route", READ_ROUTES)
def test_a_read_without_the_key_is_refused_before_it_is_counted(client, monkeypatch, route):
    monkeypatch.setattr(main, "allow", lambda *_a, **_k: pytest.fail("counted without a key"))
    assert client.get(route).status_code == 401


def test_reads_are_counted_apart_from_scans(client, auth, monkeypatch):
    keys = []
    monkeypatch.setattr(
        main, "allow", lambda cache, key, limit=None: key.startswith("key-lookup-ip:") or keys.append(key) or False
    )
    client.get("/v1/galleries", headers=auth)
    assert keys == [f"read:{auth['X-API-Key']}"]  # never the scan bucket, which uses the bare key


def test_the_real_counter_keeps_reads_and_scans_apart(client, auth, clients, monkeypatch):
    monkeypatch.setattr(main.galleries, "list_galleries", lambda _connection: [])
    monkeypatch.setattr(main, "catalog_connection", lambda *_: _NoConnection())
    for _ in range(3):
        assert client.get("/v1/galleries", headers=auth).status_code == 200
    counts = clients["valkey"].counts
    counts.pop(lookup_bucket(), None)  # the key check's one lookup before the key was cached
    assert sorted(counts.values()) == [3]  # one bucket, for reads only
    # Not an image: refused (415) after it is counted as a scan.
    client.post("/v1/scan", headers=auth, files={"image": ("x.jpg", b"not an image", "image/jpeg")})
    # The scan got its own buckets (per install and per network), none shared with reads.
    assert sorted(counts.values()) == [1, 1, 3]


def test_reads_stop_at_the_limit_with_the_real_counter(client, auth, monkeypatch):
    monkeypatch.setattr(main, "READS_PER_MINUTE", 2)
    monkeypatch.setattr(main.galleries, "list_galleries", lambda _connection: [])
    monkeypatch.setattr(main, "catalog_connection", lambda *_: _NoConnection())
    codes = [client.get("/v1/galleries", headers=auth).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def lookup_bucket() -> str:
    import hashlib

    return f"rate:{hashlib.sha256(b'key-lookup-ip:testclient').hexdigest()[:32]}"


class _NoConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False
