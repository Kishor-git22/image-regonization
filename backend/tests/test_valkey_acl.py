"""The API's Valkey user (#205): only the keys and commands the API uses, nothing else."""

import os

import pytest
import redis
from artlens_ai import index
from artlens_api import health, main
from artlens_api.config import Settings
from artlens_api.ratelimit import allow

live = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")


def settings() -> Settings:
    return Settings(
        _env_file=None, postgres_db="d", api_postgres_password="a", valkey_password="admin", valkey_api_password="api"
    )


def test_the_health_check_connects_as_the_api_user(monkeypatch):
    used = {}

    class Client:
        def __init__(self, **kwargs):
            used.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def ping(self):
            return True

    monkeypatch.setattr(health.redis, "Redis", Client)
    health.check_valkey(settings())
    assert used["username"] == "artlens_api"
    assert used["password"] == "api"


def test_the_api_clients_connect_as_the_api_user(monkeypatch):
    used = {}
    monkeypatch.setattr(main, "_clients", {})
    monkeypatch.setattr(main, "AiSettings", lambda: object())
    monkeypatch.setattr(main, "get_settings", settings)
    monkeypatch.setattr(main.index, "qdrant", lambda _: object())
    monkeypatch.setattr(main.index, "valkey", lambda _, username, password: used.update(user=username, pw=password))
    main.get_clients()
    assert used == {"user": "artlens_api", "pw": "api"}


def test_the_ingest_client_still_uses_the_admin_user_by_default(monkeypatch):
    used = {}
    monkeypatch.setattr(index.redis, "Redis", lambda **kwargs: used.update(kwargs))

    class Ai:
        valkey_host, valkey_port = "h", 1
        valkey_password = settings().valkey_password

    index.valkey(Ai())
    assert used["username"] is None and used["password"] == "admin"
    index.valkey(Ai(), "artlens_api", "api")
    assert used["username"] == "artlens_api" and used["password"] == "api"
    index.valkey(Ai(), "u", "")
    assert used["password"] == ""  # an empty password never falls back to the admin one


@pytest.fixture
def api_cache():
    live_settings = Settings()
    client = redis.Redis(
        host=live_settings.valkey_host,
        port=live_settings.valkey_port,
        username=live_settings.valkey_api_user,
        password=live_settings.valkey_api_password.get_secret_value(),
        socket_timeout=5,
    )
    yield client
    client.close()


@live
def test_the_api_user_can_do_what_the_api_does(api_cache):
    assert api_cache.ping()
    assert allow(api_cache, "acl-test-key", limit=1000, fail_closed=True)
    artwork = "acl-test:1"
    phash = 0x0123456789ABCDEF
    pipeline = api_cache.pipeline()
    for key in index.bands(phash):
        pipeline.sadd(key, artwork)
    pipeline.hset(index.phash_values_key(), artwork, str(phash))
    pipeline.execute()
    try:
        assert artwork in index.phash_lookup(api_cache, phash)
    finally:
        pipeline = api_cache.pipeline()
        for key in index.bands(phash):
            pipeline.srem(key, artwork)
        pipeline.hdel(index.phash_values_key(), artwork)
        pipeline.execute()


@live
@pytest.mark.parametrize(
    "command",
    [
        ("FLUSHALL",),
        ("CONFIG", "GET", "*"),
        ("KEYS", "*"),
        ("ACL", "LIST"),
        ("DEL", "rate:anything"),
        ("SET", "other:key", "x"),
        ("GET", "rate:anything"),  # an allowed key, but GET is not an allowed command
        ("PUBLISH", "channel", "x"),
        # Allowed commands on a key outside rate:* and phash:*: the key patterns refuse these.
        ("INCR", "other:key"),
        ("HSET", "other:key", "f", "v"),
        ("SADD", "other:key", "x"),
    ],
    ids=lambda c: " ".join(c[:2]) + (" (command not allowed)" if c[0] == "GET" else ""),
)
def test_the_api_user_is_refused_everything_else(api_cache, command):
    with pytest.raises(redis.exceptions.NoPermissionError):
        api_cache.execute_command(*command)
