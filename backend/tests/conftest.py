import pytest
from artlens_ai.search import Result
from artlens_api.config import Settings, get_settings
from artlens_api.main import app, get_clients
from fastapi.testclient import TestClient
from helpers_api import GALLERY_API_KEY, GALLERY_ID, GALLERY_KEY_ID, TEST_API_KEY


def test_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_db="db",
        api_postgres_password="api-password",
        valkey_password="password",
        valkey_api_password="api-valkey-password",
        api_docs=False,  # never from the developer's environment (API_DOCS)
    )


@pytest.fixture(autouse=True)
def active_keys(monkeypatch):
    """The key store: TEST_API_KEY is an install key (id 1) and GALLERY_API_KEY gallery 1's upload
    key (id 2). Tests may add or revoke."""
    from artlens_ai.api_keys import hash_key
    from artlens_api import keys, main

    store = {hash_key(TEST_API_KEY): 1, hash_key(GALLERY_API_KEY): GALLERY_KEY_ID}
    monkeypatch.setattr(main, "find_key", lambda _settings, digest: store.get(digest))
    keys.clear_cache()
    yield store
    keys.clear_cache()


@pytest.fixture(autouse=True)
def no_github(monkeypatch):
    """No test reaches the real GitHub (#434): without a stand-in of its own it is simply down."""
    import math

    import httpx
    from artlens_api import github

    def down(_request):
        raise httpx.ConnectError("no network in tests")

    monkeypatch.setattr(github, "_transport", httpx.MockTransport(down))
    monkeypatch.setattr(github, "_last", {"asked_at": -math.inf, "checks": None, "release": None})


@pytest.fixture(autouse=True)
def key_galleries(monkeypatch):
    """Which gallery each upload key belongs to (key id -> gallery id). Others are scan-only."""
    from artlens_api import main

    galleries = {GALLERY_KEY_ID: GALLERY_ID}
    monkeypatch.setattr(main, "find_key_gallery", lambda _settings, key_id: galleries.get(key_id))
    return galleries


class FakeValkey:
    """Counts rate-limit hits without a real cache."""

    def __init__(self):
        self.counts: dict[str, int] = {}

    def pipeline(self):
        return self

    def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        self._last = key
        return self

    def expire(self, *_, **__):
        return self

    def execute(self):
        return [self.counts[self._last], True]


@pytest.fixture
def clients(tmp_path):
    """Stand-ins for the AI settings, Qdrant and Valkey."""
    from artlens_ai.settings import Settings as AiSettings

    return {
        "ai": AiSettings(
            _env_file=None,
            postgres_user="u",
            postgres_password="p",
            postgres_db="d",
            api_postgres_password="a",
            valkey_password="v",
            qdrant_api_key="q",
            data_dir=tmp_path,
        ),
        "qdrant": object(),
        "valkey": FakeValkey(),
    }


@pytest.fixture
def client(clients):
    app.dependency_overrides[get_settings] = test_settings
    app.dependency_overrides[get_clients] = lambda: clients
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.fixture
def auth():
    return {"X-API-Key": TEST_API_KEY}


@pytest.fixture
def no_match(monkeypatch):
    """Default search behaviour for tests that only care about validation."""
    from artlens_api import main

    monkeypatch.setattr(main.search, "search", lambda *_: Result(status="no_match", confidence=0.0))
