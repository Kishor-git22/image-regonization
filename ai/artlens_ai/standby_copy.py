"""The last step of InstaBox's copy of our own server (#711): bring the search index in line with the
catalogue that was just restored, then note how old this copy is.

    uv run python -m artlens_ai.standby_copy <snapshot id> <when it was taken>

infra/instabox/backup.sh copy runs it. Safe to stop and run again: nothing is noted until all is done, and
what is half done is completed by the next run. Meanwhile an artwork that isn't in both the catalogue and
the index gives no match, never a wrong one.
"""

import json
import logging
import sys
from datetime import UTC, datetime

from artlens_ai import build_index, index, vocabulary
from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

# The API reads it on every request (artlens_api.standby).
COPY_NOTE = "standby.json"


def sync_index(settings: Settings) -> int:
    """Index what is new and remove what is gone. Returns how many pictures could not be read."""
    # build_index would train a new one, and redo every artwork with it.
    if not vocabulary.path(settings.data_dir).is_file():
        raise SystemExit("standby: no vocabulary here; move all the data first (docs/own-server.md)")
    with connect(settings) as connection:
        wanted = {row[0] for row in connection.execute("SELECT id FROM artworks WHERE image_path IS NOT NULL")}
    if not wanted:
        raise SystemExit("standby: the catalogue is empty; the index stays as it was")
    client, cache = index.qdrant(settings), index.valkey(settings)
    indexed = index.indexed_ids(client)
    # Every collection is asked: a removal that was interrupted may have got through the first only.
    others = (
        index.WORDS_COLLECTION,
        index.LOWRES_WORDS_COLLECTION,
        index.EMBEDDINGS_COLLECTION,
        index.CROPS_COLLECTION,
    )
    gone = indexed.union(*(index.indexed_ids(client, name) for name in others)) - wanted
    # index.store writes to Qdrant first, then Valkey, then the keypoints file, and build_index goes by
    # Qdrant alone: an artwork cut off in between would count as done for ever.
    half = {key for key in indexed & wanted if not index.keypoint_path(settings, key).is_file()}
    for artwork_id in gone | half:
        index.remove(client, cache, settings, artwork_id)
    # A missing pHash is put back from Qdrant, which holds a copy: a Valkey that lost its data must not
    # cause every artwork to be indexed again.
    hashed = {key.decode() for key in cache.hkeys(index.phash_values_key())}
    if indexed - gone - half - hashed:
        index.refill_phashes(client, cache)
    # Skips what it has, step by step, so an artwork that an earlier run left half done is completed.
    counts = build_index.run(settings, group=False)  # the duplicate groups came with the catalogue
    logger.info("standby: removed %d, redone %d, %s", len(gone), len(half), counts)
    return sum(count for name, count in counts.items() if name.endswith("failed"))


def write_note(settings: Settings, snapshot: str, taken_at: datetime, failed: int) -> None:
    """In one step, so a power cut leaves the old note or the new one. backup.sh reports `failed` until it is 0."""
    note = settings.data_dir / COPY_NOTE
    partial = note.with_suffix(".part")
    partial.write_text(
        json.dumps({"snapshot": snapshot, "taken_at": taken_at.astimezone(UTC).isoformat(), "failed": failed})
    )
    partial.replace(note)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    snapshot, taken_at = sys.argv[1], datetime.fromisoformat(sys.argv[2])
    settings = Settings()
    failed = sync_index(settings)
    write_note(settings, snapshot, taken_at, failed)
    if failed:
        raise SystemExit(f"standby: the copy is in use, but {failed} pictures could not be indexed (see above)")


if __name__ == "__main__":
    main()
