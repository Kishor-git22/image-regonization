import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np
from PIL import Image

from artlens_ai.stamp import has_publication_stamp

IMAGE_HOSTS = frozenset({"images.metmuseum.org", "www.artic.edu"})
# The one move to another host we follow: since December 2026 the Met answers its image addresses
# with a 302 to the same path on this host (#422). Not in IMAGE_HOSTS, so no record can name it.
REDIRECT_HOSTS = {"images.metmuseum.org": "images2.metmuseum.org"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# The client's timeout is per read, so a server sending a trickle of bytes could hold a download
# open forever (one held the image upgrade for 50 minutes on 14 Nov 2026). Images only: a museum image of up
# to 20 MB arrives in well under this on an ordinary connection. It is checked as each piece of
# the body arrives, so the worst case is this plus one read timeout per request (about 3 minutes,
# 4 after a redirect); a server trickling its headers is still bounded only by the read timeout.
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

    The client must be created with follow_redirects=False, so every redirect is checked here
    first. One is followed, over HTTPS only: to the same host (the Art Institute answers some
    1,686 px requests with a 307 to the 843 px image of the same work), or the Met's move to its
    second image host (REDIRECT_HOSTS, same path). Any other redirect is refused, so a request
    never leaves allowed_hosts and that one host.
    """
    if destination.exists():
        return False
    _check_allowed(url, allowed_hosts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    try:
        # No total limit unless asked: the museum data dumps (hundreds of MB) take longer than any image.
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        with _open(client, url, allowed_hosts) as response:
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


MAX_REDIRECTS = 1


def _check_allowed(url: str, allowed_hosts: frozenset[str]) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in allowed_hosts:
        raise DownloadError(f"refused URL outside the allowed hosts: {url}")


def _redirect_allowed(response: httpx.Response, from_url: httpx.URL) -> bool:
    """A redirect we follow: HTTPS, the default port, no user name or password, and either the
    same host or the same path on that host's one entry in REDIRECT_HOSTS.

    Checked on httpx's own parse of the next request (not a second parser), so the check and
    the request cannot disagree about where it goes. No other host: the Art Institute's 307
    stays on its own server, and a record must never end up holding another museum's image.
    """
    target = response.next_request.url if response.next_request is not None else None
    if target is None:
        return False
    same_host = target.host == from_url.host
    moved = target.host == REDIRECT_HOSTS.get(from_url.host) and target.raw_path == from_url.raw_path
    return target.scheme == "https" and (same_host or moved) and target.port in (None, 443) and not target.userinfo


@contextmanager
def _open(client: httpx.Client, url: str, allowed_hosts: frozenset[str]) -> Iterator[httpx.Response]:
    """Stream url, following at most MAX_REDIRECTS redirects that _redirect_allowed accepts."""
    for hop in range(MAX_REDIRECTS + 1):
        try:
            stream = client.stream("GET", url)
            response = stream.__enter__()
        except httpx.InvalidURL as exc:
            # A malformed address must fail this one download, not abort the whole run.
            raise DownloadError(f"invalid URL: {exc}") from exc
        try:
            follow = response.is_redirect and hop < MAX_REDIRECTS and _redirect_allowed(response, response.url)
            if not follow:
                # Any redirect we do not follow is an HTTP error, as before; other errors too.
                response.raise_for_status()
                yield response
                return
            next_url = str(response.next_request.url)
            next_hosts = allowed_hosts | {REDIRECT_HOSTS.get(response.url.host, response.url.host)}
        finally:
            stream.__exit__(None, None, None)
        _check_allowed(next_url, next_hosts)
        url = next_url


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
