"""Withdraw museum images that are stamped "Not for publication".

    uv run python -m artlens_ai.withdraw_stamped            # list them, change nothing
    uv run python -m artlens_ai.withdraw_stamped --apply    # withdraw them

A withdrawn artwork leaves the index, its image file is deleted, and its record is left
without an image, the same state as a failed download. Gallery uploads are never looked at.
Safe to stop and re-run: it works from the files on disk, so anything left over is found again.
"""

import argparse
import logging
from pathlib import Path

import cv2

from artlens_ai import index
from artlens_ai.db import connect
from artlens_ai.settings import Settings
from artlens_ai.stamp import has_publication_stamp

logger = logging.getLogger(__name__)

# Only images we downloaded from a museum. A gallery's own upload is theirs to publish.
MUSEUM_SOURCES = ("aic", "met")


def stamped_files(settings: Settings) -> list[tuple[str, Path]]:
    """(artwork id, image file) for every stored museum image that carries the caption."""
    found = []
    for source in MUSEUM_SOURCES:
        for path in sorted((settings.data_dir / "images" / source).glob("*.jpg")):
            grey = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if grey is not None and has_publication_stamp(grey):
                found.append((f"{source}:{path.stem}", path))
    return found


def run(settings: Settings, apply: bool) -> dict[str, int]:
    stamped = stamped_files(settings)
    counts = {"stamped": len(stamped), "withdrawn": 0}
    if not apply or not stamped:
        for artwork_id, _ in stamped:
            logger.info("stamped, not withdrawn (dry run): %s", artwork_id)
        return counts
    client = index.qdrant(settings)
    cache = index.valkey(settings)
    with connect(settings) as connection:
        for artwork_id, path in stamped:
            index.remove(client, cache, settings, artwork_id)
            connection.execute(
                "UPDATE artworks SET image_path = NULL WHERE id = %s AND source = ANY(%s)",
                (artwork_id, list(MUSEUM_SOURCES)),
            )
            connection.commit()
            # Last, so a run stopped part-way still finds the file and finishes the job.
            path.unlink()
            counts["withdrawn"] += 1
            logger.info("withdrawn: %s", artwork_id)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="withdraw the stamped images (default: only list them)")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(run(Settings(), arguments.apply))


if __name__ == "__main__":
    main()
