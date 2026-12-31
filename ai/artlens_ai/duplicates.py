"""Find catalog records that show the same artwork, or a part of it, and link them.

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

A record can also show a part of another: one folding screen of a pair, say. Those are not put in
one group, because two halves of a pair are different pictures. Each part is linked to its whole
only (#350). Their pHashes are far apart, so the pairs to check come mostly from shared visual words,
and they need 50 inliers. 30 Dec 2026, 10,046 works, the ten nearest of each: 63 true pairs with 64
inliers or more, 14 of them parts; the one wrong pair (two scrolls in the same mount) had 40. Each
of those was among the three nearest of one of its two artworks, so five are looked at.

A part photographed in other colours can share few words with its whole (aic:23480, the right screen
of aic:198899, is not in its 60 nearest), but a museum often gives both the same title. So artworks of
one source with the same title are compared too (all gallery uploads count as one source): 7,433 pairs,
one more true part, none wrong.

A few real parts fail these checks, because the museum photographed them at another angle or in other
colours. Looser limits would link different works, so those parts are listed by hand in CHECKED_PARTS.

Every pair is tried both ways round. The second way always needs 50 inliers, also for close pHashes.
"""

import itertools
import logging
from collections import defaultdict
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import psycopg
import redis
from qdrant_client import QdrantClient

from artlens_ai import index
from artlens_ai.fingerprint import hamming, normalise
from artlens_ai.settings import Settings
from artlens_ai.verify import _pair as ratio_test_pairs
from artlens_ai.verify import coverage, verify

logger = logging.getLogger(__name__)

MAX_PHASH_DISTANCE = 18
MIN_INLIERS = 40
# Pairs whose pHashes are not alike have less to go on, so they need more.
MIN_PART_INLIERS = 50
MIN_COVERAGE = 0.9
# One picture that takes up at least this share of the other is the same picture, not a part of it.
# In the catalogue the parts take up 0.52 at most.
SAME_SHARE = 0.75
# The middle of the artwork compared pixel by pixel: this share of each side is left out.
EDGE_SHARE = 0.2
MIN_CENTRE_CORRELATION = 0.9
BLUR_SIGMA = 2.0
# Scores this close to the threshold are logged, so a later build shows which pairs were near it.
NEAR_THRESHOLD = (0.8, 0.96)
# A bucket this full means a near-blank or near-uniform image, not a duplicate signal.
MAX_BUCKET = 50
# How many of the artworks sharing the most visual words are checked for being a part or a whole.
PART_NEIGHBOURS = 5
# A title shared by more artworks than this ("Dish", "Untitled") says nothing about any two of them.
MAX_SAME_TITLE = 50
# A quick look before the full check: this many details of one artwork are looked up in the other.
# The true pairs found at least 68 of them again; nearly all others find fewer than 35.
QUICK_SAMPLE = 600
MIN_QUICK_MATCHES = 35
# The quick look takes minutes over the whole catalogue, so it says how far it is.
LOG_EVERY = 5000

# Part -> whole, for parts the checks above miss (#556). Each was confirmed by looking at both pictures.
CHECKED_PARTS = {
    "aic:158485": "aic:241452",  # Monkey Trainers and Scenes of Chinese Life, one screen of the pair
    "aic:158486": "aic:241452",
    "aic:30419": "aic:198916",  # Flowers of All Seasons, one screen of the pair
    "aic:30420": "aic:198916",
    "aic:14780": "aic:198874",  # The Tale of Genji, one screen of the pair
    "aic:20198": "aic:198874",
    "aic:156484": "aic:239818",  # Triptych of Calligraphy, the right scroll
    "met:45697": "met:45696",  # Chinese Children at Play, the left painting of the two
}

# How the second artwork relates to the first.
Relation = Literal["same", "part", "whole"]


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


def part_candidates(client: QdrantClient) -> list[tuple[str, str]]:
    """Pairs of artworks that share the most visual words: one may be a part of the other (#350).

    A part and its whole look different overall, so their pHashes are far apart, but every
    small detail of the part is in the whole too.
    """
    artwork_ids = sorted(index.indexed_ids(client, index.WORDS_COLLECTION))
    neighbours = index.similar_by_words(client, artwork_ids, PART_NEIGHBOURS)
    return sorted({tuple(sorted((one, other))) for one, others in neighbours.items() for other in others})


def title_candidates(titles: dict[str, str]) -> list[tuple[str, str]]:
    """Pairs of artworks with the same title from one source (`titles` is artwork id -> title).

    The source is the id's prefix: a museum, or `gallery` for the uploads of all galleries together.
    """
    named: dict[tuple[str, str], list[str]] = defaultdict(list)
    for artwork_id, title in titles.items():
        words = " ".join((title or "").casefold().split())
        if words:
            named[artwork_id.split(":")[0], words].append(artwork_id)
    too_common = sum(len(members) > MAX_SAME_TITLE for members in named.values())
    if too_common:
        logger.info("%d titles are shared by more than %d artworks; not compared", too_common, MAX_SAME_TITLE)
    return sorted(
        pair
        for members in named.values()
        if len(members) <= MAX_SAME_TITLE
        for pair in itertools.combinations(sorted(members), 2)
    )


def shares_details(settings: Settings, first: str, second: str) -> bool:
    """A quick look at whether two artworks have enough in common to be worth the full check."""
    a, b = index.load_keypoints(settings, first), index.load_keypoints(settings, second)
    if a is None or b is None:
        return False
    few, many = sorted((a.descriptors, b.descriptors), key=len)
    if len(few) > QUICK_SAMPLE:
        # Seeded, so the same catalogue always gives the same answer.
        few = few[np.random.default_rng(0).choice(len(few), QUICK_SAMPLE, replace=False)]
    return len(ratio_test_pairs(few, many)[0]) >= MIN_QUICK_MATCHES


def compare(
    settings: Settings, first: str, second: str, image_paths: dict[str, str], alike: bool = True
) -> Relation | None:
    """What `second` is to `first`: the same picture, a part of it, or the whole it is a part of.

    `alike` means their pHashes are close. Tried both ways round, because a whole covers its part
    but a part does not cover its whole.
    """
    share = _covers(settings, first, second, image_paths, MIN_INLIERS if alike else MIN_PART_INLIERS)
    if share is not None:
        return "same" if share >= SAME_SHARE else "part"
    share = _covers(settings, second, first, image_paths, MIN_PART_INLIERS)
    if share is not None:
        return "same" if share >= SAME_SHARE else "whole"
    return None


def _covers(settings: Settings, first: str, second: str, image_paths: dict[str, str], min_inliers: int) -> float | None:
    """The share of `first` that `second` takes up, when `first` shows all of `second`; None when it doesn't.

    All of it means edge to edge, and alike in the middle.
    """
    a, b = index.load_keypoints(settings, first), index.load_keypoints(settings, second)
    if a is None or b is None:
        return None
    outcome = verify(a.points, a.descriptors, b.points, b.descriptors, a.size, b.size)
    if outcome.inliers < min_inliers or coverage(outcome.region, b.size) < MIN_COVERAGE:
        return None
    first_image, second_image = _image(settings, image_paths, first), _image(settings, image_paths, second)
    if first_image is None or second_image is None:
        # Without this, a withdrawn or unreadable image would silently dissolve a true group.
        logger.warning("%s / %s match as duplicates but an image is missing; not grouped", first, second)
        return None
    if _grey(first_image).shape[::-1] != a.size or _grey(second_image).shape[::-1] != b.size:
        logger.warning("%s / %s: image and stored keypoints differ in size; re-index them; not grouped", first, second)
        return None
    score = centre_correlation(first_image, second_image, outcome.region)
    if NEAR_THRESHOLD[0] <= score <= NEAR_THRESHOLD[1]:
        logger.info(
            "%s / %s: middle correlation %.3f, near the %.2f threshold", first, second, score, MIN_CENTRE_CORRELATION
        )
    if score < MIN_CENTRE_CORRELATION:
        return None
    # `region` is all of `first` drawn on `second`, so it is larger than `second` when that is a part.
    return b.size[0] * b.size[1] / cv2.contourArea(np.array(outcome.region, np.float32))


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


def link_parts(
    pairs: list[tuple[str, str]], groups: dict[str, str], checked: list[tuple[str, str]] | None = None
) -> dict[str, str]:
    """Artwork id -> the work it is a part of, from (part, whole) pairs.

    A work is named by its duplicate group, or by its id when it has none, so every record of a part
    is linked to every record of its whole. A part is linked to one whole: the one in
    `checked` (confirmed by a person), or else the first in the sorted pairs.
    """
    wholes: dict[str, str] = {}
    for part, whole in [*(checked or []), *sorted(pairs)]:
        work, whole_work = groups.get(part, part), groups.get(whole, whole)
        if work != whole_work and wholes.setdefault(work, whole_work) != whole_work:
            logger.warning("%s is a part of %s and of %s; linked to the first only", work, wholes[work], whole_work)
    parts = {artwork_id: wholes[key] for artwork_id, key in groups.items() if key in wholes}
    return parts | {work: whole for work, whole in wholes.items() if work not in groups}


def same_work(one: str | None, other: str | None, groups: dict[str, str], parts: dict[str, str]) -> bool:
    """True when two records are the same artwork, or one is a part of the other.

    Two parts of one whole are different: the left screen of a pair is not the right one.
    """
    if one is None or other is None:
        return False
    first, second = groups.get(one, one), groups.get(other, other)
    return first == second or parts.get(one) == second or parts.get(other) == first


def families(groups: dict[str, str], parts: dict[str, str]) -> dict[str, str]:
    """Groups that also join every part with its whole, for training: none may be taught as unlike another."""
    return group([*groups.items(), *parts.items()])


def save(connection: psycopg.Connection, groups: dict[str, str], parts: dict[str, str]) -> None:
    """Replace every stored group and part link with these, in one transaction."""
    connection.execute(
        "UPDATE artworks SET duplicate_group = NULL, part_of = NULL "
        "WHERE duplicate_group IS NOT NULL OR part_of IS NOT NULL"
    )
    for key, ids in _members(groups).items():
        connection.execute("UPDATE artworks SET duplicate_group = %s WHERE id = ANY(%s)", (key, ids))
    for whole, ids in _members(parts).items():
        connection.execute("UPDATE artworks SET part_of = %s WHERE id = ANY(%s)", (whole, ids))


def _members(keys: dict[str, str]) -> dict[str, list[str]]:
    members: dict[str, list[str]] = defaultdict(list)
    for artwork_id, key in keys.items():
        members[key].append(artwork_id)
    return members


def find(
    settings: Settings,
    cache: redis.Redis,
    client: QdrantClient,
    image_paths: dict[str, str] | None = None,
    titles: dict[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Confirmed duplicate groups, and the parts linked to their wholes.

    `image_paths` (id -> path) and `titles` (id -> title) are read from the catalog when not given.
    """
    if image_paths is None or titles is None:
        from artlens_ai.db import connect

        with connect(settings) as connection:
            rows = connection.execute(
                "SELECT id, image_path, title FROM artworks WHERE image_path IS NOT NULL"
            ).fetchall()
        image_paths = {row[0]: row[1] for row in rows} if image_paths is None else image_paths
        titles = {row[0]: row[2] for row in rows} if titles is None else titles
    alike = candidate_pairs(cache)
    others = sorted({*part_candidates(client), *title_candidates(titles)} - set(alike))
    suggested = []
    for number, pair in enumerate(others, 1):
        if shares_details(settings, *pair):
            suggested.append(pair)
        if number % LOG_EVERY == 0:
            logger.info("quick look at %d of %d pairs", number, len(others))
    logger.info(
        "checking %d alike pairs, and %d of %d by shared words or title", len(alike), len(suggested), len(others)
    )
    same, parts = [], []
    for pairs, are_alike in ((alike, True), (suggested, False)):
        for first, second in pairs:
            relation = compare(settings, first, second, image_paths, are_alike)
            if relation == "same":
                same.append((first, second))
            elif relation == "part":
                parts.append((second, first))
            elif relation == "whole":
                parts.append((first, second))
    # Only when both have a picture: a withdrawn or never-loaded record gets no link.
    checked = [(part, whole) for part, whole in CHECKED_PARTS.items() if part in image_paths and whole in image_paths]
    groups = group(same)
    return groups, link_parts(parts, groups, checked)


def summary(groups: dict[str, str], parts: dict[str, str]) -> dict[str, int]:
    return {
        "duplicate_groups": len(set(groups.values())),
        "duplicate_artworks": len(groups),
        "part_artworks": len(parts),
    }


def load_links(settings: Settings) -> tuple[dict[str, str], dict[str, str]]:
    """Stored groups (artwork id -> group key) and part links (artwork id -> the whole's key)."""
    from artlens_ai.db import connect

    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, duplicate_group, part_of FROM artworks WHERE duplicate_group IS NOT NULL OR part_of IS NOT NULL"
        ).fetchall()
    return {row[0]: row[1] for row in rows if row[1]}, {row[0]: row[2] for row in rows if row[2]}


def main() -> None:
    from artlens_ai.db import connect, migrate

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    groups, parts = find(settings, index.valkey(settings), index.qdrant(settings))
    with connect(settings) as connection:
        migrate(connection)
        save(connection, groups, parts)
    logger.info("duplicates: %s", summary(groups, parts))


if __name__ == "__main__":
    main()
