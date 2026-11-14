"""Replace the stored museum images with the larger versions close-ups need.

    uv run python -m artlens_ai.upgrade_images            # all of them, resumable
    uv run python -m artlens_ai.upgrade_images --limit 50

Art Institute images go from 843 to 1686 px wide; Met images from "small" to the full image,
kept at most 2000 px. Only public-domain (CC0) works are touched, and the Met's public-domain
flag is checked again for each one. Each image is downloaded beside the old one and swapped in
only once it is a valid JPEG, so an interruption never leaves a broken image. Progress is
recorded, so a re-run continues where it stopped.

The search index keeps using its stored keypoints until `build_index --rebuild` runs.
"""

import argparse
import logging
import time
from pathlib import Path

import httpx

from artlens_ai.db import connect
from artlens_ai.images import DownloadError, download_image
from artlens_ai.loaders import aic
from artlens_ai.loaders.met import OBJECT_URL
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

DELAY_SECONDS = 0.2
SMALL_AIC = "/full/843,/"


def progress_file(settings: Settings) -> Path:
    return settings.data_dir / "images" / "upgraded.txt"


def larger_url(client: httpx.Client, artwork_id: str, image_url: str) -> str | None:
    """The larger image's address, or None when there is none (or the work is no longer CC0)."""
    source, _, source_id = artwork_id.partition(":")
    if source == "aic":
        if SMALL_AIC not in image_url:
            return None
        return image_url.replace(SMALL_AIC, f"/full/{aic.IMAGE_WIDTH},/")
    if source == "met":
        response = client.get(OBJECT_URL.format(source_id))
        if response.status_code != 200:
            return None
        record = response.json()
        if record.get("isPublicDomain") is not True:
            return None
        return record.get("primaryImage") or None
    return None


def upgrade_one(
    client: httpx.Client, settings: Settings, artwork_id: str, image_url: str, image_path: str
) -> str | None:
    """Swap in the larger image. Returns its URL, or None when the stored image stays as it is."""
    url = larger_url(client, artwork_id, image_url)
    if url is None:
        return None
    target = settings.data_dir / image_path
    fresh = target.with_name(target.stem + ".large.jpg")
    fresh.unlink(missing_ok=True)
    try:
        if not download_image(client, url, fresh):
            return None
    except (httpx.HTTPError, DownloadError) as exc:
        # The museum refused a bigger copy (a small original, or too large to accept): keep ours.
        logger.info("%s keeps its current image: %s", artwork_id, type(exc).__name__)
        fresh.unlink(missing_ok=True)
        return None
    fresh.replace(target)
    return url


def run(
    settings: Settings, client: httpx.Client, limit: int | None = None, delay: float = DELAY_SECONDS
) -> dict[str, int]:
    done_file = progress_file(settings)
    done = set(done_file.read_text().split()) if done_file.exists() else set()
    counts = {"upgraded": 0, "kept": 0, "skipped": 0}
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_url, image_path FROM artworks"
            " WHERE source IN ('aic', 'met') AND image_path IS NOT NULL ORDER BY id"
        ).fetchall()
        done_file.parent.mkdir(parents=True, exist_ok=True)
        with done_file.open("a") as log:
            for artwork_id, image_url, image_path in rows:
                if artwork_id in done:
                    counts["skipped"] += 1
                    continue
                if limit is not None and counts["upgraded"] + counts["kept"] >= limit:
                    break
                url = upgrade_one(client, settings, artwork_id, image_url, image_path)
                if url:
                    connection.execute("UPDATE artworks SET image_url = %s WHERE id = %s", (url, artwork_id))
                    connection.commit()
                    counts["upgraded"] += 1
                else:
                    counts["kept"] += 1
                log.write(artwork_id + "\n")
                log.flush()
                if (counts["upgraded"] + counts["kept"]) % 250 == 0:
                    logger.info("%s", counts)
                time.sleep(delay)
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int)
    arguments = parser.parse_args()
    settings = Settings()
    headers = {"User-Agent": settings.ingest_user_agent, "AIC-User-Agent": settings.ingest_user_agent}
    with httpx.Client(headers=headers, timeout=60, follow_redirects=False) as client:
        logger.info("done: %s", run(settings, client, arguments.limit))


if __name__ == "__main__":
    main()
