import hmac
import io
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel

from artlens_api.config import Settings, get_settings
from artlens_api.health import CHECK_ERRORS, CHECKS

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 64 * 1024
MIN_SIDE_PX = 64
MAX_SIDE_PX = 8000
IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")

SettingsDep = Annotated[Settings, Depends(get_settings)]


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings()  # refuse to start with missing or weak configuration
    yield


app = FastAPI(title="ArtLens API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def reject_oversized_body(request: Request, call_next):
    # Runs before the multipart body is parsed, so a declared oversized upload is never read.
    # shortcut: a chunked upload declares no length and is only capped in read_image after
    # it is spooled to disk; set request_body max_size in Caddy when it fronts the API.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES:
        return JSONResponse({"detail": "Image is larger than 8 MB"}, status_code=413)
    return await call_next(request)


def require_api_key(settings: SettingsDep, x_api_key: Annotated[str | None, Header()] = None) -> None:
    expected = settings.api_key.get_secret_value().encode()
    if x_api_key is None or not hmac.compare_digest(x_api_key.encode(), expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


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
            image.load()  # full decode, after the size check, catches truncated files
    except HTTPException:
        raise
    except Exception as exc:  # decoders raise many types on hostile input; all mean "not an image"
        logger.info("rejected undecodable image: %s", type(exc).__name__)
        raise HTTPException(status_code=422, detail="Image could not be decoded") from exc
    return data


class ScanResponse(BaseModel):
    status: Literal["match", "candidates", "no_match"]
    confidence: float
    artwork: dict | None = None
    artist: dict | None = None
    match_region: list[list[float]] | None = None
    candidates: list[dict] = []
    about: str | None = None


@app.get("/health")
def health(settings: SettingsDep, response: Response) -> dict:
    services = {}
    for name, check in CHECKS.items():
        try:
            check(settings)
            services[name] = "up"
        except CHECK_ERRORS as exc:
            # Only the error type is logged: driver messages can carry connection details.
            logger.warning("health check failed for %s: %s", name, type(exc).__name__)
            services[name] = "down"
    healthy = all(state == "up" for state in services.values())
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "degraded", "services": services}


@app.post("/v1/scan", dependencies=[Depends(require_api_key)])
def scan(
    image: Annotated[UploadFile, File()],
    hint: Annotated[Literal["full", "partial", "signature", "screen"] | None, Form()] = None,
) -> ScanResponse:
    read_image(image)
    # Phase 0 stub: the matcher arrives in Phase 2, so nothing can match yet.
    return ScanResponse(status="no_match", confidence=0.0)
