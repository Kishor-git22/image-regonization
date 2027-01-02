"""Fingerprint every stored artwork and fill the search index.

    uv run python -m artlens_ai.build_index

Five steps. First every artwork is fingerprinted. Then its SIFT keypoints become visual
words: a vocabulary is trained from our own artworks' keypoints the first time (or with
--rebuild-vocabulary), and each artwork's word weights are stored for the shortlist.
Then each artwork gets a small (low-resolution) reference with its own words, for photos
from poor cameras. With the ArtLens-1 model (`make model`), each artwork's embedding is stored
for the shortlist. Last, records of the same artwork are grouped, and parts are linked to their whole
(see duplicates.py).

Safe to stop and re-run: artworks already in the index are skipped unless --rebuild.
"""

import argparse
import logging
import math
import shutil
import time
from pathlib import Path

import cv2
import numpy as np

from artlens_ai import crops, duplicates, embedding, index, vocabulary
from artlens_ai.db import connect, migrate
from artlens_ai.search import FAINT_KEYPOINTS, fingerprint_file
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)


def run(
    settings: Settings,
    limit: int | None = None,
    rebuild: bool = False,
    rebuild_vocabulary: bool = False,
    words: int = vocabulary.WORDS,
    group: bool = True,
) -> dict[str, int]:
    """`group=False` leaves out the last step, which compares every artwork and writes to the catalogue."""
    counts = {"indexed": 0, "skipped": 0, "failed": 0}
    client = index.qdrant(settings)
    cache = index.valkey(settings)
    index.ensure_collection(client)
    done = set() if rebuild else index.indexed_ids(client)
    started = time.monotonic()
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path, title FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    for artwork_id, image_path, _ in rows:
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
    counts |= index_words(settings, client, rebuild_vocabulary or rebuild, words)
    counts |= index_lowres(settings, client, recreate=rebuild_vocabulary or rebuild, refresh=rebuild)
    counts |= index_embeddings(settings, client, recreate=rebuild)
    counts |= index_crops(settings, client, recreate=rebuild)
    if not group:
        return counts
    image_paths = {artwork_id: image_path for artwork_id, image_path, _ in rows}
    titles = {artwork_id: title for artwork_id, _, title in rows}
    groups, parts = duplicates.find(settings, cache, client, image_paths, titles)
    save_duplicates(settings, groups, parts)
    return counts | duplicates.summary(groups, parts)


def save_duplicates(settings: Settings, groups: dict[str, str], parts: dict[str, str]) -> None:
    """Store the duplicate groups and part links, migrating first so the columns exist."""
    with connect(settings) as connection:
        migrate(connection)
        duplicates.save(connection, groups, parts)


def _descriptors(settings: Settings, artwork_id: str) -> np.ndarray:
    stored = index.load_keypoints(settings, artwork_id)
    return stored[1] if stored is not None else np.zeros((0, 128), np.float32)


def train_vocabulary(settings: Settings, artwork_ids: list[str], words: int):
    """Learn visual words from the indexed artworks, then count each artwork's words.

    Returns the vocabulary and every artwork's (distinct words, counts), so the counts are
    computed once and reused for both the idf and the stored weights.
    """
    rng = np.random.default_rng(vocabulary.SEED)
    # An even share from every artwork, so no single busy painting dominates the words.
    share = math.ceil(vocabulary.TRAINING_SAMPLE / len(artwork_ids))
    samples = []
    for artwork_id in artwork_ids:
        descriptors = _descriptors(settings, artwork_id)
        if len(descriptors):
            picked = rng.choice(len(descriptors), min(share, len(descriptors)), replace=False)
            samples.append(vocabulary.rootsift(descriptors[picked]))
    if not samples:
        raise ValueError("no stored keypoints to train a vocabulary on")
    logger.info("training %d visual words on %d descriptors", words, sum(len(s) for s in samples))
    centres = vocabulary.train(np.concatenate(samples), words)
    norms = (centres**2).sum(axis=1)
    counts = {
        artwork_id: vocabulary.word_counts(_descriptors(settings, artwork_id), centres, norms)
        for artwork_id in artwork_ids
    }
    idf = vocabulary.inverse_document_frequency([distinct for distinct, _ in counts.values()], len(centres))
    return vocabulary.Vocabulary(centres=centres, idf=idf), counts


def index_words(settings: Settings, client, rebuild_vocabulary: bool, words: int) -> dict[str, int]:
    """Store every fingerprinted artwork's visual-word weights."""
    result = {"words_indexed": 0, "words_empty": 0}
    artwork_ids = sorted(index.indexed_ids(client))
    if not artwork_ids:
        return result
    source = vocabulary.path(settings.data_dir)
    model = None if rebuild_vocabulary else vocabulary.load(source)
    if model is None:
        model, counts = train_vocabulary(settings, artwork_ids, words)
        vocabulary.save(model, source)
        # Word ids from any earlier vocabulary mean nothing now, so start the collection afresh.
        index.ensure_words_collection(client, recreate=True)
        pending = list(counts.items())
    else:
        index.ensure_words_collection(client)
        done = index.indexed_ids(client, index.WORDS_COLLECTION)
        pending = [
            (artwork_id, vocabulary.word_counts(_descriptors(settings, artwork_id), model.centres, model.norms))
            for artwork_id in artwork_ids
            if artwork_id not in done
        ]
    batch = []
    for artwork_id, (distinct, occurrences) in pending:
        indices, values = vocabulary.weigh(distinct, occurrences, model.idf)
        if len(indices) == 0:
            # No keypoints at all: words cannot find it, though pHash still can.
            result["words_empty"] += 1
            continue
        batch.append((artwork_id, indices, values))
        if len(batch) >= index.WORDS_BATCH:
            index.store_words(client, batch)
            result["words_indexed"] += len(batch)
            batch = []
    if batch:
        index.store_words(client, batch)
        result["words_indexed"] += len(batch)
    logger.info("visual words: %s", result)
    return result


def _read(path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"could not read {path}")
    return image


def index_lowres(settings: Settings, client, recreate: bool = False, refresh: bool = False) -> dict[str, int]:
    """Give every indexed artwork its small reference and that reference's words.

    Needs the vocabulary, so it runs after index_words. `recreate` empties the low-resolution
    words (a new vocabulary); `refresh` also redoes the small reference files.
    """
    result = {"lowres_indexed": 0, "lowres_failed": 0}
    model = vocabulary.load(vocabulary.path(settings.data_dir))
    indexed = index.indexed_ids(client)
    if model is None or not indexed:
        return result
    index.ensure_words_collection(client, recreate=recreate, collection=index.LOWRES_WORDS_COLLECTION)
    done = index.indexed_ids(client, index.LOWRES_WORDS_COLLECTION)
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    batch = []
    for artwork_id, image_path in rows:
        if artwork_id not in indexed or artwork_id in done:
            continue
        try:
            stored = None if refresh else index.load_lowres_keypoints(settings, artwork_id)
            if stored is None:
                descriptors = index.store_lowres(settings, artwork_id, _read(settings.data_dir / image_path))
            else:
                descriptors = stored.descriptors
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop a long build
            logger.warning("%s small reference failed: %s: %s", artwork_id, type(exc).__name__, exc)
            result["lowres_failed"] += 1
            continue
        indices, values = vocabulary.weights(descriptors, model)
        if len(indices) == 0:
            continue
        batch.append((artwork_id, indices, values))
        if len(batch) >= index.WORDS_BATCH:
            index.store_words(client, batch, index.LOWRES_WORDS_COLLECTION)
            result["lowres_indexed"] += len(batch)
            batch = []
    if batch:
        index.store_words(client, batch, index.LOWRES_WORDS_COLLECTION)
        result["lowres_indexed"] += len(batch)
    logger.info("small references: %s", result)
    return result


def index_embeddings(settings: Settings, client, recreate: bool = False) -> dict[str, int]:
    """Store every indexed artwork's ArtLens-1 vector. Skipped, with a warning, without the model."""
    result = {"embeddings_indexed": 0, "embeddings_failed": 0}
    indexed = index.indexed_ids(client)
    if not indexed:
        return result
    if not embedding.available(settings):
        logger.warning("no ArtLens-1 model, so no embeddings stored; run `make model`, then build_index")
        return result
    index.ensure_embeddings_collection(client, recreate=recreate)
    done = index.indexed_ids(client, index.EMBEDDINGS_COLLECTION)
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    batch = []
    for artwork_id, image_path in rows:
        if artwork_id not in indexed or artwork_id in done:
            continue
        try:
            batch.append((artwork_id, embedding.embed(settings, _read(settings.data_dir / image_path))))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop a long build
            logger.warning("%s embedding failed: %s: %s", artwork_id, type(exc).__name__, exc)
            result["embeddings_failed"] += 1
            continue
        if len(batch) >= index.WORDS_BATCH:
            index.store_embeddings(client, batch)
            result["embeddings_indexed"] += len(batch)
            batch = []
    if batch:
        index.store_embeddings(client, batch)
        result["embeddings_indexed"] += len(batch)
    logger.info("ArtLens-1 embeddings: %s", result)
    return result


# Log the crop build's progress about every this many artworks: it runs for hours on a small box.
CROPS_PROGRESS_EVERY = 500


def _crop_vectors(settings: Settings, image: np.ndarray) -> list[np.ndarray]:
    return [embedding.embed(settings, crop) for crop in crops.crops(image)]


def index_crops(settings: Settings, client, recreate: bool = False) -> dict[str, int]:
    """Store ArtLens-1 vectors of every indexed artwork's crops (#268). Skipped, with a warning, without the model.

    Resumable: an artwork with its crops stored already is skipped. An image too small to crop
    is counted and gets none; search still finds it by its whole-image vector.
    """
    result = {"crops_indexed": 0, "crops_too_small": 0, "crops_failed": 0}
    indexed = index.indexed_ids(client)
    if not indexed:
        return result
    if not embedding.available(settings):
        logger.warning("no ArtLens-1 model, so no crop vectors stored; run `make model`, then build_index")
        return result
    index.ensure_crops_collection(client, recreate=recreate)
    done = index.indexed_ids(client, index.CROPS_COLLECTION)
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    batch: list[tuple[str, list[np.ndarray]]] = []
    for artwork_id, image_path in rows:
        if artwork_id not in indexed or artwork_id in done:
            continue
        try:
            vectors = _crop_vectors(settings, _read(settings.data_dir / image_path))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop a long build
            logger.warning("%s crops failed: %s: %s", artwork_id, type(exc).__name__, exc)
            result["crops_failed"] += 1
            continue
        if not vectors:
            result["crops_too_small"] += 1
            continue
        batch.append((artwork_id, vectors))
        if len(batch) >= index.WORDS_BATCH // crops.CROP_COUNT:
            index.store_crops(client, batch)
            result["crops_indexed"] += len(batch)
            batch = []
            if result["crops_indexed"] % CROPS_PROGRESS_EVERY < index.WORDS_BATCH // crops.CROP_COUNT:
                logger.info("crops: %s", result)
    if batch:
        index.store_crops(client, batch)
        result["crops_indexed"] += len(batch)
    logger.info("ArtLens-1 crops: %s", result)
    return result


def index_one(settings: Settings, client, cache, artwork_id: str, image_path) -> bool:
    """Make one newly stored artwork findable straight away, without a full rebuild.

    Returns True when its visual words were stored too. Without a vocabulary yet, only the
    fingerprint and pHash are stored; the next build_index run adds the words.
    """
    index.ensure_collection(client)
    print_ = fingerprint_file(image_path)
    index.store(client, cache, settings, artwork_id, print_)
    # A replaced image's old crops must never answer for the new one.
    index.remove_crops(client, artwork_id)
    if embedding.available(settings):
        try:
            vector = embedding.embed(settings, _read(image_path))
        except Exception as exc:  # noqa: BLE001 - the upload stays findable by words; build_index retries it
            logger.warning("%s embedding failed: %s", artwork_id, type(exc).__name__)
        else:
            index.ensure_embeddings_collection(client)
            index.store_embeddings(client, [(artwork_id, vector)])
            try:
                vectors = _crop_vectors(settings, _read(image_path))
            except Exception as exc:  # noqa: BLE001 - the whole-image vector still finds it; build_index retries
                logger.warning("%s crops failed: %s", artwork_id, type(exc).__name__)
            else:
                if vectors:
                    index.ensure_crops_collection(client)
                    index.store_crops(client, [(artwork_id, vectors)])
    model = vocabulary.load(vocabulary.path(settings.data_dir))
    if model is None:
        logger.warning("no vocabulary yet: %s is findable by pHash only until build_index runs", artwork_id)
        return False
    indices, values = vocabulary.weights(print_.descriptors, model)
    if len(indices) == 0:
        return False
    index.ensure_words_collection(client)
    index.store_words(client, [(artwork_id, indices, values)])
    small = index.store_lowres(settings, artwork_id, _read(image_path))
    small_indices, small_values = vocabulary.weights(small, model)
    if len(small_indices):
        index.ensure_words_collection(client, collection=index.LOWRES_WORDS_COLLECTION)
        index.store_words(client, [(artwork_id, small_indices, small_values)], index.LOWRES_WORDS_COLLECTION)
    return True


def faint_ids(settings: Settings, artwork_ids: list[str]) -> list[str]:
    """The artworks whose stored keypoints are too few to prove a match (#323)."""
    faint = []
    for artwork_id in artwork_ids:
        stored = index.load_keypoints(settings, artwork_id)
        if stored is not None and len(stored[0]) < FAINT_KEYPOINTS:
            faint.append(artwork_id)
    return faint


def refresh_faint(settings: Settings, client, cache, backup: Path) -> dict[str, int]:
    """Re-fingerprint only the faint artworks, after copying their keypoint files to `backup`.

    For a catalogue indexed before faint lines were lifted: a plain run skips artworks already
    indexed, and --rebuild redoes all of them. Safe to re-run: an artwork lifted above
    FAINT_KEYPOINTS is not picked again. The backup is for comparing before and after: the refresh
    also rewrites words, low-res reference and embedding, so roll back from a snapshot.
    """
    counts = {"faint": 0, "refreshed": 0, "still_faint": 0, "failed": 0}
    with connect(settings) as connection:
        paths = dict(connection.execute("SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL").fetchall())
    for artwork_id in faint_ids(settings, sorted(index.indexed_ids(client))):
        counts["faint"] += 1
        before = index.load_keypoints(settings, artwork_id)
        try:
            for source in (index.keypoint_path(settings, artwork_id), index.lowres_keypoint_path(settings, artwork_id)):
                if source.exists():
                    target = backup / source.relative_to(settings.data_dir)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            index_one(settings, client, cache, artwork_id, settings.data_dir / paths[artwork_id])
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop the rest
            logger.warning("%s failed: %s: %s", artwork_id, type(exc).__name__, exc)
            counts["failed"] += 1
            continue
        after = index.load_keypoints(settings, artwork_id)
        points = len(after[0]) if after is not None else 0
        logger.info("%s: %d -> %d keypoints", artwork_id, len(before[0]) if before is not None else 0, points)
        counts["refreshed"] += 1
        counts["still_faint"] += points < FAINT_KEYPOINTS
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="stop after this many newly indexed artworks")
    parser.add_argument("--rebuild", action="store_true", help="re-index everything, replacing existing points")
    parser.add_argument(
        "--rebuild-vocabulary",
        action="store_true",
        help="train a fresh vocabulary and re-index every artwork's words",
    )
    parser.add_argument(
        "--uncompress-keypoints",
        action="store_true",
        help="rewrite older compressed keypoint files uncompressed (faster scans), then stop",
    )
    parser.add_argument(
        "--refresh-faint",
        type=Path,
        metavar="BACKUP_DIR",
        help="re-fingerprint only artworks with too few keypoints, backing their files up here first, then stop",
    )
    parser.add_argument(
        "--refill-cache",
        action="store_true",
        help="after a restore: fill Valkey's fast lookup again from Qdrant, then stop",
    )
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    if arguments.uncompress_keypoints:
        logger.info("rewrote %d keypoint files uncompressed", index.uncompress_keypoints(settings))
        return
    if arguments.refill_cache:
        logger.info(
            "refilled the fast lookup of %d artworks",
            index.refill_phashes(index.qdrant(settings), index.valkey(settings)),
        )
        return
    if arguments.refresh_faint:
        counts = refresh_faint(settings, index.qdrant(settings), index.valkey(settings), arguments.refresh_faint)
        logger.info("refreshed faint artworks: %s", counts)
        return
    started = time.monotonic()
    counts = run(settings, arguments.limit, arguments.rebuild, arguments.rebuild_vocabulary)
    logger.info("finished %s in %.0f s", counts, time.monotonic() - started)


if __name__ == "__main__":
    main()
