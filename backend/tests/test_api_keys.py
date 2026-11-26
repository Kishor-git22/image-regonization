"""Per-install API keys: only active keys in the store get in, and revoking one takes effect."""

import os

import psycopg
import pytest
from artlens_ai import api_keys
from artlens_ai.api_keys import hash_key
from artlens_api import keys, main
from helpers_api import TEST_API_KEY

# Taken at import, before the autouse fixture swaps it for a dict lookup.
REAL_FIND_KEY = main.find_key
REAL_CATALOG_CONNECTION = main.catalog_connection
integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

OTHER_KEY = "o" * 43


def galleries(client, key=None):
    headers = {} if key is None else {"X-API-Key": key}
    return client.get("/v1/galleries", headers=headers)


@pytest.fixture(autouse=True)
def no_catalog(monkeypatch):
    class Empty:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(main, "catalog_connection", lambda *_: Empty())
    monkeypatch.setattr(main.galleries, "list_galleries", lambda _connection: [])


def test_an_active_install_key_gets_in(client):
    assert galleries(client, TEST_API_KEY).status_code == 200


@pytest.mark.parametrize("key", [None, "", "wrong-" + "x" * 40, "k" * 1000])
def test_a_missing_wrong_or_oversized_key_is_refused(client, key):
    response = galleries(client, key)
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing API key"


def test_each_install_has_its_own_key(client, active_keys):
    assert galleries(client, OTHER_KEY).status_code == 401
    active_keys[hash_key(OTHER_KEY)] = 2
    keys.clear_cache()
    assert galleries(client, OTHER_KEY).status_code == 200
    assert galleries(client, TEST_API_KEY).status_code == 200


def test_a_revoked_key_stops_working_once_the_cache_expires(client, active_keys, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(keys.time, "monotonic", lambda: clock[0])
    assert galleries(client, TEST_API_KEY).status_code == 200
    del active_keys[hash_key(TEST_API_KEY)]  # revoked in the database
    assert galleries(client, TEST_API_KEY).status_code == 200  # still cached
    clock[0] += keys.CACHE_SECONDS + 1
    assert galleries(client, TEST_API_KEY).status_code == 401


def test_only_the_hash_is_looked_up_and_answers_are_cached(client, monkeypatch):
    asked = []
    monkeypatch.setattr(main, "find_key", lambda _s, digest: asked.append(digest) or 1)
    for _ in range(3):
        galleries(client, TEST_API_KEY)
    for _ in range(3):
        galleries(client, "unknown-" + "u" * 40)
    assert asked == [hash_key(TEST_API_KEY), hash_key("unknown-" + "u" * 40)]
    assert TEST_API_KEY not in asked


def test_an_oversized_key_is_never_looked_up(client, monkeypatch):
    monkeypatch.setattr(main, "find_key", lambda *_: pytest.fail("looked up"))
    assert galleries(client, "k" * (keys.MAX_KEY_LENGTH + 1)).status_code == 401


def test_each_pool_drops_its_oldest_entry_when_full(monkeypatch):
    monkeypatch.setattr(keys, "MAX_MISSES", 3)
    for n in range(10):
        keys.key_id(f"junk-{n}", lambda _digest: None)
    assert len(keys._unknown) == 3


def test_a_flood_of_random_keys_never_pushes_out_a_real_install(monkeypatch):
    monkeypatch.setattr(keys, "MAX_MISSES", 5)
    monkeypatch.setattr(keys, "MAX_LOOKUPS_PER_SECOND", 1_000)  # the flood itself is tested elsewhere
    looked_up = []

    def find(digest):
        looked_up.append(digest)
        return 1 if digest == hash_key(TEST_API_KEY) else None

    assert keys.key_id(TEST_API_KEY, find) == 1
    for n in range(100):
        keys.key_id(f"junk-{n}", find)
    looked_up.clear()
    assert keys.key_id(TEST_API_KEY, find) == 1
    assert looked_up == []  # still answered from the cache


def test_an_unknown_key_is_forgotten_sooner_than_a_known_one(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(keys.time, "monotonic", lambda: clock[0])
    store = {}
    keys.key_id("new-install-key", lambda digest: store.get(digest))  # tried before it exists
    store[hash_key("new-install-key")] = 7  # then created
    clock[0] += keys.MISS_SECONDS + 1
    assert keys.MISS_SECONDS < keys.CACHE_SECONDS
    assert keys.key_id("new-install-key", lambda digest: store.get(digest)) == 7


def test_lookups_are_limited_per_caller_before_the_database(client, monkeypatch):
    counted = []

    def allow(cache, key, limit=None):
        counted.append((key, limit))
        return not key.startswith("key-lookup-ip:")

    monkeypatch.setattr(main, "allow", allow)
    monkeypatch.setattr(main, "find_key", lambda *_: pytest.fail("the database was asked"))
    assert galleries(client, "guess-" + "g" * 40).status_code == 429
    assert counted == [("key-lookup-ip:testclient", main.KEY_LOOKUPS_PER_MINUTE)]


def test_a_cached_key_is_not_counted_against_the_lookup_limit(client, monkeypatch):
    galleries(client, TEST_API_KEY)  # now cached
    counted = []
    monkeypatch.setattr(main, "allow", lambda cache, key, limit=None: counted.append(key) or True)
    assert galleries(client, TEST_API_KEY).status_code == 200
    assert not any(key.startswith("key-lookup-ip:") for key in counted)


class FakeConnection:
    def __init__(self, row):
        self.row, self.asked = row, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params):
        self.asked.append((query, params))
        return self

    def fetchone(self):
        return self.row


@pytest.mark.parametrize(("row", "expected"), [((42,), 42), (None, None)])
def test_the_real_lookup_reads_the_id_by_hash(monkeypatch, clients, row, expected):
    connection = FakeConnection(row)
    monkeypatch.setattr(main, "catalog_connection", lambda _settings: connection)
    assert REAL_FIND_KEY(clients["ai"], "ab" * 32) == expected
    assert connection.asked == [(keys.LOOKUP, ("ab" * 32,))]


def test_without_the_key_store_nobody_gets_in(client, monkeypatch):
    def down(*_):
        raise psycopg.OperationalError("password=hunter2")

    monkeypatch.setattr(main, "find_key", down)
    response = galleries(client, TEST_API_KEY)
    assert response.status_code == 503
    assert "hunter2" not in response.text


def test_the_lookup_reads_active_keys_by_hash():
    assert "key_hash = %s" in keys.LOOKUP
    assert "revoked_at IS NULL" in keys.LOOKUP


@integration
def test_the_api_role_finds_an_active_key_and_not_a_revoked_one(monkeypatch):
    from artlens_ai.db import connect
    from artlens_ai.settings import Settings as AiSettings

    monkeypatch.setattr(main, "catalog_connection", REAL_CATALOG_CONNECTION)  # the real database
    settings = AiSettings()
    with connect(settings) as owner:
        key_id, key = api_keys.create(owner, "Lookup test")
        try:
            assert REAL_FIND_KEY(settings, hash_key(key)) == key_id  # as artlens_api
            assert REAL_FIND_KEY(settings, hash_key("not-a-key")) is None
            api_keys.revoke(owner, key_id)
            assert REAL_FIND_KEY(settings, hash_key(key)) is None
        finally:
            owner.execute("DELETE FROM api_keys WHERE id = %s", (key_id,))
            owner.commit()


def test_lookups_are_capped_per_second_even_without_valkey(monkeypatch):
    monkeypatch.setattr(keys, "MAX_LOOKUPS_PER_SECOND", 3)
    monkeypatch.setattr(keys.time, "monotonic", lambda: 500.2)
    for n in range(3):
        keys.key_id(f"guess-{n}", lambda _digest: None)
    with pytest.raises(keys.TooManyLookups):
        keys.key_id("guess-3", lambda _digest: pytest.fail("looked up past the cap"))
    assert keys.key_id("guess-0", lambda _digest: pytest.fail("cached miss looked up")) is None


def test_the_cap_resets_each_second(monkeypatch):
    monkeypatch.setattr(keys, "MAX_LOOKUPS_PER_SECOND", 1)
    clock = [10.0]
    monkeypatch.setattr(keys.time, "monotonic", lambda: clock[0])
    keys.key_id("a-key", lambda _digest: None)
    clock[0] = 11.0
    assert keys.key_id("b-key", lambda _digest: None) is None


def test_over_the_cap_a_request_gets_429(client, monkeypatch):
    monkeypatch.setattr(keys, "MAX_LOOKUPS_PER_SECOND", 0)
    monkeypatch.setattr(main, "find_key", lambda *_: pytest.fail("the database was asked"))
    assert galleries(client, "guess-" + "g" * 40).status_code == 429


@pytest.mark.parametrize(
    ("host", "bucket"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff::9", "2001:db8:1:2::/64"),  # same /64, same bucket
        ("::ffff:203.0.113.9", "203.0.113.9"),
        ("testclient", "testclient"),
    ],
)
def test_the_lookup_limit_counts_ipv6_callers_per_64(host, bucket):
    from types import SimpleNamespace

    assert main.lookup_bucket(SimpleNamespace(client=SimpleNamespace(host=host))) == bucket


def test_create_and_revoke_are_logged_without_the_key(caplog):
    class Connection:
        def execute(self, *_):
            return self

        def fetchone(self):
            return (9,)

        def commit(self):
            pass

    with caplog.at_level("INFO"):
        _, key = api_keys.create(Connection(), "Audit test")
        api_keys.revoke(Connection(), 9)
    assert "install access created: id=9 label='Audit test'" in caplog.text
    assert "install access revoked: id=9" in caplog.text
    assert key not in caplog.text and hash_key(key) not in caplog.text
