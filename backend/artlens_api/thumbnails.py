"""Reduced copies of artwork images, so a result loads quickly on a weak network.

Switched on and off with SMALL_IMAGES_ENABLED. Off, a requested width is ignored and the
original is served, exactly as before this module existed.

Only a few widths are offered, so a client cannot make the server resize to arbitrary sizes,
and each resized copy is kept in a small in-memory cache.
"""

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image

ALLOWED_WIDTHS = (300, 600, 1200)
JPEG_QUALITY = 80
CACHE_SIZE = 256


def resized_jpeg(path: Path, width: int) -> bytes:
    """The image at `path`, at most `width` pixels wide, as JPEG. Never enlarged."""
    if width not in ALLOWED_WIDTHS:
        raise ValueError(f"width must be one of {ALLOWED_WIDTHS}")
    # The modification time is part of the key, so a replaced image is not served stale.
    return _resize(str(path), path.stat().st_mtime_ns, width)


@lru_cache(maxsize=CACHE_SIZE)
def _resize(path: str, _mtime_ns: int, width: int) -> bytes:
    # Only the formats the catalog stores; never one of Pillow's many other decoders.
    with Image.open(path, formats=("JPEG", "PNG")) as image:
        image = image.convert("RGB")
        if image.width > width:
            height = max(1, round(image.height * width / image.width))
            image = image.resize((width, height), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()
