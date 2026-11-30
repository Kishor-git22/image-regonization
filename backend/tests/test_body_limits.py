"""Request bodies are capped as they stream in, even with no Content-Length; security headers."""

import pytest
from artlens_api import main
from artlens_api.main import MAX_BATCH_BYTES, MAX_UPLOAD_BYTES
from helpers_api import GALLERY_API_KEY, make_image

CHUNK = 256 * 1024
BOUNDARY = "artlens-test-boundary"


def chunked(total: int, sent: list[int]):
    """A body of `total` bytes sent in chunks with no Content-Length; records what was pulled."""

    def stream():
        while sum(sent) < total:
            piece = min(CHUNK, total - sum(sent))
            sent.append(piece)
            yield b"\0" * piece

    return stream()


def test_a_chunked_scan_over_8_mb_is_refused(client, auth, monkeypatch):
    monkeypatch.setattr(main, "read_image", lambda *_: pytest.fail("decoded"))
    headers = auth | {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
    response = client.post("/v1/scan", headers=headers, content=chunked(MAX_UPLOAD_BYTES * 4, []))
    assert response.status_code == 413
    assert response.json() == {"detail": "Image is larger than 8 MB"}


def test_the_api_stops_reading_a_chunked_body_once_it_passes_the_limit():
    """Driven as a bare ASGI app: counts how much of the body the API actually pulls."""
    import asyncio

    pulled = []
    total_chunks = (MAX_UPLOAD_BYTES * 4) // CHUNK

    async def receive():
        pulled.append(CHUNK)
        return {"type": "http.request", "body": b"\0" * CHUNK, "more_body": len(pulled) < total_chunks}

    async def app(scope, receive, send):  # a route that reads the whole body
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/v1/scan", "headers": [], "query_string": b""}
    asyncio.run(main.BodyLimitAndHeaders(app)(scope, receive, send))
    assert sent[0]["status"] == 413
    limit = MAX_UPLOAD_BYTES + main.MULTIPART_OVERHEAD_BYTES
    assert sum(pulled) <= limit + CHUNK < MAX_UPLOAD_BYTES * 4  # stopped one chunk past the limit


def test_a_chunked_batch_over_its_limit_is_refused(client, monkeypatch):
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    headers = {"X-API-Key": GALLERY_API_KEY, "Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
    response = client.post("/v1/events/1/artworks", headers=headers, content=chunked(MAX_BATCH_BYTES + CHUNK, []))
    assert response.status_code == 413
    assert response.json() == {"detail": "The photos are larger than 80 MB in total"}


def test_a_chunked_scan_under_the_limit_still_works(client, auth, no_match):
    image = make_image()
    body = (
        (
            f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="image"; filename="p.jpg"\r\n'
            "Content-Type: image/jpeg\r\n\r\n"
        ).encode()
        + image
        + f"\r\n--{BOUNDARY}--\r\n".encode()
    )
    headers = auth | {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
    response = client.post("/v1/scan", headers=headers, content=iter([body[:1000], body[1000:]]))
    assert response.status_code == 200


def test_a_declared_oversized_scan_is_refused_with_its_message(client, auth):
    headers = auth | {"Content-Length": str(20 * 1024 * 1024)}
    response = client.post("/v1/scan", headers=headers, content=b"")
    assert response.status_code == 413
    assert response.json() == {"detail": "Image is larger than 8 MB"}


def test_a_declared_oversized_batch_is_refused_with_its_message(client):
    headers = {"X-API-Key": GALLERY_API_KEY, "Content-Length": str(MAX_BATCH_BYTES + 1)}
    response = client.post("/v1/events/1/artworks", headers=headers, content=b"")
    assert response.status_code == 413
    assert response.json() == {"detail": "The photos are larger than 80 MB in total"}


# ---------- driven as a bare ASGI app ----------

SCAN_LIMIT = MAX_UPLOAD_BYTES + main.MULTIPART_OVERHEAD_BYTES


def run(app, scope_headers=(), body_sizes=(), path="/v1/scan", sent=None):
    """Run BodyLimitAndHeaders around `app`, feeding bodies of these sizes; return what was sent
    (also collected in `sent`, if given, so it survives an exception)."""
    import asyncio

    chunks = [{"type": "http.request", "body": b"\0" * n, "more_body": True} for n in body_sizes]
    if chunks:
        chunks[-1]["more_body"] = False

    async def receive():
        return chunks.pop(0) if chunks else {"type": "http.request", "body": b"", "more_body": False}

    sent = [] if sent is None else sent

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": path, "headers": list(scope_headers), "query_string": b""}
    asyncio.run(main.BodyLimitAndHeaders(app)(scope, receive, send))
    return sent


async def reads_everything(scope, receive, send):
    while (await receive()).get("more_body"):
        pass
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def test_a_declared_oversized_body_is_refused_before_any_of_it_is_read():
    import asyncio

    async def receive():
        pytest.fail("the body was read")

    sent = []

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/scan",
        "headers": [(b"content-length", str(SCAN_LIMIT + 1).encode())],
        "query_string": b"",
    }
    asyncio.run(main.BodyLimitAndHeaders(reads_everything)(scope, receive, send))
    assert sent[0]["status"] == 413


def test_a_body_of_exactly_the_limit_gets_through():
    sent = run(reads_everything, body_sizes=[SCAN_LIMIT - 1000, 1000])
    assert sent[0]["status"] == 200


def test_a_body_one_byte_over_the_limit_is_refused():
    sent = run(reads_everything, body_sizes=[SCAN_LIMIT, 1])
    assert sent[0]["status"] == 413


def test_a_limit_hit_after_the_response_started_is_raised_not_answered_twice():
    from fastapi import HTTPException

    async def answers_then_reads(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while (await receive()).get("more_body"):
            pass

    sent = []
    with pytest.raises(HTTPException):
        run(answers_then_reads, body_sizes=[SCAN_LIMIT, 1], sent=sent)
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]  # no second 413


def test_another_http_error_is_raised_unchanged():
    from fastapi import HTTPException

    async def bad_request(scope, receive, send):
        raise HTTPException(status_code=400, detail="bad")

    sent = []
    with pytest.raises(HTTPException) as caught:
        run(bad_request, sent=sent)
    assert caught.value.status_code == 400
    assert sent == []  # not turned into a 413


@pytest.mark.parametrize(
    ("method", "path", "headers", "status"),
    [
        ("get", "/v1/galleries", {}, 401),
        ("get", "/no-such-page", {}, 404),
        ("post", "/v1/scan", {"Content-Length": str(20 * 1024 * 1024)}, 413),
    ],
)
def test_every_response_says_nosniff_and_json_is_not_stored(client, method, path, headers, status):
    response = getattr(client, method)(path, headers=headers)
    assert response.status_code == status
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_an_image_keeps_its_default_caching_but_says_nosniff(client, auth, clients, monkeypatch):
    path = clients["ai"].data_dir / "images" / "met" / "1.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(make_image())

    class Row:
        def execute(self, *_):
            return self

        def fetchone(self):
            return ("images/met/1.jpg",)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(main, "catalog_connection", lambda settings: Row())
    response = client.get("/v1/artworks/met:1/image", headers=auth)
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "no-store" not in response.headers.get("Cache-Control", "")


def test_a_non_ascii_digit_content_length_does_not_crash_the_check():
    """'²' passes str.isdigit() but is not a number: it must never reach int() and give a 500."""
    import asyncio

    sent = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/scan",
        "headers": [(b"content-length", "²".encode("latin-1"))],
    }
    asyncio.run(main.BodyLimitAndHeaders(app)(scope, receive, send))
    assert sent[0]["status"] == 204
