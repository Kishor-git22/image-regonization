"""The overall request ceiling (#163) and HSTS on every response."""

import asyncio

import pytest
from artlens_api import main


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def run(ceiling, path, method="GET"):
    """Send one request through the ceiling; return the status and whether the app saw it."""
    seen = []
    sent = []

    async def app(scope, receive, send):
        seen.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        pytest.fail("the body was read")

    async def send(message):
        sent.append(message)

    ceiling.app = app
    scope = {"type": "http", "method": method, "path": path, "headers": [], "query_string": b""}
    asyncio.run(ceiling(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], bool(seen), dict(start["headers"])


@pytest.fixture
def small_limit(monkeypatch):
    monkeypatch.setattr(main, "REQUESTS_PER_MINUTE", 3)


def test_requests_past_the_ceiling_get_429_without_reaching_the_app(small_limit):
    ceiling = main.RequestCeiling(None, clock=Clock())
    assert [run(ceiling, "/v1/scan", "POST")[:2] for _ in range(3)] == [(200, True)] * 3
    status, reached, headers = run(ceiling, "/v1/scan", "POST")
    assert (status, reached) == (429, False)
    assert headers[b"retry-after"] == b"60"
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"strict-transport-security"] == b"max-age=31536000"
    assert headers[b"x-content-type-options"] == b"nosniff"


def test_the_ceiling_counts_every_v1_route_together(small_limit):
    ceiling = main.RequestCeiling(None, clock=Clock())
    for path in ("/v1/scan", "/v1/galleries", "/v1/register"):
        assert run(ceiling, path)[0] == 200
    assert run(ceiling, "/v1/artworks/met:1/image")[0] == 429


def test_the_ceiling_opens_again_in_the_next_minute(small_limit):
    clock = Clock()
    ceiling = main.RequestCeiling(None, clock=clock)
    for _ in range(4):
        run(ceiling, "/v1/scan")
    assert run(ceiling, "/v1/scan")[0] == 429
    clock.now += main.CEILING_WINDOW_SECONDS - 0.001
    assert run(ceiling, "/v1/scan")[0] == 429  # still the same minute
    clock.now += 0.001
    assert run(ceiling, "/v1/scan")[0] == 200


@pytest.mark.parametrize("path", ["/status", "/health", "/docs", "/v1"])
def test_status_and_non_v1_paths_are_never_counted_or_refused(small_limit, path):
    ceiling = main.RequestCeiling(None, clock=Clock())
    for _ in range(10):
        assert run(ceiling, path)[:2] == (200, True)
    assert ceiling.used == 0


def test_the_ceiling_is_part_of_the_app_and_answers_before_the_key_check(client, monkeypatch):
    monkeypatch.setattr(main, "REQUESTS_PER_MINUTE", 0)
    monkeypatch.setattr(main, "allow", lambda *_a, **_k: pytest.fail("a per-key or per-network limit was counted"))
    response = client.get("/v1/galleries", headers={"X-API-Key": "anything"})
    assert response.status_code == 429
    assert response.json() == {"detail": "Too many requests. Try again shortly."}
    assert client.get("/status").status_code in (200, 503)  # the monitor still gets an answer


def test_the_429_carries_cors_for_an_allowed_website(client, monkeypatch):
    origin = "https://scanner.example"
    settings = main.get_settings().model_copy(update={"cors_origins": origin})
    client.app.dependency_overrides[main.get_settings] = lambda: settings
    monkeypatch.setattr(main, "REQUESTS_PER_MINUTE", 0)
    try:
        response = client.get("/v1/galleries", headers={"Origin": origin})
    finally:
        client.app.dependency_overrides.pop(main.get_settings, None)
    assert response.status_code == 429
    assert response.headers["Access-Control-Allow-Origin"] == origin
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


@pytest.mark.parametrize("path", ["/status", "/v1/galleries", "/v1/artworks/met:1/image"])
def test_every_response_carries_hsts(client, path):
    assert client.get(path).headers["Strict-Transport-Security"] == "max-age=31536000"


def test_a_refusal_for_size_carries_hsts_too(client, auth):
    response = client.post("/v1/scan", headers={**auth, "Content-Length": str(50 * 1024 * 1024)}, content=b"")
    assert response.status_code == 413
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"
