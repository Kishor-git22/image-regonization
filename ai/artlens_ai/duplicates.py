"""Find catalog records that show the same artwork, and group them.

    uv run python -m artlens_ai.duplicates

Museums sometimes keep one image under two records, or hold two impressions of the same
print (the Great Wave is at both AIC and the Met). Without grouping, a scan of either one
counts the other as a wrong match, and "pick one of these" shows the same picture twice.

A pair is grouped only when all four hold:
  - their pHashes are close (they share a pHash bucket and differ in at most 18 bits)
  - geometry agrees: at least 40 SIFT inliers
  - the match covers at least 90% of the artwork
  - aligned, the middles of the two pictures look alike (pixel correlation of at least 0.9)

Different artworks that share a mount or frame can reach 40-95 inliers; usually their match
covers 0% of the artwork. But a shared feature that spans the whole frame passes coverage too:
the Met's grey colour-calibration strip, or the identical borders of a pair of screens. Those
sit at the edges, so the middle is compared as well. Both pictures are lightly blurred first,
so a 1-2 px misalignment or a softer photograph does not break a true pair. 17 Nov 2026,
10,046 works, the 48 pairs that pass the first three conditions, with this code: the 2 wrong
ones correlated 0.08 and 0.28 in the middle; 45 near-identical true duplicates 0.99 or more;
the one true pair photographed by two museums 0.967 (0.945 when shifted 2 px).
"""

import itertools
import logging
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import psycopg
import redis

from artlens_ai import index
from artlens_ai.fingerprint import hamming, normalise
from artlens_ai.settings import Settings
from artlens_ai.verify import coverage, verify

logger = logging.getLogger(__name__)

MAX_PHASH_DISTANCE = 18
MIN_INLIERS = 40
MIN_COVERAGE = 0.9
# The middle of the artwork compared pixel by pixel: this share of each side is left out.
EDGE_SHARE = 0.2
MIN_CENTRE_CORRELATION = 0.9
BLUR_SIGMA = 2.0
# Scores this close to the threshold are logged, so a later build shows which pairs were near it.
NEAR_THRESHOLD = (0.8, 0.96)
# A bucket this full means a near-blank or near-uniform image, not a duplicate signal.
MAX_BUCKET = 50


def candidate_pairs(cache: redis.Redis) -> list[tuple[str, str]]:
    """Pairs of artworks whose pHashes share a bucket and are within MAX_PHASH_DISTANCE."""
    stored = {key.decode(): int(value) for key, value in cache.hgetall(index.phash_values_key()).items()}
    buckets: dict[str, list[str]] = defaultdict(list)
    for artwork_id, phash in stored.items():
        for key in index.bands(phash):
            buckets[key].append(artwork_id)
    pairs = set()
    for members in buckets.values():
        if len(members) <= MAX_BUCKET:
            pairs.update(itertools.combinations(sorted(members), 2))
    return sorted(pair for pair in pairs if hamming(stored[pair[0]], stored[pair[1]]) <= MAX_PHASH_DISTANCE)


def is_duplicate(settings: Settings, first: str, second: str, image_paths: dict[str, str]) -> bool:
    """True when the two artworks show the same picture, edge to edge and in the middle."""
    a, b = index.load_keypoints(settings, first), index.load_keypoints(settings, second)
    if a is None or b is None:
        return False
    outcome = verify(a.points, a.descriptors, b.points, b.descriptors, a.size)
    if outcome.inliers < MIN_INLIERS or coverage(outcome.region, b.size) < MIN_COVERAGE:
        return False
    first_image, second_image = _image(settings, image_paths, first), _image(settings, image_paths, second)
    if first_image is None or second_image is None:
        # Without this, a withdrawn or unreadable image would silently dissolve a true group.
        logger.warning("%s / %s match as duplicates but an image is missing; not grouped", first, second)
        return False
    if _grey(first_image).shape[::-1] != a.size or _grey(second_image).shape[::-1] != b.size:
        logger.warning("%s / %s: image and stored keypoints differ in size; re-index them; not grouped", first, second)
        return False
    score = centre_correlation(first_image, second_image, outcome.region)
    if NEAR_THRESHOLD[0] <= score <= NEAR_THRESHOLD[1]:
        logger.info(
            "%s / %s: middle correlation %.3f, near the %.2f threshold", first, second, score, MIN_CENTRE_CORRELATION
        )
    return score >= MIN_CENTRE_CORRELATION


def centre_correlation(first: np.ndarray, second: np.ndarray, region: list[list[float]]) -> float:
    """Pixel correlation over the middle of `second`, with `first` warped onto it.

    `region` is where the corners of `first` land on `second` (at the working size both were
    fingerprinted at). Returns -1 to 1; 0.0 when there is nothing to compare.
    """
    first, second = _soft(_grey(first)), _soft(_grey(second))
    height, width = first.shape
    corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    matrix = cv2.getPerspectiveTransform(corners, np.array(region, np.float32))
    size = (second.shape[1], second.shape[0])
    warped = cv2.warpPerspective(first, matrix, size)
    inside = cv2.warpPerspective(np.full(first.shape, 255, np.uint8), matrix, size) > 0
    rows, columns = second.shape
    middle = np.zeros_like(inside)
    middle[
        int(rows * EDGE_SHARE) : int(rows * (1 - EDGE_SHARE)),
        int(columns * EDGE_SHARE) : int(columns * (1 - EDGE_SHARE)),
    ] = True
    mask = inside & middle
    if mask.sum() < 2:
        return 0.0
    x, y = warped[mask].astype(np.float64), second[mask].astype(np.float64)
    if x.std() == 0 or y.std() == 0:
        # A flat middle (a blank sheet) says nothing either way.
        return 0.0
    return float(np.corrcoef(x, y)[0, 1])


def _grey(image: np.ndarray) -> np.ndarray:
    image = normalise(image)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def _soft(grey: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(grey, (0, 0), BLUR_SIGMA)


def _image(settings: Settings, image_paths: dict[str, str], artwork_id: str) -> np.ndarray | None:
    relative = image_paths.get(artwork_id)
    if relative is None:
        return None
    return cv2.imread(str(Path(settings.data_dir) / relative), cv2.IMREAD_COLOR)


def group(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """Join confirmed pairs into groups. Returns artwork id -> group key (the group's smallest id)."""
    parent: dict[str, str] = {}

    def root(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for first, second in pairs:
        a, b = root(first), root(second)
        if a != b:
            parent[max(a, b)] = min(a, b)
    return {node: root(node) for node in parent}


def save(connection: psycopg.Connection, groups: dict[str, str]) -> None:
    """Replace every stored group with these, in one transaction."""
    members: dict[str, list[str]] = defaultdict(list)
    for artwork_id, key in groups.items():
        members[key].append(artwork_id)
    connection.execute("UPDATE artworks SET duplicate_group = NULL WHERE duplicate_group IS NOT NULL")
    for key, ids in members.items():
        connection.execute("UPDATE artworks SET duplicate_group = %s WHERE id = ANY(%s)", (key, ids))


def find(settings: Settings, cache: redis.Redis, image_paths: dict[str, str] | None = None) -> dict[str, str]:
    """Confirmed duplicate groups. `image_paths` (id -> path) is read from the catalog when not given."""
    if image_paths is None:
        from artlens_ai.db import connect

        with connect(settings) as connection:
            image_paths = dict(
                connection.execute("SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL").fetchall()
            )
    confirmed = [pair for pair in candidate_pairs(cache) if is_duplicate(settings, *pair, image_paths)]
    return group(confirmed)


def summary(groups: dict[str, str]) -> dict[str, int]:
    return {"duplicate_groups": len(set(groups.values())), "duplicate_artworks": len(groups)}


def load_groups(settings: Settings) -> dict[str, str]:
    """Stored groups: artwork id -> group key, for grouped artworks only."""
    from artlens_ai.db import connect

    with connect(settings) as connection:
        rows = connection.execute("SELECT id, duplicate_group FROM artworks WHERE duplicate_group IS NOT NULL")
        return dict(rows.fetchall())


def main() -> None:
    from artlens_ai.db import connect, migrate

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    groups = find(settings, index.valkey(settings))
    with connect(settings) as connection:
        migrate(connection)
        save(connection, groups)
    logger.info("duplicates: %s", summary(groups))


if __name__ == "__main__":
    main()
