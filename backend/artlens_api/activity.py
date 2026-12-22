"""One log line per API request: which phone, what happened, and why it failed.

    2026-11-12 16:40:02 device=new install=3f2a9c1e model="iPhone 13" app=1.0.0 ip=192.168.68.105
    2026-11-12 16:40:03 event=scan result=match artwork=met:436535 status=200 ms=342 stages=decode:9,... install=...
    2026-11-12 16:40:09 event=error reason="wrong API key" status=401 ms=2 install=3f2a9c1e ...

Never logged: the photo, the API key, or the phone's own name (personal data). Values sent by
the phone are cut to a short allow-listed form, so a header cannot forge or split log lines.
"""

import logging
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from artlens_ai import timing
from fastapi import Request

logger = logging.getLogger("artlens.activity")

LOG_FILE = Path("logs") / "api.log"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3
MAX_VALUE = 48
MAX_DEVICES_REMEMBERED = 10_000
UNSAFE = re.compile(r"[^A-Za-z0-9 ._:()+-]")

REASONS = {
    401: "wrong API key",
    404: "artwork not found",
    413: "photo too large",
    415: "not a JPEG or PNG",
    422: "photo unreadable",
    429: "too many scans",
}

_seen: set[str] = set()


def clean(value: str | None) -> str:
    """A header value made safe for a log line: allow-listed characters, length-capped."""
    if not value:
        return "unknown"
    text = UNSAFE.sub("", value)[:MAX_VALUE].strip()
    return text or "unknown"


def _field(name: str, value: object) -> str:
    text = str(value)
    return f'{name}="{text}"' if " " in text else f"{name}={text}"


def _device(request: Request) -> dict[str, str]:
    return {
        "install": clean(request.headers.get("x-install-id")),
        "model": clean(request.headers.get("x-device-model")),
        "app": clean(request.headers.get("x-app-version")),
        "ip": clean(request.client.host if request.client else None),
    }


def _first_time(device: dict[str, str]) -> bool:
    key = device["install"] if device["install"] != "unknown" else f"{device['ip']}/{device['model']}"
    if key in _seen:
        return False
    if len(_seen) >= MAX_DEVICES_REMEMBERED:
        _seen.clear()  # bounded memory; a device may then be announced again
    _seen.add(key)
    return True


def record(request: Request, status: int, started: float) -> None:
    """Log one finished request under /v1/."""
    device = _device(request)
    tail = " ".join(_field(k, v) for k, v in device.items())
    if _first_time(device):
        logger.info("device=new %s", tail)
    elapsed = round((time.perf_counter() - started) * 1000)
    scan = getattr(request.state, "scan", None)
    if status < 400 and scan:
        result, artwork, route = scan
        stages = timing.as_field(getattr(request.state, "stages", {}) or {}) or "-"
        logger.info(
            "event=scan result=%s artwork=%s status=%s ms=%s stages=%s %s %s",
            result,
            artwork or "-",
            status,
            elapsed,
            stages,
            _field("route", route or "-"),
            tail,
        )
    elif status < 400:
        logger.info("event=%s status=%s ms=%s %s", _event(request), status, elapsed, tail)
    else:
        reason = REASONS.get(status, "server error")
        logger.warning(
            "event=error %s path=%s status=%s ms=%s key=%s %s",
            _field("reason", reason),
            _event(request),
            status,
            elapsed,
            "ok" if getattr(request.state, "api_key_id", None) is not None else "none",
            tail,
        )


def _event(request: Request) -> str:
    path = request.url.path
    if path == "/v1/scan":
        return "scan"
    if path.startswith("/v1/artworks/"):
        return "image"
    if path.startswith("/v1/team/"):
        return "team"  # the team dashboard's own reads, kept out of the app's figures (#304)
    return "other"


def configure(data_dir: Path) -> None:
    """Print activity to the console, and to data/logs/api.log when the data folder exists."""
    if getattr(configure, "done", False):
        return
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    if data_dir.is_dir():
        path = data_dir / LOG_FILE
        path.parent.mkdir(exist_ok=True)
        file_handler = RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    configure.done = True  # type: ignore[attr-defined]
