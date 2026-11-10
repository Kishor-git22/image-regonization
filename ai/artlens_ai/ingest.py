"""Bring museum records and images into the catalog.

    uv run python -m artlens_ai.ingest --source aic --limit 5000

Safe to stop and re-run: stored works are skipped and failed downloads are retried.
"""

import argparse
import logging
import time

import httpx

from artlens_ai.catalog import upsert
from artlens_ai.db import connect, migrate
from artlens_ai.images import DownloadError, download_image
from artlens_ai.loaders import aic, met
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

LOADERS = {"aic": aic.load, "met": met.load}
IMAGE_DELAY_SECONDS = 0.2


def run(source: str, limit: int, settings: Settings, client: httpx.Client) -> dict[str, int]:
    counts = {"stored": 0, "failed": 0}
    with connect(settings) as connection:
        migrate(connection)
        done = {row[0] for row in connection.execute("SELECT id FROM artworks WHERE image_path IS NOT NULL")}
        for artwork in LOADERS[source](client, settings, limit, done):
            upsert(connection, artwork)
            try:
                if download_image(client, artwork.image_url, settings.data_dir / artwork.image_path):
                    time.sleep(IMAGE_DELAY_SECONDS)
                connection.execute(
                    "UPDATE artworks SET image_path = %s WHERE id = %s", (artwork.image_path, artwork.id)
                )
                counts["stored"] += 1
            except (httpx.HTTPError, DownloadError) as exc:
                # The row stays without an image path, so the next run tries this work again.
                logger.warning("image for %s failed: %s", artwork.id, exc)
                counts["failed"] += 1
            connection.commit()
            if (counts["stored"] + counts["failed"]) % 100 == 0:
                logger.info("%s: %s", source, counts)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", choices=sorted(LOADERS), required=True)
    parser.add_argument("--limit", type=int, default=1000, help="new works to add in this run")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    headers = {"User-Agent": settings.ingest_user_agent, "AIC-User-Agent": settings.ingest_user_agent}
    transport = httpx.HTTPTransport(retries=3)
    with httpx.Client(headers=headers, timeout=60, follow_redirects=False, transport=transport) as client:
        counts = run(arguments.source, arguments.limit, settings, client)
    logger.info("finished %s: %s", arguments.source, counts)


if __name__ == "__main__":
    main()
