import hmac
import io
import ipaddress
import logging
import math
import re
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import psycopg
from artlens_ai import build_index, embedding, index, photo, search, timing
from artlens_ai.api_keys import hash_key
from artlens_ai.fingerprint import ImageError
from artlens_ai.settings import Settings as AiSettings
from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import APIKeyHeader
from PIL import Image
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.datastructures import MutableHeaders
from starlette.middleware.cors import CORSMiddleware

from artlens_api import (
    activity,
    catalog,
    contributions,
    errors,
    galleries,
    github,
    keys,
    live,
    metrics,
    results,
    standby,
    team,
    thumbnails,
    uploads,
)
from artlens_api.config import Settings, get_settings
from artlens_api.health import CHECK_ERRORS, CHECKS
from artlens_api.ratelimit import RateLimitUnavailable, allow

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 64 * 1024
# An upload batch to a gallery event: up to 10 photos plus their details.
UPLOAD_BATCH_PATH = re.compile(r"^/v1/events/[^/]+/artworks$")
MAX_BATCH_BYTES = uploads.MAX_PHOTOS * MAX_UPLOAD_BYTES + 256 * 1024
# One test result (#434) is a few numbers.
RESULTS_PATH = "/v1/results"
MAX_RESULT_BYTES = 8 * 1024
MIN_SIDE_PX = 64
MAX_SIDE_PX = 8000
# Checked from the header before the full decode: an 8000 x 8000 PNG would otherwise take
# about 192 MB of memory. Today's phones take 12-24 MP photos, so they all pass.
MAX_PIXELS = 25_000_000
# Heavy image work (decoding, matching, saving) allowed at once in this process. Beyond it a
# request waits up to DECODE_WAIT_SECONDS, then gets a 503 to retry, instead of piling up in memory.
# Upload batches (up to 10 photos and a database write) have their own single slot, so they can
# never take the scans' capacity.
MAX_CONCURRENT_DECODES = 4
MAX_CONCURRENT_UPLOADS = 1
DECODE_WAIT_SECONDS = 10
# Uploads wait longer: a batch of up to 10 photos holds the single slot while they are shrunk.
UPLOAD_WAIT_SECONDS = 30
# The artworks table's reference to events (migration 004), named by Postgres.
EVENT_FOREIGN_KEY = "artworks_event_id_fkey"
_decode_slots = threading.BoundedSemaphore(MAX_CONCURRENT_DECODES)
_upload_slots = threading.BoundedSemaphore(MAX_CONCURRENT_UPLOADS)
IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")

SettingsDep = Annotated[Settings, Depends(get_settings)]

# /health reports which services are down and opens a database connection per call, so only
# this machine may ask (the deploy check), and, when HEALTH_TOKEN is set, only with that token in
# X-Health-Token (#263): then even a proxy that connects from loopback can't expose it.
# The app reads only the connection's address, never
# X-Forwarded-For itself. Behind a reverse proxy this holds only if the proxy APPENDS the caller
# to X-Forwarded-For (never passes the client's header through) and uvicorn trusts just that
# proxy: never run it with --forwarded-allow-ips='*'. Otherwise outside callers look local.
# Image, line-drawing and gallery reads per API key a minute. One scan screen loads a few images.
READS_PER_MINUTE = 600

# HTTPS is ended by the proxy in front (docs/instabox.md); this tells browsers to keep using it.
HSTS = "max-age=31536000"

# One set of clients for the process: each opens a connection pool.
_clients: dict[str, object] = {}


def get_clients() -> dict[str, object]:
    if not _clients:
        ai_settings = AiSettings()
        settings = get_settings()
        _clients.update(
            ai=ai_settings,
            qdrant=index.qdrant(ai_settings),
            valkey=index.valkey(ai_settings, settings.valkey_api_user, settings.valkey_api_password.get_secret_value()),
        )
    return _clients


ClientsDep = Annotated[dict, Depends(get_clients)]


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()  # refuse to start with missing or weak configuration
    errors.init_error_tracking(settings)
    clients = get_clients()
    activity.configure(clients["ai"].data_dir)
    stop_metrics = metrics.serve(settings)
    stop_deleting = contributions.keep_deleting(clients["ai"].data_dir)
    try:
        yield
    finally:
        stop_deleting()
        stop_metrics()
        _clients.clear()


# The docs routes are off unless API_DOCS is set (see the routes below), so FastAPI's own are not
# registered at all.
app = FastAPI(title="ArtLens API", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

# ---------- what the public API docs say (api-docs/, #462) ----------
# Text and examples only: nothing in this block changes what the API accepts or answers.

BUSY = "The service is busy or unavailable. Try again shortly."
KEY_REFUSALS = {
    401: "The key is missing, wrong or revoked.",
    429: "Too many requests. Wait a minute and try again.",
    503: BUSY,
}
# These only read the header (auto_error=False): require_api_key and require_team_key do the checking.
# Declared as security schemes, so every sample request in the docs carries its key header.
ScanKeyHeader = APIKeyHeader(
    name="X-API-Key",
    scheme_name="ScanKey",
    description="Your scan key or gallery upload key.",
    auto_error=False,
)
TeamKeyHeader = APIKeyHeader(
    name="X-Team-Key",
    scheme_name="TeamKey",
    description="Your team key. Scan and upload keys are refused.",
    auto_error=False,
)

ResultsKeyHeader = APIKeyHeader(
    name="X-Results-Key",
    scheme_name="ResultsKey",
    description="A results key, for the ArtLens test scripts. Every other key is refused.",
    auto_error=False,
)

ARTIST_EXAMPLE = {"name": "Vincent van Gogh", "life": "1853–1890", "nationality": "Dutch", "bio": None}
ARTWORK_EXAMPLE = {
    "id": "met:436535",
    "title": "Wheat Field with Cypresses",
    "date": "1889",
    "medium": "Oil on canvas",
    "dimensions": "28 7/8 × 36 3/4 in. (73.2 × 93.4 cm)",
    "image_url": "/v1/artworks/met:436535/image",
    "source": "The Metropolitan Museum of Art",
    "source_url": "https://www.metmuseum.org/art/collection/search/436535",
    "licence": "CC0",
    "credit_line": "Purchase, The Annenberg Foundation Gift, 1993",
}
GALLERY_EXAMPLE = {"id": 1, "name": "Example Gallery", "city": "Chennai", "latitude": 13.0827, "longitude": 80.2707}


def documented(refusals: dict[int, str], example: dict | None = None, status: int = 200, image: str = "") -> dict:
    """An endpoint's `responses` for the docs: its refusals, and an example or image type for its answer."""
    text = {"type": "string"}
    responses: dict = {}
    for code, description in refusals.items():
        # A 422 from the framework's own checks lists the wrong fields; every other refusal is one sentence.
        detail = {"anyOf": [text, {"type": "array", "items": {"type": "object"}}]} if code == 422 else text
        schema = {"type": "object", "properties": {"detail": detail}}
        responses[code] = {"description": description, "content": {"application/json": {"schema": schema}}}
    if example is not None:
        responses[status] = {"content": {"application/json": {"example": example}}}
    if image:
        responses[status] = {"content": {image: {"schema": {"type": "string", "format": "binary"}}}}
    return responses


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
    """The framework's 422, except for a test result (#434): repeating a NaN from it back would be a 500."""
    if request.url.path == RESULTS_PATH:
        return JSONResponse({"detail": "The result has a missing, unknown or impossible value"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


def require_docs(settings: SettingsDep) -> None:
    """The API docs list every endpoint, so they answer only when API_DOCS is turned on."""
    if not settings.api_docs:
        raise HTTPException(status_code=404, detail="Not Found")


DocsDep = Annotated[None, Depends(require_docs)]


@app.get("/openapi.json", include_in_schema=False)
def openapi_schema(_: DocsDep) -> JSONResponse:
    return JSONResponse(app.openapi())


@app.get("/docs", include_in_schema=False)
def swagger_docs(_: DocsDep) -> HTMLResponse:
    return get_swagger_ui_html(openapi_url="/openapi.json", title="ArtLens API")


@app.get("/redoc", include_in_schema=False)
def redoc_docs(_: DocsDep) -> HTMLResponse:
    return get_redoc_html(openapi_url="/openapi.json", title="ArtLens API")


# First, so innermost: its refusals are logged and get the same headers as every other answer.
app.add_middleware(
    standby.Standby,
    settings=lambda app: app.dependency_overrides.get(get_settings, get_settings)(),
    data_dir=lambda app: app.dependency_overrides.get(get_clients, get_clients)()["ai"].data_dir,
)


class BodyLimitAndHeaders:
    """Caps every request body and adds security headers to every response.

    The cap holds whether or not the client declares a Content-Length: a declared oversized body
    is refused before it is read, and a chunked one is counted as it arrives and stopped with 413
    as soon as it passes the limit, so the rest is never read or spooled to disk.
    Every response gets `X-Content-Type-Options: nosniff`; JSON responses also `Cache-Control:
    no-store`. Images keep their default caching (they hold no user data)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        batch = scope["method"] == "POST" and UPLOAD_BATCH_PATH.match(scope["path"])
        limit = MAX_BATCH_BYTES if batch else MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES
        detail = "The photos are larger than 80 MB in total" if batch else "Image is larger than 8 MB"
        if scope["path"].rstrip("/") == RESULTS_PATH:
            limit, detail = MAX_RESULT_BYTES, "The result is larger than 8 kB"
        started = False

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Strict-Transport-Security"] = HSTS
                if headers.get("content-type", "").startswith("application/json"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        declared = dict(scope["headers"]).get(b"content-length", b"").decode("latin-1")
        if declared.isascii() and declared.isdigit() and int(declared) > limit:
            await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send_with_headers)
            return

        received = 0

        async def counted_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(status_code=413, detail=detail)
                if not message.get("more_body", False):
                    activity.mark(Request(scope), "body")
            return message

        try:
            await self.app(scope, counted_receive, send_with_headers)
        except HTTPException as exc:
            # Raised while reading the body outside a route (FastAPI answers it inside routes).
            if started or exc.status_code != 413:
                raise
            await JSONResponse({"detail": exc.detail}, status_code=413)(scope, receive, send_with_headers)


app.add_middleware(BodyLimitAndHeaders)


@app.middleware("http")
async def log_activity(request: Request, call_next):
    # Registered after the size limit, so it wraps it and logs its refusals too.
    if not request.url.path.startswith("/v1/"):
        return await call_next(request)
    started = time.perf_counter()
    activity.start_clock(request, started)
    try:
        response = await call_next(request)
    except Exception:
        activity.record(request, 500, started)
        raise
    activity.record(request, response.status_code, started)
    return response


# Requests to /v1 a minute from all callers together (#163): the last line behind the per-key and
# per-network limits, so a flood from many addresses can't take the one worker down. Counted in
# this process, which is exact because the API runs a single worker (artlens-api.service).
REQUESTS_PER_MINUTE = 3000
CEILING_WINDOW_SECONDS = 60


class RequestCeiling:
    """Refuses /v1 requests with 429 once REQUESTS_PER_MINUTE is reached, before the body is read.

    /status stays outside it, so the uptime monitor still sees the API while it is busy."""

    def __init__(self, app, clock=time.monotonic):
        self.app = app
        self.clock = clock
        self.lock = threading.Lock()
        self.window_ends = 0.0
        self.used = 0

    def admit(self) -> bool:
        with self.lock:
            now = self.clock()
            if now >= self.window_ends:
                if self.used > REQUESTS_PER_MINUTE:
                    logger.warning("request ceiling: %d refused last minute", self.used - REQUESTS_PER_MINUTE)
                self.window_ends, self.used = now + CEILING_WINDOW_SECONDS, 0
            self.used += 1
            return self.used <= REQUESTS_PER_MINUTE

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/v1/") and not self.admit():
            response = JSONResponse(
                {"detail": "Too many requests. Try again shortly."},
                status_code=429,
                headers={
                    "Retry-After": str(CEILING_WINDOW_SECONDS),
                    "Cache-Control": "no-store",
                    "Strict-Transport-Security": HSTS,
                    "X-Content-Type-Options": "nosniff",
                },
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


app.add_middleware(RequestCeiling)


class BrowserAccess:
    """CORS for the websites in CORS_ORIGINS only (the dashboard and team pages). Off when empty.

    Outermost, so refusals (413, 429) carry the header too and the page can show them. Exact
    origins, no credentials (the key travels in X-API-Key, never a cookie), only the methods and
    headers listed below. Built from the settings on first use, so tests can override them.
    """

    def __init__(self, app):
        self.app = app
        self.built: dict[tuple[str, ...], CORSMiddleware] = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = scope["app"].dependency_overrides.get(get_settings, get_settings)()
        origins = tuple(settings.cors_origin_list)
        if not origins:
            await self.app(scope, receive, send)
            return
        if origins not in self.built:
            self.built[origins] = CORSMiddleware(
                self.app,
                allow_origins=list(origins),
                allow_methods=["GET", "POST"],
                allow_headers=["X-API-Key", "X-Install-Id", "X-Team-Key"],
                allow_credentials=False,
                max_age=600,
            )
        await self.built[origins](scope, receive, send)


app.add_middleware(BrowserAccess)


def find_key(ai_settings: AiSettings, digest: str) -> int | None:
    with catalog_connection(ai_settings) as connection:
        row = connection.execute(keys.LOOKUP, (digest,)).fetchone()
    return row[0] if row else None


def find_key_gallery(ai_settings: AiSettings, key_id: int) -> int | None:
    """The gallery an active key may upload to, or None. Read fresh on every upload, never
    cached, so revoking a gallery's key stops its uploads at once."""
    with catalog_connection(ai_settings) as connection:
        return uploads.key_gallery(connection, key_id)


# Who a per-network limit counts is the connection's address (see lookup_bucket). Behind a
# reverse proxy, uvicorn must trust only that proxy (--forwarded-allow-ips 127.0.0.1, never '*'),
# or every caller shares the proxy's bucket or can pick their own with a forged X-Forwarded-For.
# Scans per network a minute, on top of each install's own limit. High on purpose: at a gallery
# event many visitors share the venue's one address. It stops one caller with many keys.
SCANS_PER_CLIENT_PER_MINUTE = 300

# Key lookups that miss the cache, per caller IP a minute. Installs with a working key are
# answered from the cache, so this only slows down someone trying many keys.
KEY_LOOKUPS_PER_MINUTE = 30


def lookup_bucket(request: Request) -> str:
    """Who the per-IP key-lookup limit counts. An IPv6 caller usually holds a whole /64, so it
    is counted per /64, not per address it can rotate through. Behind a reverse proxy, uvicorn
    must trust only that proxy (--forwarded-allow-ips), or all callers share one bucket."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        return str(mapped)
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def require_api_key(
    request: Request,
    clients: ClientsDep,
    settings: SettingsDep,
    x_api_key: Annotated[str | None, Depends(ScanKeyHeader)] = None,
) -> str:
    """The request's key must be an active per-install key (stored hashed, revocable)."""
    activity.mark(request, "unpack")  # FastAPI has parsed the form by the time it checks the key
    caller = lookup_bucket(request)

    def before_lookup() -> None:
        if not allow(clients["valkey"], f"key-lookup-ip:{caller}", KEY_LOOKUPS_PER_MINUTE):
            raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")

    try:
        found = keys.key_id(x_api_key or "", lambda digest: find_key(clients["ai"], digest), before_lookup)
    except keys.TooManyLookups as exc:
        raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.") from exc
    except psycopg.Error as exc:
        # Fail closed: without the key store nobody gets in.
        logger.warning("key store unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if found is None:
        if x_api_key and settings.standby:
            # It may be newer than this copy. After a 401 the app would sign up again, which it can't here.
            raise HTTPException(status_code=503, detail=standby.NO_COPY, headers=standby.RETRY_AFTER)
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    request.state.api_key_id = found
    activity.mark(request, "key")
    return x_api_key


ApiKeyDep = Annotated[str, Depends(require_api_key)]


def limited_read(api_key: ApiKeyDep, clients: ClientsDep) -> str:
    """The API key check plus a per-key limit on reads, counted apart from scans."""
    if not allow(clients["valkey"], f"read:{api_key}", READS_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")
    return api_key


ReadKeyDep = Annotated[str, Depends(limited_read)]

# Team reads (#304) per team key a minute: a dashboard refresh is a handful of calls.
TEAM_READS_PER_MINUTE = 120
TEAM_LOOKUP = "SELECT id FROM team_keys WHERE key_hash = %s AND revoked_at IS NULL"


def find_team_key(ai_settings: AiSettings, digest: str) -> int | None:
    with catalog_connection(ai_settings) as connection:
        row = connection.execute(TEAM_LOOKUP, (digest,)).fetchone()
    return row[0] if row else None


def require_team_key(
    request: Request, clients: ClientsDep, x_team_key: Annotated[str | None, Depends(TeamKeyHeader)] = None
) -> int:
    """The request's X-Team-Key must be an active team key (#304). Deny by default: install and
    gallery keys live in another table and never pass. Only the header is read, never the URL."""
    caller = lookup_bucket(request)

    def before_lookup() -> None:
        if not allow(clients["valkey"], f"key-lookup-ip:{caller}", KEY_LOOKUPS_PER_MINUTE):
            raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")

    try:
        found = keys.key_id(
            x_team_key or "", lambda digest: find_team_key(clients["ai"], digest), before_lookup, team=True
        )
    except keys.TooManyLookups as exc:
        raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.") from exc
    except psycopg.Error as exc:
        logger.warning("key store unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if found is None:
        raise HTTPException(status_code=401, detail="Invalid or missing team key")
    if not allow(clients["valkey"], f"team:{found}", TEAM_READS_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")
    return found


TeamKeyDep = Annotated[int, Depends(require_team_key)]

REVIEWER_LOOKUP = "SELECT 1 FROM team_keys WHERE id = %s AND reviews_photos AND revoked_at IS NULL"


def may_review_photos(ai_settings: AiSettings, team_key_id: int) -> bool:
    with catalog_connection(ai_settings) as connection:
        return connection.execute(REVIEWER_LOOKUP, (team_key_id,)).fetchone() is not None


def require_photo_reviewer(team_key: TeamKeyDep, clients: ClientsDep) -> int:
    """A team key marked as the photo reviewer's (#494). Asked every time, so a revoked key stops at once."""
    try:
        allowed = may_review_photos(clients["ai"], team_key)
    except psycopg.Error as exc:
        logger.warning("key store unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if not allowed:
        raise HTTPException(status_code=403, detail="This team key can't review photos")
    return team_key


ReviewerDep = Annotated[int, Depends(require_photo_reviewer)]


def catalog_connection(ai_settings: AiSettings):
    """Open a catalog connection as the read-only role."""
    from artlens_ai.db import connect

    return connect(ai_settings, user=ai_settings.api_postgres_user, password=ai_settings.api_postgres_password)


@contextmanager
def decode_slot(slots: threading.BoundedSemaphore | None = None, wait: float | None = None) -> Iterator[None]:
    """Hold one slot for heavy image work (the scans' slots by default), or answer 503."""
    slots = slots or _decode_slots
    wait = DECODE_WAIT_SECONDS if wait is None else wait
    if not slots.acquire(timeout=wait):
        raise HTTPException(
            status_code=503,
            detail="Server busy, try again shortly",
            headers={"Retry-After": str(math.ceil(wait))},
        )
    try:
        yield
    finally:
        slots.release()


def read_image(upload: UploadFile) -> bytes:
    """Return the upload's bytes once they are proven to be a sane JPEG or PNG."""
    data = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image is larger than 8 MB")
    if not data.startswith(IMAGE_MAGIC):
        raise HTTPException(status_code=415, detail="Image must be a JPEG or PNG")
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
            width, height = image.size
            if min(width, height) < MIN_SIDE_PX or max(width, height) > MAX_SIDE_PX:
                raise HTTPException(
                    status_code=422,
                    detail=f"Image sides must be between {MIN_SIDE_PX} and {MAX_SIDE_PX} pixels",
                )
            if width * height > MAX_PIXELS:
                raise HTTPException(status_code=422, detail="Image has too many pixels")
            # Decoding every byte catches truncated files. For a JPEG this runs at 1/8 scale, which
            # still reads the whole file but holds 1/64 of the pixels; the matcher or clean_jpeg
            # does the one real decode afterwards.
            image.draft(image.mode, (max(1, width // 8), max(1, height // 8)))
            image.load()
    except HTTPException:
        raise
    except Exception as exc:  # decoders raise many types on hostile input; all mean "not an image"
        logger.info("rejected undecodable image: %s", type(exc).__name__)
        raise HTTPException(status_code=422, detail="Image could not be decoded") from exc
    return data


class ScanResponse(BaseModel):
    status: Literal["match", "candidates", "no_match"] = Field(
        description="match: one sure artwork. candidates: a few likely ones. no_match: nothing sure enough."
    )
    confidence: float = Field(
        description="How often answers like this one were right in our tests on computer-generated photos, from 0 to "
        "1: 0.99 or 0.95 for a match, 0.9 for the first candidate, 0 for no match. Real photos may do worse. "
        "Use status, not this number, to tell a match from candidates."
    )
    artwork: dict | None = Field(default=None, description="The matched artwork. Only with match.")
    artist: dict | None = Field(default=None, description="The matched artwork's artist, if known. Only with match.")
    match_region: list[list[float]] | None = Field(
        default=None, description="Four corners in the matcher's own pixels. Use match_area to draw on the image."
    )
    match_area: list[list[float]] | None = Field(
        default=None,
        description="The part of the artwork the photo showed: four corners, as fractions of its width and height.",
    )
    candidates: list[dict] = Field(
        default=[], description="Likely artworks, each with its artist. Only with candidates."
    )
    about: str | None = Field(default=None, description="The museum's own text about the artwork, if it has one.")
    duplicates: list[dict] = Field(
        default=[],
        description="Other records of the same artwork: a duplicate scan, another museum's impression, "
        "the whole work this is a part of, or its parts.",
    )
    nearest: dict | None = Field(
        default=None, description="The closest artwork found, which may be a different work. Only with no_match."
    )


def build_response(result: search.Result, records: dict[str, dict], related: list[dict] | None = None) -> ScanResponse:
    """Turn a search result plus catalog rows into the app's response."""
    if result.status == "match":
        row = records.get(result.artwork_id)
        if row is None:
            # Indexed but no longer in the catalog: answering would be a lie.
            logger.warning("matched %s but it is not in the catalog", result.artwork_id)
            return ScanResponse(status="no_match", confidence=0.0)
        return ScanResponse(
            status="match",
            confidence=result.confidence,
            artwork=catalog.artwork_payload(row),
            artist=catalog.artist_payload(row),
            match_region=result.region,
            match_area=result.area,
            about=catalog.about(row),
            duplicates=[catalog.artwork_payload(other) for other in related or []],
        )
    candidates, seen_groups = [], set()
    for candidate in result.candidates:
        row = records.get(candidate.artwork_id)
        if row is None:
            continue
        # Two records of the same artwork are one choice, not two.
        group = row.get("duplicate_group")
        if group is not None:
            if group in seen_groups:
                continue
            seen_groups.add(group)
        candidates.append(catalog.artwork_payload(row) | {"artist": catalog.artist_payload(row)})
    if candidates:
        return ScanResponse(status="candidates", confidence=result.confidence, candidates=candidates)
    return ScanResponse(status="no_match", confidence=0.0, nearest=_nearest(result, records))


def _nearest(result: search.Result, records: dict[str, dict]) -> dict | None:
    """The closest artwork for a no-match, with its score; None when there is none in the catalog."""
    if result.status != "no_match" or result.nearest is None:
        return None
    row = records.get(result.nearest.artwork_id)
    if row is None:
        return None
    return catalog.artwork_payload(row) | {"artist": catalog.artist_payload(row), "inliers": result.nearest.inliers}


def is_local(request: Request) -> bool:
    """True for a loopback caller, including ::ffff:127.0.0.1 when uvicorn listens dual-stack."""
    if request.client is None:
        return False
    try:
        address = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


def _service_states(settings: Settings) -> dict[str, str]:
    services = {}
    for name, check in CHECKS.items():
        try:
            check(settings)
            services[name] = "up"
        except CHECK_ERRORS as exc:
            # Only the error type is logged: driver messages can carry connection details.
            logger.warning("health check failed for %s: %s", name, type(exc).__name__)
            services[name] = "down"
    return services


def _artlens_status(clients: dict) -> dict:
    """Whether ArtLens-1 is loaded and how many indexed artworks have its vector (#255)."""
    try:
        model = embedding.available(clients["ai"])
    except Exception as exc:  # noqa: BLE001 - an unreadable model file is "missing", not a 500
        logger.warning("ArtLens-1 model check failed: %s", type(exc).__name__)
        model = False
    qdrant = clients["qdrant"]
    try:
        stored = (
            qdrant.count(index.EMBEDDINGS_COLLECTION, exact=True).count
            if qdrant.collection_exists(index.EMBEDDINGS_COLLECTION)
            else 0
        )
        total = qdrant.count(index.COLLECTION, exact=True).count
    except Exception as exc:  # noqa: BLE001 - a status page must answer even when Qdrant cannot
        logger.warning("ArtLens-1 status check failed: %s", type(exc).__name__)
        return {"model": "loaded" if model else "missing", "vectors": None, "artworks": None, "in_use": False}
    in_use = model and total > 0 and stored >= total * search.EMBEDDINGS_READY_SHARE
    return {"model": "loaded" if model else "missing", "vectors": stored, "artworks": total, "in_use": in_use}


# Headers a reverse proxy adds. Without HEALTH_TOKEN, /health refuses any request carrying one, so
# a proxy that connects from loopback still can't expose it if the token was forgotten (#263).
FORWARDING_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")


def has_health_token(request: Request, settings: Settings) -> bool:
    """With a token configured: the request carries it (constant-time compare).

    Without one: only a direct call, with no proxy headers, gets through (fail closed).
    """
    if settings.health_token is None:
        return not any(name in request.headers for name in FORWARDING_HEADERS)
    given = request.headers.get("x-health-token", "")
    return hmac.compare_digest(given.encode(), settings.health_token.get_secret_value().encode())


@app.get(
    "/health",
    tags=["Service"],
    summary="Check each service",
    responses=documented(
        {404: "The caller is not the server itself.", 503: "At least one service is down."},
        {
            "status": "ok",
            "services": {"postgres": "up", "qdrant": "up", "valkey": "up"},
            "artlens": {"model": "loaded", "vectors": 1000, "artworks": 1000, "in_use": True},
        },
    ),
)
def health(request: Request, settings: SettingsDep, clients: ClientsDep, response: Response) -> dict:
    """The state of each service behind the API.

    It answers only on the server itself; everyone else gets 404. Use `/status` instead."""
    # Every refusal is the same 404, so a caller can't tell a wrong token from a hidden endpoint.
    if not (is_local(request) and has_health_token(request, settings)):
        raise HTTPException(status_code=404, detail="Not Found")
    services = _service_states(settings)
    healthy = all(state == "up" for state in services.values())
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "degraded", "services": services, "artlens": _artlens_status(clients)}


# /status is public, for uptime monitors (and to keep a sleeping free host awake, #255). It says
# only ok or degraded, never which service is down, and runs the checks at most once per
# STATUS_CACHE_SECONDS in each API worker process, so a flood of requests never multiplies them.
STATUS_CACHE_SECONDS = 30
_now = time.monotonic  # its own name, so tests can move this clock without freezing everyone's
_status_lock = threading.Lock()
_status = {"checked_at": -math.inf, "healthy": False, "copy_missing": False}


@app.get(
    "/status",
    tags=["Service"],
    summary="Check that the API is up",
    responses=documented({503: 'The API is degraded. The body is `{"status": "degraded"}`.'}, {"status": "ok"}),
)
def status(settings: SettingsDep, clients: ClientsDep, response: Response) -> dict:
    """Whether the API works right now. Needs no key.

    Made for uptime monitors. The answer is refreshed at most every 30 seconds."""
    # One request refreshes; any other arriving meanwhile gets the last answer at once instead
    # of holding a worker thread while the checks wait on a hung service (up to ~6 s).
    if _status_lock.acquire(blocking=False):
        try:
            now = _now()
            if now - _status["checked_at"] >= STATUS_CACHE_SECONDS:
                # Marked checked and unhealthy first: if a check fails or crashes, the answer is
                # "degraded" (fail closed) and the next run still waits for the cache to expire.
                _status.update(checked_at=now, healthy=False, copy_missing=False)
                try:
                    services_up = all(state == "up" for state in _service_states(settings).values())
                    copy_usable = not settings.standby or standby.copy_is_usable(
                        clients["ai"].data_dir, settings.standby_max_age_hours
                    )
                    _status.update(healthy=services_up and copy_usable, copy_missing=services_up and not copy_usable)
                except Exception as exc:  # noqa: BLE001 - a crashing check means degraded, not a 500
                    logger.error("status check crashed: %s", type(exc).__name__)
        finally:
            _status_lock.release()
    healthy, copy_missing = _status["healthy"], _status.get("copy_missing", False)
    response.headers["Cache-Control"] = "no-store"
    if not healthy:
        response.status_code = 503
    if copy_missing:
        # A standby that works but has nothing to answer from. deploy.sh must be able to tell: an update
        # may be what the next copy waits for.
        return {"status": "degraded", "copy": "missing or too old"}
    return {"status": "ok" if healthy else "degraded"}


# /status/scans is for a second uptime monitor (#374): are recent scans matched, and fast enough? It is
# separate from /status, which also decides whether a deploy or container is healthy: poor photos must
# never fail those. Yes or no only; /live already shows today's match rate and times to anyone.
_scans_lock = threading.Lock()
_scans = {"checked_at": -math.inf, "well": True}


@app.get(
    "/status/scans",
    tags=["Service"],
    summary="Check that scans go well",
    responses=documented({503: 'Scans are not going well. The body is `{"status": "degraded"}`.'}, {"status": "ok"}),
)
def scans_status(settings: SettingsDep, clients: ClientsDep, response: Response) -> dict:
    """Whether recent scans find their artwork and are fast enough. Needs no key.

    Made for uptime monitors. It is `ok` too when there are too few recent scans to judge. The answer is
    refreshed at most every 30 seconds."""
    if _scans_lock.acquire(blocking=False):
        try:
            now = _now()
            if now - _scans["checked_at"] >= STATUS_CACHE_SECONDS:
                _scans["checked_at"] = now  # "well" stays as it was: others get the last answer meanwhile
                try:
                    _scans["well"] = live.scans_go_well(clients["ai"].data_dir, datetime.now(), settings)
                except Exception as exc:  # noqa: BLE001 - never a 500: that would send an email
                    # Fails open, unlike /status: a log that can't be read says nothing about the scans.
                    _scans["well"] = True
                    logger.error("scan status failed: %s", type(exc).__name__)
        finally:
            _scans_lock.release()
    well = _scans["well"]
    response.headers["Cache-Control"] = "no-store"
    if not well:
        response.status_code = 503
    return {"status": "ok" if well else "degraded"}


# /live is public too (#430): today's totals for the website's dashboard. Outside /v1, so the
# dashboards that keep asking neither fill the activity log nor use up the scans' request ceiling.
# Like /status, it is worked out at most once per LIVE_CACHE_SECONDS, whoever asks.
LIVE_CACHE_SECONDS = 30
LIVE_FIRST_WAIT_SECONDS = 2
_live_lock = threading.Lock()
_live: dict = {"checked_at": -math.inf, "body": None}


def _model_in_use(clients: dict) -> dict | None:
    """The model that shortlists artworks now, or None when scans run without it."""
    if not _artlens_status(clients)["in_use"]:
        return None
    return {"name": "ArtLens-1", "version": embedding.MODEL_SHA256[:12]}


@app.get(
    "/live",
    tags=["Service"],
    summary="Get today's totals",
    responses=documented(
        {503: "The totals are not available. Try again shortly."},
        {
            "since": "2026-12-26T00:00:00+00:00",
            "updated_at": "2026-12-26T18:21:53+00:00",
            "scans": 48,
            "errors": 1,
            "match_rate": 0.917,
            "p50_ms": 420,
            "p95_ms": 980,
            "min_scans": 20,
            "model": {"name": "ArtLens-1", "version": "0155c624dec8"},
        },
    ),
)
def live_totals(clients: ClientsDep, response: Response) -> dict:
    """Today's scans, match rate, scan times and errors, and the model in use. Needs no key.

    Totals only: nothing about a single scan, phone or person. With fewer than `min_scans` scans, the
    match rate and times are `null`. The answer is refreshed at most every 30 seconds."""
    response.headers["Cache-Control"] = "no-store"
    # One request refreshes; the others get the last answer at once, or wait for the very first one.
    if _live_lock.acquire(timeout=LIVE_FIRST_WAIT_SECONDS if _live["body"] is None else 0):
        try:
            now = _now()
            if now - _live["checked_at"] >= LIVE_CACHE_SECONDS:
                _live["checked_at"] = now
                try:
                    totals = live.today(clients["ai"].data_dir, datetime.now())
                    _live["body"] = totals | {"model": _model_in_use(clients)}
                except Exception as exc:  # noqa: BLE001 - no figures is a 503, retried after the cache expires
                    _live["body"] = None
                    logger.error("live totals failed: %s", type(exc).__name__)
        finally:
            _live_lock.release()
    body = _live["body"]
    if body is None:
        raise HTTPException(status_code=503, detail="Live numbers are not available. Try again shortly.")
    return body


# ---------- what is new on the dashboard before a merge (#434) ----------

# Results sent per results key an hour: a test run takes minutes, so this is plenty.
RESULTS_PER_HOUR = 30
RESULTS_WINDOW_SECONDS = 3600
RESULTS_LOOKUP = "SELECT id FROM result_keys WHERE key_hash = %s AND revoked_at IS NULL"
TEST_RESULT_EXAMPLE = {
    "kind": "test",
    "source": "eval",
    "at": "2026-12-31T05:49:36Z",
    "scans": 1600,
    "p50_ms": 98.7,
    "p95_ms": 1309.3,
    "recall": 0.937,
    "wrong": 0,
    "artworks": 10046,
}


def find_results_key(ai_settings: AiSettings, digest: str) -> int | None:
    with catalog_connection(ai_settings) as connection:
        row = connection.execute(RESULTS_LOOKUP, (digest,)).fetchone()
    return row[0] if row else None


def require_results_key(
    request: Request, clients: ClientsDep, x_results_key: Annotated[str | None, Depends(ResultsKeyHeader)] = None
) -> int:
    """The request's X-Results-Key must be an active results key. With none made, nobody gets in. Results
    are rare, so the key is looked up every time and a revoked one stops at once."""
    if x_results_key and len(x_results_key) <= keys.MAX_KEY_LENGTH:
        if not allow(clients["valkey"], f"key-lookup-ip:{lookup_bucket(request)}", KEY_LOOKUPS_PER_MINUTE):
            raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")
        try:
            found = find_results_key(clients["ai"], hash_key(x_results_key))
        except psycopg.Error as exc:
            # Fail closed, also while the table or the right to read it is missing.
            logger.warning("key store unavailable: %s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
        if found is not None:
            return found
    raise HTTPException(status_code=401, detail="Invalid or missing results key")


@app.get(
    "/updates",
    tags=["Service"],
    summary="Get what is new before a merge",
    responses=documented(
        {},
        {
            "checks": {"state": "passed", "at": "2026-12-31T09:56:39Z"},
            "release": {"tag": "v1.85.0", "date": "2026-12-31"},
            "results": [TEST_RESULT_EXAMPLE],
        },
    ),
)
def updates(settings: SettingsDep, clients: ClientsDep, response: Response) -> dict:
    """The last automated checks on main, the latest release, and test results of the last 30 days. Needs no key.

    `checks` and `release` come from GitHub, at most every 5 minutes, and are `null` until GitHub answered.
    Checks only say `passed` or `failed`. A result may not be merged yet: it is merged once docs/kpi has one
    with the same `at`."""
    response.headers["Cache-Control"] = "no-store"
    try:
        stored = results.shown(clients["ai"].data_dir, datetime.now(UTC))
    except OSError as exc:
        logger.error("test results can't be read: %s", type(exc).__name__)
        stored = []
    return github.latest(settings.api_workers) | {"results": stored}


@app.post(
    RESULTS_PATH,
    status_code=201,
    tags=["Service"],
    summary="Send a test result",
    responses=documented(
        {
            401: "The key is missing, wrong or revoked, or is another kind of key.",
            409: "Not stored: newer results are already shown.",
            413: "The result is larger than 8 kB.",
            422: "The result has a missing, unknown or impossible value.",
            429: "Too many requests. Wait and try again.",
            503: BUSY,
        },
        {"status": "stored"},
        status=201,
    ),
)
def add_result(
    results_key: Annotated[int, Depends(require_results_key)],
    clients: ClientsDep,
    result: Annotated[results.Result, Body(examples=[TEST_RESULT_EXAMPLE])],
) -> dict:
    """Show a finished test on the public dashboard before it is merged. For the ArtLens test scripts.

    Needs a results key. Only numbers, times and known model names are accepted, never free text. Sending
    the same result again replaces it."""
    if not allow(clients["valkey"], f"results:{results_key}", RESULTS_PER_HOUR, window=RESULTS_WINDOW_SECONDS):
        raise HTTPException(status_code=429, detail="Too many results. Try again later.")
    now = datetime.now(UTC)
    if not results.is_recent(result, now):
        raise HTTPException(status_code=422, detail="The time must be within the last 30 days")
    try:
        stored = results.save(clients["ai"].data_dir, result, now)
    except OSError as exc:
        logger.error("a test result could not be stored: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if not stored:
        raise HTTPException(status_code=409, detail="Not stored: newer results are already shown")
    logger.info("test result stored: kind=%s at=%s results_key=%s", result.kind, result.at, results_key)
    return {"status": "stored"}


# ---------- self-registration: a new install gets its own scan key (#272) ----------

# Counted in this order, so a refused caller never uses up the next, wider limit: per network an
# hour (a venue's many visitors share one address), per install an hour, then everyone a minute,
# which caps how fast keys can be made at all, whatever addresses a flood comes from.
REGISTER_WINDOW_SECONDS = 3600
REGISTRATIONS_PER_CLIENT_PER_HOUR = 20
REGISTRATIONS_PER_INSTALL_PER_HOUR = 3
REGISTRATIONS_PER_MINUTE = 30


@app.post(
    "/v1/register",
    status_code=201,
    tags=["Keys"],
    summary="Get a scan key",
    responses=documented(
        {
            403: "This install's key was revoked, so it can't get a new one.",
            404: "Sign-up is switched off on the server.",
            409: "This install already has a key.",
            422: "`X-Install-Id` is missing or is not a UUID.",
            429: "Too many sign-ups. Try again later.",
            503: BUSY,
        },
        {"api_key": "your-new-scan-key"},
        status=201,
    ),
    # The header is optional to the framework (a missing one gets our own 422), so a built sample omits it.
    openapi_extra={
        "x-codeSamples": [
            {
                "lang": "bash",
                "label": "cURL",
                "source": 'curl -X POST "$ARTLENS_API/v1/register" \\\n  -H "X-Install-Id: $(uuidgen)"',
            }
        ]
    },
)
def register(
    request: Request,
    settings: SettingsDep,
    clients: ClientsDep,
    x_install_id: Annotated[
        str | None, Header(max_length=64, description="A random UUID, made once per app install. Required.")
    ] = None,
) -> JSONResponse:
    """Give a new app install its own scan key. Needs no key.

    The key is shown only in this answer, so store it safely at once. It can scan and read, but never
    upload artworks. An install can have one key."""
    # Each key can be revoked on its own (api_keys revoke). Fails closed: with the rate-limit store
    # down, no key is made.
    if not settings.registration_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    install = (x_install_id or "").strip().lower()
    if not keys.INSTALL_ID.fullmatch(install):
        raise HTTPException(status_code=422, detail="This app version can't register. Update the app.")
    client = lookup_bucket(request)
    cache = clients["valkey"]
    try:
        within = allow(
            cache, f"register-ip:{client}", REGISTRATIONS_PER_CLIENT_PER_HOUR, True, REGISTER_WINDOW_SECONDS
        ) and allow(
            cache, f"register-install:{install}", REGISTRATIONS_PER_INSTALL_PER_HOUR, True, REGISTER_WINDOW_SECONDS
        )
        if within and not allow(cache, "register-all", REGISTRATIONS_PER_MINUTE, fail_closed=True):
            # Everyone's limit is full: real first launches are refused too. Worth an alert.
            logger.warning("registration: the overall limit of %d a minute is reached", REGISTRATIONS_PER_MINUTE)
            within = False
    except RateLimitUnavailable as exc:
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if not within:
        raise HTTPException(status_code=429, detail="Too many sign-ups. Try again later.")
    try:
        with catalog_connection(clients["ai"]) as connection:
            # A revoked install stays cut off: signing up again doesn't give it a new key.
            if keys.install_was_revoked(connection, install):
                logger.info("registration refused: install=%s was revoked, from %s", install, client)
                raise HTTPException(status_code=403, detail="This phone can't use ArtLens. Contact the ArtLens team.")
            key_id, key = keys.new_install_key(connection, install)
    except psycopg.errors.UniqueViolation as exc:
        # One live key per install (migration 008): this install already has one.
        logger.info("registration refused: install=%s already has a key, from %s", install, client)
        raise HTTPException(status_code=409, detail="This phone is already set up. Contact the ArtLens team.") from exc
    except psycopg.Error as exc:
        logger.warning("key store unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    # An audit line: the key's id and the install, never the key or its hash.
    logger.info("install registered: id=%s install=%s from %s", key_id, install, client)
    return JSONResponse({"api_key": key}, status_code=201, headers={"Cache-Control": "no-store"})


@app.post(
    "/v1/scan",
    tags=["Scanning"],
    summary="Recognise an artwork",
    responses=documented(
        KEY_REFUSALS
        | {
            413: "The image is larger than 8 MB.",
            415: "The file is not a JPEG or PNG.",
            422: "The image is missing, can't be read, or is too small or too large.",
        },
        {
            "status": "match",
            "confidence": 0.99,
            "artwork": ARTWORK_EXAMPLE,
            "artist": ARTIST_EXAMPLE,
            "match_region": [[12.0, 8.0], [980.0, 10.0], [978.0, 760.0], [14.0, 758.0]],
            "match_area": [[0.012, 0.01], [0.98, 0.013], [0.978, 0.974], [0.014, 0.972]],
            "candidates": [],
            "about": None,
            "duplicates": [],
            "nearest": None,
        },
    ),
)
def scan(
    request: Request,
    api_key: ApiKeyDep,
    clients: ClientsDep,
    image: Annotated[UploadFile, File(description="The photo: a JPEG or PNG of up to 8 MB.")],
    hint: Annotated[
        Literal["full", "partial", "signature", "screen"] | None,
        Form(description="What the photo shows. Optional; it does not change the answer today."),
    ] = None,
) -> ScanResponse:
    """Send one photo and get back the artwork it shows.

    The `status` is `match`, `candidates` or `no_match`. All three answer 200: "not found" is a normal
    answer, not an error. The photo is not stored."""
    # Counted before waiting for a slot: a caller can't flood the slots without being throttled.
    # A scan turned away as busy (503) still counts. The app ignores Retry-After and retries on its
    # own backoff (1.5 s, then 3 s), so a busy spell can cost a caller up to 3 counted scans.
    if not (
        allow(clients["valkey"], api_key)
        and allow(clients["valkey"], f"scan-ip:{lookup_bucket(request)}", SCANS_PER_CLIENT_PER_MINUTE)
    ):
        raise HTTPException(status_code=429, detail="Too many scans. Try again shortly.")
    with decode_slot():
        activity.mark(request, "wait")
        data = read_image(image)
        activity.mark(request, "read")
        try:
            with timing.collect() as stages, photo.collect() as facts:
                result = search.search(data, clients["ai"], clients["qdrant"], clients["valkey"])
            request.state.stages = stages
            request.state.photo = facts
            activity.mark(request, "match")
        except ImageError as exc:
            raise HTTPException(status_code=422, detail="Image could not be processed") from exc
    wanted = [result.artwork_id] if result.artwork_id else [c.artwork_id for c in result.candidates]
    if result.nearest is not None:
        wanted.append(result.nearest.artwork_id)
    records: dict[str, dict] = {}
    related: list[dict] = []
    if wanted:
        with catalog_connection(clients["ai"]) as connection:
            records = catalog.fetch(connection, wanted)
            matched = records.get(result.artwork_id) if result.status == "match" else None
            if matched:
                related = catalog.related(connection, matched)
    response = build_response(result, records, related)
    if response.nearest is not None:
        # How often a nearest artwork is shown, and how weak it is; no image or personal data.
        logger.info("no match; nearest shown with %d inliers", result.nearest.inliers)
    request.state.scan = (response.status, response.artwork["id"] if response.artwork else None, result.route)
    activity.mark(request, "catalog")
    return response


# ---------- photos visitors choose to send after a no-match (#494) ----------

# Counted in this order, so a refused key never uses up its network's limit. A venue's visitors share one address.
CONTRIBUTION_WINDOW_SECONDS = 24 * 3600
CONTRIBUTIONS_PER_KEY_PER_DAY = 10
CONTRIBUTIONS_PER_CLIENT_PER_DAY = 100
CONTRIBUTION_DELETES_PER_MINUTE = 20
TITLE_MAX_CHARS = 200
NOT_TAKING_PHOTOS = "ArtLens is not taking photos right now."


@app.get(
    "/v1/contributions",
    tags=["Photos you send"],
    summary="Check if photos are wanted",
    responses=documented(KEY_REFUSALS, {"open": True, "keep_days": contributions.KEEP_DAYS}),
)
def contributions_open(api_key: ReadKeyDep, clients: ClientsDep, settings: SettingsDep) -> dict:
    """Whether visitors can send a photo that found no match, and for how many days one is kept.

    Offer to send a photo only while `open` is true."""
    taking = (
        settings.photo_contributions_enabled
        and not settings.standby
        and not contributions.is_full(clients["ai"].data_dir)
    )
    return {"open": taking, "keep_days": contributions.KEEP_DAYS}


@app.post(
    "/v1/contributions",
    status_code=201,
    tags=["Photos you send"],
    summary="Send a photo that found no match",
    responses=documented(
        KEY_REFUSALS
        | {
            404: "Sending photos is switched off on the server.",
            413: "The image is larger than 8 MB.",
            415: "The file is not a JPEG or PNG.",
            422: "The image is missing or can't be read, the title is too long, or `consent` is not true.",
            429: "Too many photos today. Try again tomorrow.",
        },
        {"code": "ABCD-EFGH-IJKL-MNOP-QRST-UVWX", "delete_on": "2027-03-31"},
        status=201,
    ),
)
def contribute(
    request: Request,
    api_key: ApiKeyDep,
    clients: ClientsDep,
    settings: SettingsDep,
    image: Annotated[UploadFile, File(description="The photo: a JPEG or PNG of up to 8 MB.")],
    consent: Annotated[
        bool, Form(description="Must be true: the visitor agreed to this photo being kept. Ask for every photo.")
    ],
    title: Annotated[
        str | None,
        Form(max_length=TITLE_MAX_CHARS, description="The artwork's name. Leave it out if the visitor doesn't know."),
    ] = None,
) -> dict:
    """Keep one photo, to find out why it was not recognised. Only for a photo its sender agreed to send.

    The photo is stored without its location and other hidden data, and without anything that says who sent
    it. It is deleted on `delete_on`, or earlier with the `code`. The code is shown only in this answer."""
    if not settings.photo_contributions_enabled:
        raise HTTPException(status_code=404, detail="Not Found")
    if not consent:
        raise HTTPException(status_code=422, detail="Agree before sending the photo")
    data_dir = clients["ai"].data_dir
    # Fails closed, like uploads: with the rate limit store down, no photo is kept.
    try:
        within = allow(
            clients["valkey"],
            f"contribute-key:{api_key}",
            CONTRIBUTIONS_PER_KEY_PER_DAY,
            True,
            CONTRIBUTION_WINDOW_SECONDS,
        ) and allow(
            clients["valkey"],
            f"contribute-ip:{lookup_bucket(request)}",
            CONTRIBUTIONS_PER_CLIENT_PER_DAY,
            True,
            CONTRIBUTION_WINDOW_SECONDS,
        )
    except RateLimitUnavailable as exc:
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if not within:
        raise HTTPException(status_code=429, detail="Too many photos today. Try again tomorrow.")
    if contributions.is_full(data_dir):  # before any decoding; save() checks again
        raise HTTPException(status_code=503, detail=NOT_TAKING_PHOTOS)
    # The uploads' slot, so these photos never take the scans' capacity.
    with decode_slot(_upload_slots, UPLOAD_WAIT_SECONDS):
        photo_only = uploads.clean_jpeg(read_image(image))
    try:
        code, delete_on = contributions.save(data_dir, photo_only, (title or "").strip() or None)
    except contributions.Full as exc:
        raise HTTPException(status_code=503, detail=NOT_TAKING_PHOTOS) from exc
    # Never the code or the title.
    logger.info("a contributed photo was stored")
    return {"code": code, "delete_on": delete_on.isoformat()}


@app.post(
    "/v1/contributions/delete",
    tags=["Photos you send"],
    summary="Delete a photo you sent",
    responses=documented(
        KEY_REFUSALS | {404: "No photo has this code, or it is already deleted.", 422: "The code is missing."},
        {"deleted": True},
    ),
)
def delete_contribution(
    api_key: ApiKeyDep,
    clients: ClientsDep,
    code: Annotated[str, Form(min_length=1, max_length=64, description="The code from sending the photo.")],
) -> dict:
    """Delete a sent photo at once, with its code. Any key works, so a new phone can do it too.

    This also works while sending photos is switched off."""
    # The code goes in the body, never in the URL, so it can't end up in a log.
    if not allow(clients["valkey"], f"contribute-delete:{api_key}", CONTRIBUTION_DELETES_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many requests. Try again shortly.")
    if not contributions.delete(clients["ai"].data_dir, code):
        raise HTTPException(status_code=404, detail="No photo has this code. It may already be deleted.")
    logger.info("a contributed photo was deleted by its code")
    return {"deleted": True}


STORED_FILE_QUERIES = {
    "image_path": "SELECT image_path FROM artworks WHERE id = %s AND image_path IS NOT NULL",
    "skeleton_path": "SELECT skeleton_path FROM artworks WHERE id = %s AND skeleton_path IS NOT NULL",
}


def stored_file(ai_settings: AiSettings, artwork_id: str, column: Literal["image_path", "skeleton_path"]):
    """The file an artwork row points to, only if it is inside the image folder."""
    with catalog_connection(ai_settings) as connection:
        row = connection.execute(STORED_FILE_QUERIES[column], (artwork_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Artwork not found")
    path = (ai_settings.data_dir / row[0]).resolve()
    images_root = (ai_settings.data_dir / "images").resolve()
    if not path.is_relative_to(images_root) or not path.is_file():
        logger.warning("%s for %s is missing or outside the image folder", column, artwork_id)
        raise HTTPException(status_code=404, detail="Artwork not found")
    return path


@app.get(
    "/v1/artworks/{artwork_id}/skeleton",
    tags=["Scanning"],
    summary="Get an artwork's line drawing",
    response_class=Response,
    responses=documented(KEY_REFUSALS | {404: "There is no such artwork, or it has no drawing."}, image="image/png"),
)
def artwork_skeleton(
    artwork_id: Annotated[str, Path(description="The artwork's `id` from a scan.")],
    api_key: ReadKeyDep,
    clients: ClientsDep,
) -> Response:
    """The line drawing of an artwork that a gallery uploaded, as a PNG. Museum artworks have none."""
    # As with images, the path comes from the database.
    return FileResponse(stored_file(clients["ai"], artwork_id, "skeleton_path"), media_type="image/png")


@app.get(
    "/v1/artworks/{artwork_id}/image",
    tags=["Scanning"],
    summary="Get an artwork's image",
    response_class=Response,
    responses=documented(
        KEY_REFUSALS | {404: "There is no such artwork, or it has no image.", 422: "`w` is not 300, 600 or 1200."},
        image="image/jpeg",
    ),
)
def artwork_image(
    artwork_id: Annotated[str, Path(description="The artwork's `id` from a scan.")],
    api_key: ReadKeyDep,
    clients: ClientsDep,
    settings: SettingsDep,
    w: Annotated[int | None, Query(description="A smaller width in pixels: 300, 600 or 1200. Never enlarged.")] = None,
) -> Response:
    """The artwork's image as a JPEG, at its stored size or at the width in `w`."""
    # The path comes from the database, never from the request, so a crafted id cannot reach a file
    # outside the image folder.
    path = stored_file(clients["ai"], artwork_id, "image_path")
    if w is not None and settings.small_images_enabled:
        if w not in thumbnails.ALLOWED_WIDTHS:
            raise HTTPException(status_code=422, detail=f"w must be one of {list(thumbnails.ALLOWED_WIDTHS)}")
        return Response(thumbnails.resized_jpeg(path, w), media_type="image/jpeg")
    return FileResponse(path, media_type="image/jpeg")


MAX_ID = 2**63 - 1


@app.get(
    "/v1/team/scans",
    tags=["Team"],
    summary="List recent scans",
    responses=documented(
        KEY_REFUSALS,
        {
            "scans": [
                {
                    "at": "2026-12-26T16:40:03",
                    "result": "match",
                    "artwork": "met:436535",
                    "reason": None,
                    "status": 200,
                    "ms": 342,
                    "stages": "decode:9,words:95",
                    "route": "vector",
                    "app": "1.61.0",
                    "install": "3f2a9c1e",
                }
            ]
        },
    ),
)
def team_scans(
    _: TeamKeyDep,
    clients: ClientsDep,
    since: Annotated[date | None, Query(description="First day to include, as YYYY-MM-DD.")] = None,
    until: Annotated[date | None, Query(description="Last day to include, as YYYY-MM-DD.")] = None,
    result: Annotated[
        Literal["match", "candidates", "no_match", "error"] | None, Query(description="Only scans with this result.")
    ] = None,
    app_version: Annotated[
        str | None,
        Query(alias="app", pattern=r"^[0-9A-Za-z.+-]{1,20}$", description="Only scans from this app version."),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=team.MAX_ROWS, description="How many scans to return.")] = 100,
) -> dict:
    """Recent scans, newest first. Needs a team key.

    It never shows an IP address or a phone model, and only the first 8 characters of an install id."""
    log = team.entries(clients["ai"].data_dir)
    return {"scans": team.scans(log, since, until, result, app_version, limit)}


@app.get(
    "/v1/team/calls",
    tags=["Team"],
    summary="Get call and error counts",
    responses=documented(
        KEY_REFUSALS,
        {
            "window": "24h",
            "calls": [
                {
                    "endpoint": "scan",
                    "calls": 48,
                    "errors": 1,
                    "errors_by_reason": {"photo unreadable": 1},
                    "p50_ms": 420,
                    "p95_ms": 980,
                    "routes": {"vector": 47},
                }
            ],
        },
    ),
)
def team_calls(
    _: TeamKeyDep,
    clients: ClientsDep,
    window: Annotated[Literal["24h", "7d"], Query(description="How far back to count.")] = "24h",
) -> dict:
    """Calls, errors by reason, and the middle (p50) and slow (p95) times per kind of request. Needs a team key."""
    return {"window": window, "calls": team.calls(team.entries(clients["ai"].data_dir), window, datetime.now())}


@app.get(
    "/v1/team/slowest",
    tags=["Team"],
    summary="List the slowest scans",
    responses=documented(
        KEY_REFUSALS,
        {
            "window": "7d",
            "scans": [
                {
                    "at": "2026-12-26T16:40:03",
                    "ms": 1620,
                    "part": "body",
                    "part_ms": 910,
                    "stage": "verify",
                    "stage_ms": 240,
                    "result": "match",
                    "artwork": "met:436535",
                    "app": "1.61.0",
                    "install": "3f2a9c1e",
                }
            ],
        },
    ),
)
def team_slowest(
    _: TeamKeyDep,
    clients: ClientsDep,
    window: Annotated[Literal["24h", "7d"], Query(description="How far back to look.")] = "7d",
    limit: Annotated[int, Query(ge=1, le=50, description="How many scans to return.")] = 10,
) -> dict:
    """The scans that took longest, slowest first, and where most of the time went. Needs a team key.

    `part` is the longest part of the whole request, such as `body` for the photo's upload, and `stage`
    the longest step of the matching. Each is empty for scans logged before it was recorded."""
    log = team.entries(clients["ai"].data_dir)
    return {"window": window, "scans": team.slowest(log, window, datetime.now(), limit)}


@app.get(
    "/v1/team/devices",
    tags=["Team"],
    summary="Get install counts",
    responses=documented(
        KEY_REFUSALS,
        {"new_installs": [{"date": "2026-12-26", "count": 3}], "active_24h": 12, "active_7d": 31},
    ),
)
def team_devices(_: TeamKeyDep, clients: ClientsDep) -> dict:
    """New installs per day for 30 days, and installs active in the last 24 hours and 7 days. Needs a team key."""
    return team.devices(team.entries(clients["ai"].data_dir), datetime.now())


# ---------- the owner's review of photos visitors sent (#494) ----------

REVIEW_REFUSALS = KEY_REFUSALS | {403: "This team key can't review photos."}
NO_SUCH_PHOTO = "This photo is already deleted."
PhotoId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$", description="The photo's `id` from the list.")]


@app.get(
    "/v1/team/photos",
    tags=["Team"],
    summary="List visitors' photos",
    responses=documented(
        REVIEW_REFUSALS,
        {
            "total": 1,
            "to_sort": 1,
            "matching": 1,
            "reasons": dict.fromkeys(contributions.REASONS, 0),
            "photos": [
                {
                    "id": "3f2a9c1e3f2a9c1e3f2a9c1e3f2a9c1e",
                    "received": "2026-12-31",
                    "delete_on": "2027-03-31",
                    "title": "Sunflowers",
                    "reason": None,
                }
            ],
        },
    ),
)
def team_photos(
    _: ReviewerDep,
    clients: ClientsDep,
    show: Annotated[
        Literal["to_sort", "all"] | Literal[contributions.REASONS],
        Query(description="Photos without a reason yet, all of them, or those with one reason."),
    ] = "to_sort",
    skip: Annotated[int, Query(ge=0, le=contributions.MAX_STORED, description="How many to leave out first.")] = 0,
    limit: Annotated[int, Query(ge=1, le=50, description="The most photos to answer with.")] = 12,
) -> dict:
    """The photos visitors chose to send after no match, oldest first. Needs a team key that may review photos.

    `total`, `to_sort` and `reasons` count every stored photo; `matching` counts those that `show` asks for."""
    photos = contributions.listing(clients["ai"].data_dir)
    counts = Counter(photo["reason"] for photo in photos)
    wanted = None if show == "to_sort" else show
    shown = photos if show == "all" else [photo for photo in photos if photo["reason"] == wanted]
    return {
        "total": len(photos),
        "to_sort": counts[None],
        "reasons": {reason: counts[reason] for reason in contributions.REASONS},
        "matching": len(shown),
        "photos": shown[skip : skip + limit],
    }


@app.get(
    "/v1/team/photos/{photo_id}/image",
    tags=["Team"],
    summary="Get a visitor's photo",
    response_class=Response,
    responses=documented(REVIEW_REFUSALS | {404: NO_SUCH_PHOTO}, image="image/jpeg"),
)
def team_photo(_: ReviewerDep, clients: ClientsDep, photo_id: PhotoId) -> Response:
    """One photo, as a JPEG. Never keep a copy: it must be gone when the visitor or the 90 days say so."""
    photo = contributions.photo_bytes(clients["ai"].data_dir, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail=NO_SUCH_PHOTO)
    return Response(photo, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post(
    "/v1/team/photos/{photo_id}/reason",
    tags=["Team"],
    summary="Say why a photo failed",
    responses=documented(REVIEW_REFUSALS | {404: NO_SUCH_PHOTO}, {"reason": "blurry"}),
)
def sort_team_photo(
    _: ReviewerDep,
    clients: ClientsDep,
    photo_id: PhotoId,
    reason: Annotated[Literal[contributions.REASONS], Form(description="Why the photo was not recognised.")],
) -> dict:
    """Keep why this photo was not recognised. A second reason replaces the first."""
    if not contributions.set_reason(clients["ai"].data_dir, photo_id, reason):
        raise HTTPException(status_code=404, detail=NO_SUCH_PHOTO)
    return {"reason": reason}


@app.post(
    "/v1/team/photos/{photo_id}/delete",
    tags=["Team"],
    summary="Delete a visitor's photo",
    responses=documented(REVIEW_REFUSALS | {404: NO_SUCH_PHOTO}, {"deleted": True}),
)
def delete_team_photo(_: ReviewerDep, clients: ClientsDep, photo_id: PhotoId) -> dict:
    """Delete a photo for good. Always do this when it shows someone's face."""
    if not contributions.delete_by_id(clients["ai"].data_dir, photo_id):
        raise HTTPException(status_code=404, detail=NO_SUCH_PHOTO)
    logger.info("a contributed photo was deleted by its reviewer")
    return {"deleted": True}


@app.get("/v1/team/openapi.json", include_in_schema=False)
def team_openapi(_: TeamKeyDep) -> JSONResponse:
    """The API's OpenAPI document, for team members only (the public /openapi.json stays off)."""
    return JSONResponse(app.openapi())


@app.get(
    "/v1/galleries",
    tags=["Galleries"],
    summary="List galleries",
    responses=documented(KEY_REFUSALS, {"galleries": [GALLERY_EXAMPLE | {"has_events": True}]}),
)
def list_galleries(api_key: ReadKeyDep, clients: ClientsDep) -> dict:
    """Every gallery with its place on the map. `has_events` is true when an event is on now or coming up."""
    with catalog_connection(clients["ai"]) as connection:
        return {"galleries": galleries.list_galleries(connection)}


@app.get(
    "/v1/galleries/{gallery_id}/events",
    tags=["Galleries"],
    summary="List a gallery's events",
    responses=documented(
        KEY_REFUSALS | {404: "There is no such gallery."},
        {
            "gallery": GALLERY_EXAMPLE,
            "events": [
                {
                    "id": 7,
                    "name": "Winter Show",
                    "description": "New work by local artists.",
                    "starts_on": "2026-12-20",
                    "ends_on": "2027-01-15",
                    "artwork_count": 24,
                }
            ],
        },
    ),
)
def gallery_events(
    gallery_id: Annotated[int, Path(ge=1, le=MAX_ID, description="The gallery's `id`.")],
    api_key: ReadKeyDep,
    clients: ClientsDep,
) -> dict:
    """The gallery and all its events, oldest first, past events included."""
    with catalog_connection(clients["ai"]) as connection:
        found = galleries.gallery_events(connection, gallery_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Gallery not found")
    return found


# ---------- artwork uploads to gallery events ----------

# Only a gallery's own key can upload, and only to that gallery's events (#160): every other
# install's key can scan but never add artworks. Batches are also rate limited per address and
# per key, and uploads can be switched off on the server.
UPLOADS_PER_MINUTE = 5
DETAILS_MAX_CHARS = 40_000
ArtworkList = TypeAdapter(list[uploads.ArtworkIn])


def gallery_connection(ai_settings: AiSettings):
    """Open a connection as the gallery role, which can only add artists and artworks."""
    from artlens_ai.db import connect

    if ai_settings.gallery_postgres_password is None:
        raise HTTPException(status_code=503, detail="Gallery uploads are switched off")
    return connect(ai_settings, user=ai_settings.gallery_postgres_user, password=ai_settings.gallery_postgres_password)


@app.post(
    "/v1/events/{event_id}/artworks",
    status_code=201,
    tags=["Galleries"],
    summary="Add artworks to an event",
    responses=documented(
        KEY_REFUSALS
        | {
            403: "The key is not an upload key, or belongs to another gallery.",
            404: "There is no such event.",
            413: "The photos are larger than 80 MB together, or one is larger than 8 MB.",
            415: "A file is not a JPEG or PNG.",
            422: "A photo or its details are missing or not valid, or the rights are not confirmed.",
        },
        {
            "artworks": [
                {"id": "gallery:0a1b2c3d4e5f60718293a4b5c6d7e8f9", "title": "Harbour at Dawn", "scannable": True}
            ]
        },
        status=201,
    ),
)
def upload_artworks(
    request: Request,
    event_id: Annotated[int, Path(ge=1, le=MAX_ID, description="The event's `id`.")],
    api_key: ApiKeyDep,
    clients: ClientsDep,
    images: Annotated[list[UploadFile], File(description="1 to 10 photos, each a JPEG or PNG of up to 8 MB.")],
    details: Annotated[
        str,
        Form(
            max_length=DETAILS_MAX_CHARS,
            description="A JSON list with one object per photo, in the same order. "
            "`title`, `artist` and `medium` are required; `year`, `size`, `price` and `description` are optional.",
        ),
    ],
    rights_confirmed: Annotated[
        bool, Form(description="Must be true: you confirm that you own the rights to these images.")
    ],
) -> dict:
    """Add 1 to 10 artworks to one of your gallery's events. Needs that gallery's upload key.

    All photos are saved, or none. `scannable` is true when an artwork can be scanned straight away; when it is
    false, the artwork is saved and becomes scannable later."""
    client = lookup_bucket(request)
    # Uploads fail closed: with the rate limit store down, no upload goes through unlimited.
    try:
        within = allow(clients["valkey"], f"upload-ip:{client}", UPLOADS_PER_MINUTE, fail_closed=True) and allow(
            clients["valkey"], f"upload-key:{api_key}", UPLOADS_PER_MINUTE * 4, fail_closed=True
        )
    except RateLimitUnavailable as exc:
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if not within:
        raise HTTPException(status_code=429, detail="Too many uploads. Wait a minute and try again.")
    # Deny by default, before any details are checked or photos decoded.
    try:
        key_gallery = find_key_gallery(clients["ai"], request.state.api_key_id)
    except psycopg.Error as exc:
        # Fail closed, as the key check does: no upload without knowing the key's gallery.
        logger.warning("key store unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service unavailable. Try again shortly.") from exc
    if key_gallery is None:
        raise HTTPException(status_code=403, detail="This key can't add artworks. Ask the gallery for an upload key.")
    if not 1 <= len(images) <= uploads.MAX_PHOTOS:
        raise HTTPException(status_code=422, detail=f"Send between 1 and {uploads.MAX_PHOTOS} photos")
    if not rights_confirmed:
        raise HTTPException(status_code=422, detail="Confirm that you own the rights to these images")
    try:
        items = ArtworkList.validate_json(details)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Every photo needs a title, an artist and a medium") from exc
    if len(items) != len(images):
        raise HTTPException(status_code=422, detail="Each photo needs its own details")
    # A cheap event check first, on a short connection: an unknown event costs no decoding.
    with gallery_connection(clients["ai"]) as connection:
        found = uploads.event_gallery(connection, event_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Event not found")
    event_gallery, gallery_name = found
    if event_gallery != key_gallery:
        raise HTTPException(status_code=403, detail="This key can't add artworks to this event.")
    # Only the memory-heavy part holds the slot: checking and shrinking the photos. No database
    # connection is open while waiting for it, and the disk and database work runs after it.
    with decode_slot(_upload_slots, UPLOAD_WAIT_SECONDS):
        photos = [uploads.clean_jpeg(read_image(image)) for image in images]
    with gallery_connection(clients["ai"]) as connection:
        try:
            saved = uploads.store_artworks(
                connection,
                clients["ai"].data_dir,
                event_id,
                gallery_name,
                list(zip(items, photos, strict=True)),
                cleaned=True,
            )
        except psycopg.errors.ForeignKeyViolation as exc:
            # Only the event's own key means "the event was removed between the check and the
            # save" (nothing was stored); any other broken reference is a real error.
            if exc.diag.constraint_name != EVENT_FOREIGN_KEY:
                raise
            raise HTTPException(status_code=404, detail="Event not found") from exc
    logger.info("%d artworks added to event %s from %s", len(saved), event_id, client)
    return {"artworks": [make_scannable(clients, artwork) for artwork in saved]}


def make_scannable(clients: dict, artwork: dict) -> dict:
    """Add a just-saved artwork to the matcher, so it can be scanned straight away.

    The artwork is already saved; if this step fails it stays saved, and the next
    build_index run indexes it.
    """
    ai_settings = clients["ai"]
    try:
        image_path = ai_settings.data_dir / artwork["image_path"]
        build_index.index_one(ai_settings, clients["qdrant"], clients["valkey"], artwork["id"], image_path)
        scannable = True
    except Exception as exc:  # noqa: BLE001 - the upload succeeded; indexing can be redone later
        logger.warning("could not index %s yet: %s", artwork["id"], type(exc).__name__)
        scannable = False
    return {"id": artwork["id"], "title": artwork["title"], "scannable": scannable}
