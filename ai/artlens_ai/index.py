"""Where each fingerprint is kept: vectors in Qdrant, pHash buckets in Valkey, keypoints on disk."""

import warnings
from pathlib import Path
from typing import NamedTuple

import numpy as np
import redis
from qdrant_client import QdrantClient, models

from artlens_ai.embedding import DIM as EMBEDDING_DIM
from artlens_ai.embedding import MODEL_SHA256 as EMBEDDING_SHA256
from artlens_ai.fingerprint import (
    PALETTE_DIM,
    PHASH_SIZE,
    SKELETON_DIM,
    Fingerprint,
    hamming,
    lowres_keypoints,
)
from artlens_ai.settings import Settings

COLLECTION = "artworks"
SKELETON = "skeleton"
PALETTE = "palette"
# Visual words live in their own collection: one sparse vector per artwork.
WORDS_COLLECTION = "artwork_words"
# Words of each artwork's small (low-resolution) reference, for poor-camera photos.
LOWRES_WORDS_COLLECTION = "artwork_words_lowres"
WORDS = "words"
# One ArtLens-1 vector per artwork (embedding.py), for the shortlist. Named after the model file, so
# vectors from different models never mix: a new model (or a rollback) gets its own collection,
# and search ignores it until build_index has filled it.
EMBEDDINGS_COLLECTION = f"artwork_embeddings_{EMBEDDING_SHA256[:12]}"
# ArtLens-1 vectors of each artwork's crops (crops.py), many points per artwork, for zoomed and
# partial photos (#268). Named after the model like EMBEDDINGS_COLLECTION.
CROPS_COLLECTION = f"artwork_crops_{EMBEDDING_SHA256[:12]}"
WORDS_BATCH = 256
# Whole artworks looked up by their words in one request. Each has thousands of words, so a big batch
# can pass the client's 30 s timeout on a busy machine.
SIMILAR_BATCH = 16
# pHash is split into 4 bands of 16 bits. Two near-identical images share at least one band,
# so a lookup is a few set reads instead of a scan over every artwork.
PHASH_BANDS = 4
BAND_BITS = PHASH_SIZE * PHASH_SIZE // PHASH_BANDS
MAX_PHASH_DISTANCE = 6
# Prefix for every pHash key in Valkey. Tests use their own, so they never touch real data.
PHASH_PREFIX = "phash"


def qdrant(settings: Settings) -> QdrantClient:
    # The warning is about sending an API key over plain HTTP; this only ever talks to localhost.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Api key is used with an insecure connection")
        return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key.get_secret_value(), timeout=30)


def valkey(settings: Settings, username: str | None = None, password: str | None = None) -> redis.Redis:
    """A Valkey client: the admin `default` user, or the given user (the API passes its own)."""
    return redis.Redis(
        host=settings.valkey_host,
        port=settings.valkey_port,
        username=username,
        password=password if password is not None else settings.valkey_password.get_secret_value(),
        socket_timeout=5,
    )


def point_id(artwork_id: str) -> str:
    """A stable UUID per artwork, so re-indexing replaces the point instead of adding one."""
    import uuid

    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"artlens:{artwork_id}"))


def crop_point_id(artwork_id: str, crop: int) -> str:
    """A stable UUID per artwork crop, so re-indexing replaces each crop's point."""
    import uuid

    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"artlens:{artwork_id}#crop{crop}"))


def ensure_collection(client: QdrantClient) -> bool:
    """Create the collection if it is missing. Returns True if it was created now."""
    if client.collection_exists(COLLECTION):
        return False
    client.create_collection(
        COLLECTION,
        vectors_config={
            SKELETON: models.VectorParams(size=SKELETON_DIM, distance=models.Distance.COSINE),
            PALETTE: models.VectorParams(size=PALETTE_DIM, distance=models.Distance.COSINE),
        },
    )
    return True


def bands(phash: int) -> list[str]:
    mask = (1 << BAND_BITS) - 1
    return [f"{PHASH_PREFIX}:{band}:{(phash >> (band * BAND_BITS)) & mask}" for band in range(PHASH_BANDS)]


def phash_values_key() -> str:
    return f"{PHASH_PREFIX}:value"


def keypoint_path(settings: Settings, artwork_id: str) -> "object":
    source, _, source_id = artwork_id.partition(":")
    return settings.data_dir / "keypoints" / source / f"{source_id}.npz"


def lowres_keypoint_path(settings: Settings, artwork_id: str) -> Path:
    source, _, source_id = artwork_id.partition(":")
    return settings.data_dir / "keypoints-lowres" / source / f"{source_id}.npz"


def store(
    client: QdrantClient,
    cache: redis.Redis,
    settings: Settings,
    artwork_id: str,
    print_: Fingerprint,
) -> None:
    """Save every signal for one artwork."""
    client.upsert(
        COLLECTION,
        points=[
            models.PointStruct(
                id=point_id(artwork_id),
                vector={SKELETON: print_.skeleton.tolist(), PALETTE: print_.palette.tolist()},
                payload={"artwork_id": artwork_id, "phash": str(print_.phash), "size": list(print_.size)},
            )
        ],
        wait=True,
    )
    _store_phashes(cache, {artwork_id: print_.phash})
    path = keypoint_path(settings, artwork_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_keypoints(path, print_.keypoints, print_.descriptors, print_.size)


def _store_phashes(cache: redis.Redis, phashes: dict[str, int]) -> None:
    pipeline = cache.pipeline()
    for artwork_id, phash in phashes.items():
        for key in bands(phash):
            pipeline.sadd(key, artwork_id)
        pipeline.hset(phash_values_key(), artwork_id, str(phash))
    pipeline.execute()


def refill_phashes(client: QdrantClient, cache: redis.Redis) -> int:
    """Put every indexed artwork's pHash back into Valkey from Qdrant, which holds a copy.

    Backups hold Postgres and Qdrant, not Valkey, and `build_index` skips artworks already indexed,
    so after a restore on a new machine the fast lookup would stay empty. Safe to repeat.
    """
    refilled = 0
    offset = None
    while True:
        points, offset = client.scroll(COLLECTION, limit=1000, offset=offset, with_payload=True, with_vectors=False)
        _store_phashes(cache, {point.payload["artwork_id"]: int(point.payload["phash"]) for point in points})
        refilled += len(points)
        if offset is None:
            return refilled


def remove(client: QdrantClient, cache: redis.Redis, settings: Settings, artwork_id: str) -> None:
    """Take one artwork out of every store. Safe to repeat, and for an artwork never indexed."""
    for collection in (COLLECTION, WORDS_COLLECTION, LOWRES_WORDS_COLLECTION, EMBEDDINGS_COLLECTION):
        if client.collection_exists(collection):
            client.delete(collection, points_selector=models.PointIdsList(points=[point_id(artwork_id)]), wait=True)
    if client.collection_exists(CROPS_COLLECTION):
        client.delete(CROPS_COLLECTION, points_selector=_of_artwork(artwork_id), wait=True)
    stored = cache.hget(phash_values_key(), artwork_id)
    pipeline = cache.pipeline()
    if stored is not None:
        for key in bands(int(stored)):
            pipeline.srem(key, artwork_id)
    pipeline.hdel(phash_values_key(), artwork_id)
    pipeline.execute()
    keypoint_path(settings, artwork_id).unlink(missing_ok=True)
    lowres_keypoint_path(settings, artwork_id).unlink(missing_ok=True)


def save_keypoints(path: Path, points: np.ndarray, descriptors: np.ndarray, size: tuple[int, int]) -> None:
    """Uncompressed: SIFT descriptors barely compress (2.3 -> 2.6 GB for 10,046 artworks), and an
    uncompressed file loads in about half the time, which matters when 200 are read per scan."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.stem + ".part.npz")
    np.savez(partial, points=points, descriptors=descriptors, size=np.array(size))
    partial.replace(path)


def uncompress_keypoints(settings: Settings) -> int:
    """Rewrite older compressed keypoint files uncompressed. Safe to stop and re-run."""
    rewritten = 0
    for path in sorted((settings.data_dir / "keypoints").rglob("*.npz")):
        if path.name.endswith(".part.npz"):
            continue
        with np.load(path) as data:
            compressed = any(info.compress_type != 0 for info in data.zip.infolist())
            if not compressed:
                continue
            points, descriptors, size = data["points"], data["descriptors"], data["size"]
        save_keypoints(path, points, descriptors, (int(size[0]), int(size[1])))
        rewritten += 1
    return rewritten


class Keypoints(NamedTuple):
    points: np.ndarray
    descriptors: np.ndarray
    # (width, height) of the image the keypoints were taken from, after normalising.
    size: tuple[int, int]


def load_keypoints(settings: Settings, artwork_id: str) -> Keypoints | None:
    return _load(keypoint_path(settings, artwork_id))


def load_lowres_keypoints(settings: Settings, artwork_id: str) -> Keypoints | None:
    return _load(lowres_keypoint_path(settings, artwork_id))


def _load(path: Path) -> Keypoints | None:
    if not path.exists():
        return None
    with np.load(path) as data:
        width, height = (int(value) for value in data["size"])
        return Keypoints(data["points"], data["descriptors"], (width, height))


def phash_lookup(cache: redis.Redis, phash: int, max_distance: int = MAX_PHASH_DISTANCE) -> list[str]:
    """Artwork ids whose pHash is within `max_distance` bits. Empty for an ordinary photo."""
    candidates: set[bytes] = set()
    for key in bands(phash):
        candidates |= cache.smembers(key)
    if not candidates:
        return []
    ids = [candidate.decode() for candidate in candidates]
    stored = cache.hmget(phash_values_key(), ids)
    near = [
        (hamming(phash, int(value)), artwork_id)
        for artwork_id, value in zip(ids, stored, strict=True)
        if value is not None and hamming(phash, int(value)) <= max_distance
    ]
    return [artwork_id for _, artwork_id in sorted(near)]


def search_vectors(client: QdrantClient, print_: Fingerprint, limit: int) -> list[tuple[str, float, float]]:
    """Shortlist by skeleton, then score each hit on palette too.

    Returns (artwork_id, skeleton score, palette score). Both scores are cosine
    similarities, so higher is closer.
    """
    hits = client.query_points(COLLECTION, query=print_.skeleton.tolist(), using=SKELETON, limit=limit).points
    if not hits:
        return []
    ids = [hit.payload["artwork_id"] for hit in hits]
    palettes = client.query_points(
        COLLECTION,
        query=print_.palette.tolist(),
        using=PALETTE,
        limit=limit,
        query_filter=models.Filter(must=[models.FieldCondition(key="artwork_id", match=models.MatchAny(any=ids))]),
    ).points
    palette_scores = {hit.payload["artwork_id"]: hit.score for hit in palettes}
    return [(hit.payload["artwork_id"], hit.score, palette_scores.get(hit.payload["artwork_id"], 0.0)) for hit in hits]


def indexed_ids(client: QdrantClient, collection: str | None = None) -> set[str]:
    """Artwork ids already in a collection, so a rebuild can resume."""
    collection = collection or COLLECTION
    if not client.collection_exists(collection):
        return set()
    found: set[str] = set()
    offset = None
    while True:
        points, offset = client.scroll(collection, limit=1000, offset=offset, with_payload=True, with_vectors=False)
        found |= {point.payload["artwork_id"] for point in points}
        if offset is None:
            return found


def ensure_words_collection(client: QdrantClient, recreate: bool = False, collection: str | None = None) -> bool:
    """Create a visual-words collection (the main one by default). Returns True if it was created now.

    `recreate` empties it first, which a new vocabulary needs: word ids from an old
    vocabulary mean nothing under a new one.
    """
    collection = collection or WORDS_COLLECTION
    if recreate and client.collection_exists(collection):
        client.delete_collection(collection)
    if client.collection_exists(collection):
        return False
    client.create_collection(
        collection,
        vectors_config={},
        sparse_vectors_config={WORDS: models.SparseVectorParams()},
    )
    return True


def store_words(
    client: QdrantClient, items: list[tuple[str, np.ndarray, np.ndarray]], collection: str | None = None
) -> None:
    """Save (artwork_id, word indices, weights) for several artworks at once."""
    for start in range(0, len(items), WORDS_BATCH):
        client.upsert(
            collection or WORDS_COLLECTION,
            points=[
                models.PointStruct(
                    id=point_id(artwork_id),
                    vector={WORDS: models.SparseVector(indices=indices.tolist(), values=values.tolist())},
                    payload={"artwork_id": artwork_id},
                )
                for artwork_id, indices, values in items[start : start + WORDS_BATCH]
            ],
            wait=True,
        )


def search_words(
    client: QdrantClient, indices: np.ndarray, values: np.ndarray, limit: int, collection: str | None = None
) -> list[tuple[str, float]]:
    """Artworks sharing the most weighted words with the query, best first."""
    if len(indices) == 0:
        return []
    hits = client.query_points(
        collection or WORDS_COLLECTION,
        query=models.SparseVector(indices=indices.tolist(), values=values.tolist()),
        using=WORDS,
        limit=limit,
    ).points
    return [(hit.payload["artwork_id"], hit.score) for hit in hits]


def similar_by_words(client: QdrantClient, artwork_ids: list[str], limit: int) -> dict[str, list[str]]:
    """For each stored artwork, the other artworks sharing the most weighted words with it, best first."""
    found: dict[str, list[str]] = {}
    for start in range(0, len(artwork_ids), SIMILAR_BATCH):
        batch = artwork_ids[start : start + SIMILAR_BATCH]
        # Asked by stored point, so Qdrant leaves the artwork itself out of its own answer.
        answers = client.query_batch_points(
            WORDS_COLLECTION,
            requests=[
                models.QueryRequest(query=point_id(artwork_id), using=WORDS, limit=limit, with_payload=True)
                for artwork_id in batch
            ],
        )
        for artwork_id, answer in zip(batch, answers, strict=True):
            found[artwork_id] = [point.payload["artwork_id"] for point in answer.points]
    return found


def ensure_embeddings_collection(client: QdrantClient, recreate: bool = False) -> bool:
    """Create the ArtLens-1 collection. Returns True if it was created now.

    `recreate` empties it first, which a new model needs: its vectors are not comparable with an old one's.
    """
    if recreate and client.collection_exists(EMBEDDINGS_COLLECTION):
        client.delete_collection(EMBEDDINGS_COLLECTION)
    if client.collection_exists(EMBEDDINGS_COLLECTION):
        return False
    client.create_collection(
        EMBEDDINGS_COLLECTION, vectors_config=models.VectorParams(size=EMBEDDING_DIM, distance=models.Distance.COSINE)
    )
    return True


def store_embeddings(client: QdrantClient, items: list[tuple[str, np.ndarray]]) -> None:
    """Save (artwork_id, ArtLens-1 vector) for several artworks at once."""
    for start in range(0, len(items), WORDS_BATCH):
        client.upsert(
            EMBEDDINGS_COLLECTION,
            points=[
                models.PointStruct(id=point_id(artwork_id), vector=vector.tolist(), payload={"artwork_id": artwork_id})
                for artwork_id, vector in items[start : start + WORDS_BATCH]
            ],
            wait=True,
        )


def search_embeddings(client: QdrantClient, vector: np.ndarray, limit: int) -> list[tuple[str, float]]:
    """Artworks whose ArtLens-1 vector is closest to the query's, best first."""
    hits = client.query_points(EMBEDDINGS_COLLECTION, query=vector.tolist(), limit=limit).points
    return [(hit.payload["artwork_id"], hit.score) for hit in hits]


def _of_artwork(artwork_id: str) -> models.FilterSelector:
    return models.FilterSelector(
        filter=models.Filter(must=[models.FieldCondition(key="artwork_id", match=models.MatchValue(value=artwork_id))])
    )


def ensure_crops_collection(client: QdrantClient, recreate: bool = False) -> bool:
    """Create the crop-vector collection, with an index on artwork_id for grouping. True if created now."""
    if recreate and client.collection_exists(CROPS_COLLECTION):
        client.delete_collection(CROPS_COLLECTION)
    if client.collection_exists(CROPS_COLLECTION):
        return False
    client.create_collection(
        CROPS_COLLECTION, vectors_config=models.VectorParams(size=EMBEDDING_DIM, distance=models.Distance.COSINE)
    )
    client.create_payload_index(CROPS_COLLECTION, "artwork_id", models.PayloadSchemaType.KEYWORD, wait=True)
    return True


def store_crops(client: QdrantClient, items: list[tuple[str, list[np.ndarray]]]) -> None:
    """Save every crop vector of several artworks; an artwork's crops replace its earlier ones.

    Each upsert holds whole artworks only, so an interrupted build never leaves an artwork with
    some of its crops: build_index treats an artwork with any crop as done.
    """
    batch: list[models.PointStruct] = []
    for artwork_id, vectors in items:
        points = [
            models.PointStruct(
                id=crop_point_id(artwork_id, crop),
                vector=vector.tolist(),
                payload={"artwork_id": artwork_id, "crop": crop},
            )
            for crop, vector in enumerate(vectors)
        ]
        if batch and len(batch) + len(points) > WORDS_BATCH:
            client.upsert(CROPS_COLLECTION, points=batch, wait=True)
            batch = []
        batch.extend(points)
    if batch:
        client.upsert(CROPS_COLLECTION, points=batch, wait=True)


def remove_crops(client: QdrantClient, artwork_id: str) -> None:
    """Delete one artwork's crop vectors, if any."""
    if client.collection_exists(CROPS_COLLECTION):
        client.delete(CROPS_COLLECTION, points_selector=_of_artwork(artwork_id), wait=True)


def search_crops(client: QdrantClient, vector: np.ndarray, limit: int) -> list[tuple[str, float]]:
    """Artworks whose closest crop is nearest the query, best first: one entry per artwork."""
    groups = client.query_points_groups(
        CROPS_COLLECTION, query=vector.tolist(), group_by="artwork_id", limit=limit, group_size=1
    ).groups
    return [(str(group.id), group.hits[0].score) for group in groups if group.hits]


def store_lowres(settings: Settings, artwork_id: str, image: np.ndarray) -> np.ndarray:
    """Save the artwork's small reference keypoints. Returns its descriptors, for its words."""
    points, descriptors, size = lowres_keypoints(image)
    save_keypoints(lowres_keypoint_path(settings, artwork_id), points, descriptors, size)
    return descriptors
