"""Artworks uploaded to a gallery event from the app.

Every photo is decoded and saved again as a fresh JPEG under a random name. Saving again
drops everything but the pixels, including EXIF data such as the GPS position where the
photo was taken, and the stored file name never comes from the request.
"""

import io
import logging
import uuid
from pathlib import Path

import cv2
import numpy as np
import psycopg
from artlens_ai import appearance
from PIL import Image, ImageOps
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

MAX_PHOTOS = 10
# Big enough for a sharp result image and for the matcher, which works at 512 px.
STORED_LONG_SIDE = 2048
STORED_QUALITY = 90


class ArtworkIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    artist: str = Field(min_length=1, max_length=200)
    medium: str = Field(min_length=1, max_length=200)
    year: str | None = Field(default=None, max_length=40)
    size: str | None = Field(default=None, max_length=100)
    price: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=2000)


def clean_jpeg(data: bytes) -> bytes:
    """The photo's pixels only, upright, at most STORED_LONG_SIDE, as a JPEG with no metadata."""
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
        # JPEGs can be decoded at a reduced size: no bigger than needed for STORED_LONG_SIDE,
        # instead of full resolution. Measured on the whole upload path: 184 -> 107 MB (about 1.7x)
        # for a 24.6 MP photo; no change for a 12 MP phone photo, which can't go smaller.
        image.draft("RGB", (STORED_LONG_SIDE, STORED_LONG_SIDE))
        upright = ImageOps.exif_transpose(image)
        pixels = upright.convert("RGB")
    pixels.thumbnail((STORED_LONG_SIDE, STORED_LONG_SIDE))
    pixels.info.clear()  # Pillow would write a comment found here into the new file
    buffer = io.BytesIO()
    pixels.save(buffer, "JPEG", quality=STORED_QUALITY)  # no exif= argument: nothing is copied over
    return buffer.getvalue()


def key_gallery(connection: psycopg.Connection, key_id: int) -> int | None:
    """The gallery an active API key belongs to (an upload key), or None for a scan-only,
    revoked or unknown key."""
    row = connection.execute(
        "SELECT gallery_id FROM api_keys WHERE id = %s AND revoked_at IS NULL", (key_id,)
    ).fetchone()
    return row[0] if row else None


def event_gallery(connection: psycopg.Connection, event_id: int) -> tuple[int, str] | None:
    """The gallery an event belongs to, as (id, name), or None for an unknown event."""
    return connection.execute(
        "SELECT g.id, g.name FROM events e JOIN galleries g ON g.id = e.gallery_id WHERE e.id = %s", (event_id,)
    ).fetchone()


ARTIST_ID = "SELECT id FROM artists WHERE name = %s AND birth_year IS NULL AND death_year IS NULL"

NEW_ARTWORK = """
INSERT INTO artworks (
    id, source, source_id, title, artist_id, date_display, medium, dimensions, description,
    credit_line, image_path, licence, event_id, price, rights_confirmed_at, palette, skeleton_path
)
VALUES (%s, 'gallery', %s, %s, %s, %s, %s, %s, %s, %s, %s, 'gallery', %s, %s, now(), %s, %s)
"""


def _artist_id(connection: psycopg.Connection, name: str) -> int:
    connection.execute("INSERT INTO artists (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
    return connection.execute(ARTIST_ID, (name,)).fetchone()[0]


def store_artworks(
    connection: psycopg.Connection,
    data_dir: Path,
    event_id: int,
    gallery_name: str,
    items: list[tuple[ArtworkIn, bytes]],
    cleaned: bool = False,
) -> list[dict]:
    """Save every photo, its skeleton drawing and its record in one go: all of them, or none.

    `cleaned` says the photos already went through clean_jpeg (the API does that inside its
    memory slot, so the disk and database work here runs outside it).
    """
    folder = data_dir / "images" / "gallery"
    folder.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    saved = []
    try:
        for details, photo in items:
            key = uuid.uuid4().hex
            relative = f"images/gallery/{key}.jpg"
            skeleton_relative = f"images/gallery/{key}-skeleton.png"
            stored = photo if cleaned else clean_jpeg(photo)
            pixels = cv2.imdecode(np.frombuffer(stored, np.uint8), cv2.IMREAD_COLOR)
            for target, content in ((relative, stored), (skeleton_relative, appearance.skeleton_png(pixels))):
                (data_dir / target).write_bytes(content)
                written.append(data_dir / target)
            artwork_id = f"gallery:{key}"
            connection.execute(
                NEW_ARTWORK,
                (
                    artwork_id,
                    key,
                    details.title,
                    _artist_id(connection, details.artist),
                    details.year,
                    details.medium,
                    details.size,
                    details.description,
                    gallery_name,
                    relative,
                    event_id,
                    details.price,
                    Jsonb(appearance.palette_colours(pixels)),
                    skeleton_relative,
                ),
            )
            saved.append({"id": artwork_id, "title": details.title, "image_path": relative})
        connection.commit()
    except Exception:
        connection.rollback()
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return saved
