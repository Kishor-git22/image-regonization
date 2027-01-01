"""One log line per API request: which phone, what happened, and why it failed.

    2026-11-12 16:40:02 device=new install=3f2a9c1e model="iPhone 13" app=1.0.0 ip=192.168.68.105
    2026-11-12 16:40:03 event=scan result=match artwork=met:436535 status=200 ms=342 stages=decode:9,...
        parts=body:120,unpack:3,key:4,wait:1,read:15,match:190,catalog:8,reply:4
        photo=w:1024,h:768,kb:143,sharp:212,light:187,points:812,closest:96 route=... install=...   (one line)
    2026-11-12 16:40:09 event=error reason="wrong API key" status=401 ms=2 install=3f2a9c1e ...

`stages` is where the matching went. `parts` is where the whole request went (#349): each part runs
from the end of the one before, so together they make up `ms`.
    body     the photo arriving over the network, to its last byte
    unpack   unpacking the form it came in, then waiting for a free thread
    key      the API key check
    wait     the scan limits, then waiting for a free slot
    read     reading the photo and proving it is a sane JPEG or PNG
    match    the matching itself
    catalog  the artwork's record from the database, and building the answer
    reply    turning the answer into JSON, up to this line; sending it is not counted

`photo` is what the photo was like, in numbers only (#493): see artlens_ai.photo for each one.

Photos visitors choose to send (#494) are logged without the phone and its address, so their lines
never name who sent a stored photo.

Never logged: the photo itself, the API key, or the phone's own name (personal data). Values sent by
the phone are cut to a short allow-listed form, so a header cannot forge or split log lines.
"""

import fcntl
import logging
import os
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from artlens_ai import photo, timing
from fastapi import Request

from artlens_api import metrics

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

# Requests logged without who made them.
UNNAMED = "/v1/contributions"

_seen: set[str] = set()


class HideUnnamed(logging.Filter):
    """Keeps uvicorn's own access lines, which start with the caller's address, out for UNNAMED paths."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (isinstance(record.args, tuple) and any(str(arg).startswith(UNNAMED) for arg in record.args))


class SharedLogHandler(RotatingFileHandler):
    """Rotates a log that several API processes write, for example the copies in a cluster (#534).

    Each line is written under a lock. Without it, two copies could rotate at once and push out a
    backup, or a copy could go on writing to a file that another had already moved away.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with Path(f"{self.baseFilename}.lock").open("w") as lock:  # closing it unlocks it
                fcntl.flock(lock, fcntl.LOCK_EX)
                self._follow()
                super().emit(record)
        except OSError:
            self.handleError(record)

    def _follow(self) -> None:
        """Open the log again when another process has rotated the one open here."""
        if self.stream is None:
            return
        try:
            same = os.path.samestat(os.fstat(self.stream.fileno()), Path(self.baseFilename).stat())
        except FileNotFoundError:
            same = False
        if not same:
            self.stream.close()
            self.stream = None  # if opening fails now, the next line tries again
            self.stream = self._open()
        self.stream.seek(0, os.SEEK_END)  # the size check counts what the other copies wrote too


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


def start_clock(request: Request, started: float) -> None:
    """Start timing the parts of a request, from `started` (a `perf_counter` value)."""
    request.state.parts = {}
    request.state.marked = started


def mark(request: Request, part: str) -> None:
    """Give the time since the last mark to `part`. Does nothing if the clock was never started."""
    last = getattr(request.state, "marked", None)
    if last is None:
        return
    now = time.perf_counter()
    parts = request.state.parts
    parts[part] = parts.get(part, 0.0) + (now - last) * 1000
    request.state.marked = now


def record(request: Request, status: int, started: float) -> None:
    """Log one finished request under /v1/."""
    mark(request, "reply")
    unnamed = request.url.path.startswith(UNNAMED)
    device = {} if unnamed else _device(request)
    tail = " ".join(_field(k, v) for k, v in device.items())
    if not unnamed and _first_time(device):
        logger.info("device=new %s", tail)
    elapsed = round((time.perf_counter() - started) * 1000)
    scan = getattr(request.state, "scan", None)
    metrics.observe(_event(request), status)
    if status < 400 and scan:
        result, artwork, route = scan
        metrics.observe_scan(
            result, elapsed, getattr(request.state, "parts", {}) or {}, getattr(request.state, "stages", {}) or {}
        )
        stages = timing.as_field(getattr(request.state, "stages", {}) or {}) or "-"
        parts = timing.as_field(getattr(request.state, "parts", {}) or {}) or "-"
        facts = photo.as_field(getattr(request.state, "photo", {}) or {}) or "-"
        logger.info(
            "event=scan result=%s artwork=%s status=%s ms=%s stages=%s parts=%s photo=%s %s %s",
            result,
            artwork or "-",
            status,
            elapsed,
            stages,
            parts,
            facts,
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
    logging.getLogger("uvicorn.access").addFilter(HideUnnamed())
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    if data_dir.is_dir():
        path = data_dir / LOG_FILE
        path.parent.mkdir(exist_ok=True)
        file_handler = SharedLogHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    configure.done = True  # type: ignore[attr-defined]
