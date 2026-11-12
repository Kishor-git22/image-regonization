"""Find catalog records that show the same artwork, and group them.

    uv run python -m artlens_ai.duplicates

Museums sometimes keep one image under two records, or hold two impressions of the same
print (the Great Wave is at both AIC and the Met). Without grouping, a scan of either one
counts the other as a wrong match, and "pick one of these" shows the same picture twice.

A pair is grouped only when all three hold:
  - their pHashes are close (they share a pHash bucket and differ in at most 18 bits)
  - geometry agrees: at least 40 SIFT inliers
  - the match covers at least 90% of the artwork

Coverage is what makes it safe. Different artworks that share a mount or frame can reach
40-95 inliers, but their match covers 0% of the artwork; true duplicates cover 98-100%.
Measured on 10 088 works: 48 true pairs found, all 12 look-alike pairs rejected.
"""

import itertools
import logging
from collections import defaultdict

import psycopg
import redis

from artlens_ai import index
from artlens_ai.fingerprint import hamming
from artlens_ai.settings import Settings
from artlens_ai.verify import coverage, verify

logger = logging.getLogger(__name__)

MAX_PHASH_DISTANCE = 18
MIN_INLIERS = 40
MIN_COVERAGE = 0.9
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


def is_duplicate(settings: Settings, first: str, second: str) -> bool:
    """True when the two artworks' keypoints show the same picture, edge to edge."""
    a, b = index.load_keypoints(settings, first), index.load_keypoints(settings, second)
    if a is None or b is None:
        return False
    outcome = verify(a.points, a.descriptors, b.points, b.descriptors, a.size)
    return outcome.inliers >= MIN_INLIERS and coverage(outcome.region, b.size) >= MIN_COVERAGE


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


def find(settings: Settings, cache: redis.Redis) -> dict[str, str]:
    confirmed = [pair for pair in candidate_pairs(cache) if is_duplicate(settings, *pair)]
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
