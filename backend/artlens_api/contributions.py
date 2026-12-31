"""Photos visitors chose to send after a scan found no match (#494).

Each photo has its own folder, `data/contributions/<day received>-<id>/`, apart from the catalogue's
images and outside the backups, which hold only the databases. Kept with it: the day, and the artwork's
name if the visitor gave one. Never kept: the key, the install, the address, or the photo's hidden data.
The owner reviews the photos: gives each a reason, or deletes it (always when it shows a face).

The visitor gets a random code that deletes the photo. Only a hash of it is stored, as the folder's
id, so the code can't be looked up later. The day in the name is all the deletion after KEEP_DAYS
needs: it works even if a file inside is damaged.
"""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import sentry_sdk

logger = logging.getLogger(__name__)

FOLDER = "contributions"
KEEP_DAYS = 90
# About 1 GB at up to 1 MB a photo, so visitors can never fill the server's disk.
MAX_STORED = 1000
SWEEP_SECONDS = 3600
CODE_BYTES = 15  # 120 random bits: 24 letters and digits, shown in groups of four
STORED = re.compile(r"(\d{4}-\d{2}-\d{2})-[0-9a-f]{32}")
UNFINISHED = ".new-"  # being written; left behind only if the server stopped halfway
UNFINISHED_SECONDS = 3600  # older than this it is a leftover, not another worker's photo
ALERT_SECONDS = 24 * 3600
OVERDUE = "ArtLens: visitors' photos could not be deleted on time (#494). Check data/contributions."

# Why a photo was not recognised, chosen by the owner while reviewing.
REASONS = ("not_in_catalogue", "blurry", "dark", "glare", "too_far", "other")

_lock = threading.Lock()


class Full(Exception):
    """MAX_STORED photos are waiting: no more are taken until some are deleted."""


def today() -> date:
    return datetime.now(UTC).date()


def _photo_id(code: str) -> str:
    plain = re.sub(r"[\s-]", "", code).upper()
    return hashlib.sha256(plain.encode()).hexdigest()[:32]


def _stored(data_dir: Path) -> list[Path]:
    root = data_dir / FOLDER
    return [path for path in root.iterdir() if STORED.fullmatch(path.name)] if root.is_dir() else []


def is_full(data_dir: Path) -> bool:
    return len(_stored(data_dir)) >= MAX_STORED


def save(data_dir: Path, photo: bytes, title: str | None) -> tuple[str, date]:
    """Store one cleaned photo. Returns the code that deletes it, and the day it is deleted anyway."""
    letters = base64.b32encode(secrets.token_bytes(CODE_BYTES)).decode()
    code = "-".join(letters[i : i + 4] for i in range(0, len(letters), 4))
    received = today()
    root = data_dir / FOLDER
    name = f"{received.isoformat()}-{_photo_id(code)}"
    unfinished = root / f"{UNFINISHED}{name}"
    with _lock:
        if is_full(data_dir):
            raise Full
        # Only the server's own user can open these folders.
        root.mkdir(mode=0o700, exist_ok=True)
        root.chmod(0o700)
        unfinished.mkdir(mode=0o700)
        try:
            (unfinished / "photo.jpg").write_bytes(photo)
            details = {"received": received.isoformat(), "title": title}
            (unfinished / "details.json").write_text(json.dumps(details, ensure_ascii=False), encoding="utf-8")
            unfinished.rename(root / name)
            _hide_time(root / name)
        except BaseException:
            shutil.rmtree(unfinished, ignore_errors=True)
            shutil.rmtree(root / name, ignore_errors=True)  # no answer, so no code: it must not stay
            raise
    return code, received + timedelta(days=KEEP_DAYS)


def delete(data_dir: Path, code: str) -> bool:
    """Delete the photo this code belongs to. False when there is none (or it is already gone)."""
    return delete_by_id(data_dir, _photo_id(code))


def delete_by_id(data_dir: Path, photo_id: str) -> bool:
    with _lock:
        path = _find(data_dir, photo_id)
        if path is None:
            return False
        shutil.rmtree(path)
        return True


def _hide_time(path: Path) -> None:
    """Date the files to the start of their day: the exact time could be matched with a scan in the activity log."""
    midnight = datetime.fromisoformat(path.name[:10]).replace(tzinfo=UTC).timestamp()
    for item in (*path.iterdir(), path):
        os.utime(item, (midnight, midnight))


def _find(data_dir: Path, photo_id: str) -> Path | None:
    return next((path for path in _stored(data_dir) if path.name.endswith(f"-{photo_id}")), None)


# ---------- the owner's review ----------


def _details(path: Path) -> dict:
    """What is kept with a photo; empty if the file is damaged, so the photo can still be deleted."""
    try:
        details = json.loads((path / "details.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return details if isinstance(details, dict) else {}


def listing(data_dir: Path) -> list[dict]:
    """Every stored photo, oldest first: the next to be deleted comes first."""
    photos = []
    for path in sorted(_stored(data_dir), key=lambda path: path.name):
        received = date.fromisoformat(path.name[:10])
        details = _details(path)
        reason = details.get("reason")
        photos.append(
            {
                "id": path.name[11:],
                "received": received.isoformat(),
                "delete_on": (received + timedelta(days=KEEP_DAYS)).isoformat(),
                "title": details.get("title"),
                "reason": reason if reason in REASONS else None,
            }
        )
    return photos


def photo_bytes(data_dir: Path, photo_id: str) -> bytes | None:
    path = _find(data_dir, photo_id)
    try:
        return (path / "photo.jpg").read_bytes() if path else None
    except FileNotFoundError:  # deleted meanwhile
        return None


def set_reason(data_dir: Path, photo_id: str, reason: str) -> bool:
    """Keep why the photo was not recognised. False when there is no such photo."""
    with _lock:
        path = _find(data_dir, photo_id)
        if path is None:
            return False
        details = {"received": path.name[:10], "title": None} | _details(path) | {"reason": reason}
        new = path / "details.new"
        try:
            new.write_text(json.dumps(details, ensure_ascii=False), encoding="utf-8")
            new.replace(path / "details.json")
            _hide_time(path)
        except FileNotFoundError:  # another worker deleted it meanwhile
            return False
        return True


def delete_expired(data_dir: Path) -> int:
    """Delete every photo that has been kept for KEEP_DAYS, and old half-written ones. Returns how many.

    Raises OSError after trying them all if one could not be deleted."""
    root = data_dir / FOLDER
    if not root.is_dir():
        return 0
    last_day = (today() - timedelta(days=KEEP_DAYS)).isoformat()
    deleted = stuck = 0
    with _lock:
        for path in root.iterdir():
            found = STORED.fullmatch(path.name)
            try:
                if found:
                    due = found[1] <= last_day
                else:
                    due = path.name.startswith(UNFINISHED) and time.time() - path.stat().st_mtime > UNFINISHED_SECONDS
                if due:
                    shutil.rmtree(path)
                    deleted += 1
            except FileNotFoundError:
                continue  # another worker was faster
            except OSError as exc:  # one stuck folder must not keep the others; tried again next time
                stuck += 1
                logger.error("a photo that should be gone could not be deleted: %s", type(exc).__name__)
    if stuck:
        raise OSError(f"{stuck} photos could not be deleted")
    return deleted


def keep_deleting(data_dir: Path) -> Callable[[], None]:
    """Run delete_expired now and every SWEEP_SECONDS, also while the button is off. Returns its stop.

    A failure is logged each time, and reported to GlitchTip (when that is set up) once a day."""
    stopped = threading.Event()

    def run() -> None:
        alerted = -float("inf")
        while True:
            try:
                delete_expired(data_dir)
            except Exception as exc:  # noqa: BLE001 - the deletion must never stop for good
                logger.error("deleting old photos failed: %s", type(exc).__name__)
                if time.monotonic() - alerted >= ALERT_SECONDS:
                    alerted = time.monotonic()
                    sentry_sdk.capture_message(OVERDUE, level="error")  # does nothing without GlitchTip
            if stopped.wait(SWEEP_SECONDS):
                return

    threading.Thread(target=run, name="delete-old-photos", daemon=True).start()
    return stopped.set
