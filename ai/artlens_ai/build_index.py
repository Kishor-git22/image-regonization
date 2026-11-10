"""Fingerprint every stored artwork and fill the search index.

    uv run python -m artlens_ai.build_index

Safe to stop and re-run: artworks already in the index are skipped unless --rebuild.
"""

import argparse
import logging
import time

from artlens_ai import index
from artlens_ai.db import connect
from artlens_ai.search import fingerprint_file
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)


def run(settings: Settings, limit: int | None = None, rebuild: bool = False) -> dict[str, int]:
    counts = {"indexed": 0, "skipped": 0, "failed": 0}
    client = index.qdrant(settings)
    cache = index.valkey(settings)
    index.ensure_collection(client)
    done = set() if rebuild else index.indexed_ids(client)
    started = time.monotonic()
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    for artwork_id, image_path in rows:
        if limit is not None and counts["indexed"] >= limit:
            break
        if artwork_id in done:
            counts["skipped"] += 1
            continue
        try:
            print_ = fingerprint_file(settings.data_dir / image_path)
            index.store(client, cache, settings, artwork_id, print_)
            counts["indexed"] += 1
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop a long build
            logger.warning("%s failed: %s: %s", artwork_id, type(exc).__name__, exc)
            counts["failed"] += 1
        if counts["indexed"] and counts["indexed"] % 200 == 0:
            rate = counts["indexed"] / (time.monotonic() - started)
            logger.info("%s, %.1f artworks/s", counts, rate)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="stop after this many newly indexed artworks")
    parser.add_argument("--rebuild", action="store_true", help="re-index everything, replacing existing points")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    started = time.monotonic()
    counts = run(settings, arguments.limit, arguments.rebuild)
    logger.info("finished %s in %.0f s", counts, time.monotonic() - started)


if __name__ == "__main__":
    main()
