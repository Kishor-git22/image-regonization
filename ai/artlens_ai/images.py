import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np
from PIL import Image

from artlens_ai.stamp import has_publication_stamp

IMAGE_HOSTS = frozenset({"images.metmuseum.org", "www.artic.edu"})
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# The client's timeout is per read, so a server sending a trickle of bytes could hold a download
# open forever (one held the image upgrade for 50 minutes on 14 Nov 2026). Images only: a museum image of up
# to 20 MB arrives in well under this on an ordinary connection. It is checked as each piece of
# the body arrives, so the worst case is this plus one read timeout (about 3 minutes); a server
# trickling its headers is still bounded only by the read timeout.
MAX_DOWNLOAD_SECONDS = 120
# Stored images are kept at most this many pixels on the long side: enough detail for a
# close-up to match (a 15% detail still has ~250 px), small enough to keep the catalog modest.
MAX_STORED_SIDE = 2000


class DownloadError(Exception):
    """The file was refused: wrong place, too large, or not what it claims to be."""


def fetch(
    client: httpx.Client,
    url: str,
    destination: Path,
    allowed_hosts: frozenset[str],
    max_bytes: int,
    max_seconds: float | None = None,
) -> bool:
    """Download url to destination. Returns False, without a request, if the file is already there.

    The client must be created with follow_redirects=False, so a museum server cannot
    bounce the request to a host outside allowed_hosts.
    """
    if destination.exists():
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in allowed_hosts:
        raise DownloadError(f"refused URL outside the allowed hosts: {url}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    try:
        # No total limit unless asked: the museum data dumps (hundreds of MB) take longer than any image.
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        with client.stream("GET", url) as response:
            response.raise_for_status()
            written = 0
            with partial.open("wb") as file:
                for chunk in response.iter_bytes():
                    written += len(chunk)
                    if written > max_bytes:
                        raise DownloadError(f"larger than {max_bytes} bytes: {url}")
                    if deadline is not None and time.monotonic() > deadline:
                        raise DownloadError(f"took longer than {max_seconds} s: {url}")
                    file.write(chunk)
        # Renamed only when complete, so an interrupted run never leaves a half file behind.
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)
    return True


def download_image(client: httpx.Client, url: str, destination: Path) -> bool:
    """Fetch a museum image and keep it only if it decodes as a JPEG we may show."""
    if not fetch(client, url, destination, IMAGE_HOSTS, MAX_IMAGE_BYTES, MAX_DOWNLOAD_SECONDS):
        return False
    try:
        with Image.open(destination, formats=("JPEG",)) as image:
            image.load()
            stamped = has_publication_stamp(np.asarray(image.convert("L")))
            if not stamped and max(image.size) > MAX_STORED_SIDE:
                image.thumbnail((MAX_STORED_SIDE, MAX_STORED_SIDE), Image.Resampling.LANCZOS)
                image.convert("RGB").save(destination, "JPEG", quality=92)
    except Exception as exc:  # decoders raise many types on bad data; all mean "not an image"
        destination.unlink(missing_ok=True)
        raise DownloadError(f"not a valid JPEG: {url}") from exc
    if stamped:
        destination.unlink(missing_ok=True)
        raise DownloadError(f"the image is stamped 'Not for publication': {url}")
    return True
