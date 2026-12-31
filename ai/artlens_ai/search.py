"""Decide which artwork a photo shows, or admit that we do not know.

Order matters. pHash answers an exact digital copy in milliseconds. Otherwise visual
words shortlist, and keypoint geometry decides. A wrong "match" costs more trust than an
honest "not sure", so the thresholds are strict.

Visual words replaced the skeleton vector as the shortlist because a zoomed or cropped
photo shares local patches with the artwork but not its overall layout. On the same 280
synthetic queries: zoomed 1% -> 32%, partial 22% -> 60%, angled 72% -> 98%, no false
matches. The skeleton path remains as a fallback until a vocabulary has been built.

Real photos show more than the artwork: a wall, a frame, a keyboard. Those keypoints can
outvote the artwork's own, so it never reaches the shortlist even though geometry would
prove it (first iPhone scan: 98 inliers, not in the top 50; cropped to the drawing: 1st,
188 inliers). So centre crops of the photo, where people aim, shortlist too.

With the ArtLens-1 model (embedding.py) the shortlist is much shorter: the visual words' top
EMBEDDING_TOP plus ArtLens-1's top EMBEDDING_TOP, instead of 200 by words alone (#238). Up to
EMBEDDING_TOP more artworks that only one of their crops (crops.py) found are added after
ArtLens-1's whole-image top, so a zoomed photo can find the artwork from the part it shows (#268).
"""

import logging
import time
from dataclasses import dataclass, field, replace
from typing import Literal

import cv2
import numpy as np
import redis
from qdrant_client import QdrantClient

from artlens_ai import crops, embedding, index, photo, timing, vocabulary
from artlens_ai.fingerprint import (
    LOWRES_KEYPOINTS,
    LOWRES_SIDE,
    QUERY_KEYPOINTS,
    Fingerprint,
    decode,
    fingerprint,
    keypoints,
    normalise,
)
from artlens_ai.settings import Settings
from artlens_ai.verify import Verification, coverage, verify
from artlens_ai.verify import _pair as ratio_test_pairs

logger = logging.getLogger(__name__)

# Candidates checked on the first search. 15 Nov 2026, 10,046 artworks: of 94 zoomed close-ups
# still missed at 50, 40 could be proven with today's stored points; their artwork simply ranked
# lower. On 1,976 photos, 200 with the first pass below gave +25 definite matches (zoomed 55.5% ->
# 64.5%, partial 84% -> 89.5%), none lost, 0 wrong on 576 unknown artworks, and p95 1.54 s against
# 1.72 s for 50 without it, timed side by side. Was 50.
SHORTLIST = 200
VERIFY_TOP = 200
# The even-light retry checks fewer: it only rescues dim photos, and repeating 200 doubled the
# cost of every miss.
RETRY_VERIFY_TOP = 50
# A cheap first pass before the full proof: ratio-test matches for every PREFILTER_STEP-th photo
# point. Full matching is ~7 ms per candidate and most candidates are wrong; this costs ~2 ms and
# drops ~90% of wrong candidates. Every right artwork provable at rank 51-200 had 8 or more (of 22).
# It cost 4 weak "did you mean" answers (13-14 inliers, poor camera) in the 1,976-photo test.
PREFILTER_STEP = 4
PREFILTER_MATCHES = 5
# The low-resolution pass, for poor-camera photos (see fingerprint.LOWRES_SIDE). It runs only
# when the photo gave fewer than LOWRES_GATE_POINTS SIFT points and neither normal search
# matched: 33 of the 36 photos it rescued had fewer, against about 12% of unknown artworks, so
# it adds no time to most scans. 33 of 36 ranked in the top 50 of the small references.
# Wrong candidates on 576 unknown artworks covered 0% of the artwork; right ones 96-100%, so a
# match here needs half the artwork in view. 15 Nov 2026, 1,976 photos: poor camera 71% -> 82%
# (+30 definite matches), none lost, 0 wrong on unknown artworks, p95 unchanged side by side.
LOWRES_GATE_POINTS = 250
LOWRES_VERIFY_TOP = 50
LOWRES_MIN_COVERAGE = 0.5
# Centre crops searched alongside the whole photo (share of each side kept), and how many of
# each crop's best candidates join the geometry check. On the first real iPhone scan the
# artwork ranked 9th in the 50% crop and was absent from every larger one, so 10 per crop.
CENTRE_CROPS = (0.7, 0.5)
CROP_VERIFY = 10
# 15 Nov 2026, 10,046 artworks, after the museum-captioned images were withdrawn: on 576
# artworks we do not hold, the highest score for a wrong artwork was 14 inliers (it had been
# 25-27, all from the shared caption). 30 keeps a margin of 16 above that and turns many
# "did you mean" answers for partial and poor-camera photos into definite ones. Was 40.
# Re-tune as the index grows: the two distributions move closer together with more artworks.
MATCH_INLIERS = 30
# Inliers from which a match counts as strong (see the confidence values below).
STRONG_INLIERS = 80
# The confidence a scan reports: how often answers like it were right when measured (#381), as the
# lower end of the two-sided 95% interval (Clopper-Pearson), rounded down. 30 Dec 2026, eval.py seed
# 101, generated photos: 1,050 of artworks we hold and 250 of ones we do not. Every first artwork was
# right, and nothing was offered for an unknown one. Real photos may do worse. Checked on
# new photos, seed 202, 1,400 and 200: 1,119 of 1,119, 143 of 143, and 47 of 48 (the one was an
# artwork we do not hold, 25 inliers). eval.py prints this table again, so re-check it when the
# matching changes.
STRONG_CONFIDENCE = 0.99  # fast path or 80+ inliers: 852 of 852, at least 99.5%
MATCH_CONFIDENCE = 0.95  # 30-79 inliers: 87 of 87, at least 95.8%
CANDIDATE_CONFIDENCE = 0.90  # the first "not sure" choice: 37 of 37, at least 90.5%
# Candidates are offered as a question, not an answer, so this stays low: surfacing the
# right artwork for the user to pick matters more here than the odd wrong suggestion.
CANDIDATE_INLIERS = 12
# A candidate must also cover at least this share of the artwork. On 400 queries at 10 088
# works, the tightest right match (a zoom) covered 10.5%, and the one genuine wrong match
# covered 0%: two different works sharing a mount. 2% leaves a 5x margin below real zooms.
MIN_COVERAGE = 0.02
# The matching points must also span at least this share of the picture's area, in the photo or on the
# artwork (#564): a collector's stamp or a museum's scale bar is on many pictures, and it alone can
# match with up to 107 inliers. 31 Dec 2026, 10,046 artworks:
# - The 46,666 pairs of catalogue artworks with the most similar details: 82 pairs of different
#   artworks passed as a match on shared details alone. This limit stops 44 of them, and 174 of the
#   279 that would at least be suggested. A clear photo of one of the other 38 can still name its
#   partner: near-twins, and marks or printed parts that span more.
# - The fast path does not look at details, so this limit does not apply to it.
# - Right matches (700 generated photos, seed 505, measured without a limit): the smallest that was
#   accepted spanned 1.8%, the smallest with 30+ inliers 2.4%. Closer close-ups and artworks further
#   away than those photos show are not measured.
# - Every artwork's own details span at least 1.4% (`met:55299`; the next one 3.7%), so each one can
#   still match a full view of itself.
MIN_SPREAD = 0.01
# Stop checking the shortlist once a candidate is this sure (#219): most of a matched scan's time
# went on proving the other ~200 candidates wrong. It equals STRONG_INLIERS, so the
# shown confidence is already the highest. The first sure candidate wins: a later one with more inliers
# is not checked, so the artwork, region and area can differ from a full check. In practice that
# later one is another record of the same picture. 6 Dec 2026:
# - 600 photos (seed 11), wrong candidates with MIN_COVERAGE: at most 11 inliers on unknown
#   artworks, 19 on known ones, apart from other records of the same picture.
# - 400 photos (seed 7, half unknown): 0 results changed; p50 1129 -> 944 ms, p95 unchanged.
# - 616 photos of the 88 artworks with duplicate records: the record changed on 129, all within
#   the same duplicate group but one, where the stop picked the right artwork and a full check a
#   wrong one; right matches 492 -> 493.
SURE_INLIERS = STRONG_INLIERS
# The least evidence for showing a nearest artwork on a no-match: the fewest matches a
# homography can be built from. Weaker than this is noise, and no artwork is better than a
# random one. 23 Nov 2026, 1,976 photos: 16 of 714 no-matches got a nearest (2%); 12 of 574
# artworks we do not hold (all different works, 8-10 inliers) and 4 of 140 we hold (2 right,
# at 8 and 10). Right and wrong nearest artworks score alike, so a higher floor only hides both.
NEAREST_MIN_INLIERS = 8
MAX_CANDIDATES = 3
SKELETON_WEIGHT = 0.85
# Lightness percentiles mapped to black and white when evening out a poor photo's light.
LIGHT_PERCENTILES = (1, 99)
MIN_LIGHT_RANGE = 8
# A catalogue artwork with fewer SIFT points than this is too faint to prove a match: a pale
# pencil sketch on cream paper gave 50, against up to 3,000 for most artworks (#323). Its
# keypoints are taken with the light evened out instead, as a poor photo's are.
FAINT_KEYPOINTS = 200
PALETTE_WEIGHT = 0.15
# With ArtLens-1 (#238), each of the words and the embedding shortlist this many, so a miss checks
# about 20 candidates instead of 200. 8 Dec 2026, 400 photos per seed (200 of artworks we hold, 200
# we do not), 10,046 artworks, the runs recorded in docs/kpi:
# - seed 41 (held out of training): 176 right, 0 wrong (words alone: 176, 1); misses p50 1071 -> 660
#   ms, p95 1506 -> 848 ms; matched p50 140 ms.
# - seed 29 (not held out): 180 right, 0 wrong (words alone: 174, 0); misses p50 1046 -> 686 ms.
# - 5 lost 1 right match on seed 41 for 40 ms less; 20 gained none. Embedding a photo adds ~43 ms.
EMBEDDING_TOP = 10
# With ArtLens-1, the even-light retry runs only on a photo whose light spans less than this (0 to
# 255, between LIGHT_PERCENTILES); a brighter miss gets the retry's wider words-only shortlist on the
# photo as it is instead. On seeds 41 and 13 every match the light retry rescued was below 150.
LIGHT_GATE = 150
# Confident fast path (#269): when ArtLens-1's closest artwork scores at least FAST_SIMILARITY and
# leads the next different artwork by at least FAST_MARGIN, it answers without words or SIFT.
# Chosen on seed 41 and then checked on six fresh seeds (53, 61, 67, 71, 79, 83; margins.py,
# data/eval/20261214-103547-margins.json): 0 of 601 wrong or unknown views let through (95% bound
# < 0.5%), 704 of 1,200 known views answered. #267's check on seed 53: 0 of 144. The next artwork
# here is any other id: duplicate records count as rivals, so the margin is never larger than the
# one measured and the path is only ever stricter.
FAST_SIMILARITY = 0.80
FAST_MARGIN = 0.15
# The steep-angle try (#377). A photo taken from far to the side squeezes the artwork's width, and
# neither SIFT nor ArtLens-1 recognises it. Keeping the middle 1/STEEP_STRETCH of the photo's width
# and stretching it back to full width undoes most of that. 31 Dec 2026, 10,046 artworks:
# - 1,000 generated photos in hard conditions (seed 303): at 45 to 70 degrees 109 -> 189 of 200
#   matched; the other 800 unchanged. 0 wrong, also on 200 artworks we do not hold. The artwork is in
#   the middle of these photos; real ones may do worse.
# - 1.6 instead of 2.4 found fewer (50 against 59 of 71 missed photos), and
#   stretching upwards none.
# - It runs only when nothing else was a sure match, and takes 171 ms (p50) and
#   256 ms (p95) on the quiet Mac.
STEEP_STRETCH = 2.4
# ArtLens-1 is used only once this share of indexed artworks has a vector (see _embeddings_ready).
EMBEDDINGS_READY_SHARE = 0.99
READY_CHECK_S = 60.0

Status = Literal["match", "candidates", "no_match"]


@dataclass(frozen=True)
class Candidate:
    artwork_id: str
    inliers: int
    score: float
    region: list[list[float]] | None = None
    coverage: float = 1.0
    # `region` as fractions of the artwork image (0 to 1 across and down), for drawing it.
    area: list[list[float]] | None = None


@dataclass(frozen=True)
class Result:
    status: Status
    confidence: float
    artwork_id: str | None = None
    region: list[list[float]] | None = None
    area: list[list[float]] | None = None
    candidates: list[Candidate] = field(default_factory=list)
    route: str = "vector"
    # Only on "no_match": the closest artwork we found, shown as "it may not be the same".
    nearest: Candidate | None = None


def _confidence(inliers: int) -> float:
    """How often the first artwork was right with this much evidence (see STRONG_CONFIDENCE)."""
    if inliers >= STRONG_INLIERS:
        return STRONG_CONFIDENCE
    return MATCH_CONFIDENCE if inliers >= MATCH_INLIERS else CANDIDATE_CONFIDENCE


def as_fractions(region: list[list[float]] | None, size: tuple[int, int]) -> list[list[float]] | None:
    """Region corners as fractions of the artwork's width and height, rounded to 0.1%."""
    width, height = size
    if region is None or width <= 0 or height <= 0:
        return None
    return [[round(x / width, 3), round(y / height, 3)] for x, y in region]


def _verified(
    settings: Settings, print_: Fingerprint, artwork_ids: list[str], scores: dict[str, float]
) -> list[Candidate]:
    """Run geometry against each candidate, best first, until one is a sure match."""
    checked = []
    sample = print_.descriptors[::PREFILTER_STEP]
    for artwork_id in artwork_ids:
        with timing.stage("load"):
            stored = index.load_keypoints(settings, artwork_id)
        if stored is None:
            logger.warning("no keypoints stored for %s", artwork_id)
            continue
        with timing.stage("prefilter"):
            close = len(ratio_test_pairs(sample, stored.descriptors)[0])
        if close < PREFILTER_MATCHES:
            continue
        with timing.stage("verify"):
            outcome = verify(
                print_.keypoints, print_.descriptors, stored.points, stored.descriptors, print_.size, stored.size
            )
        photo.note_closest(outcome.inliers)
        checked.append(
            Candidate(
                artwork_id=artwork_id,
                inliers=outcome.inliers,
                score=scores.get(artwork_id, 0.0),
                region=outcome.region,
                coverage=_covered(outcome, stored.size),
                area=as_fractions(outcome.region, stored.size),
            )
        )
        if _is_sure(checked[-1]):
            break
    return _best_first(checked)


def _covered(outcome: Verification, size: tuple[int, int]) -> float:
    """The share of the artwork in the photo; 0 when the evidence is only a small mark on it.

    The same collector's stamp or scale bar is on many pictures, and it alone can match well (#564).
    """
    return coverage(outcome.region, size) if outcome.spread >= MIN_SPREAD else 0.0


def _is_sure(candidate: Candidate) -> bool:
    """Sure enough that the rest of the shortlist need not be checked (see SURE_INLIERS)."""
    return candidate.inliers >= SURE_INLIERS and candidate.coverage >= MIN_COVERAGE


def _best_first(checked: list[Candidate]) -> list[Candidate]:
    return sorted(checked, key=lambda candidate: (-candidate.inliers, -candidate.score))


def _decide(checked: list[Candidate], route: str) -> Result:
    # Inliers without a sensible footprint on the artwork are a look-alike, not evidence.
    checked = [candidate for candidate in checked if candidate.coverage >= MIN_COVERAGE]
    if not checked:
        return Result(status="no_match", confidence=0.0, route=route)
    best = checked[0]
    if best.inliers >= MATCH_INLIERS:
        return Result(
            status="match",
            confidence=_confidence(best.inliers),
            artwork_id=best.artwork_id,
            region=best.region,
            area=best.area,
            route=route,
        )
    plausible = [candidate for candidate in checked if candidate.inliers >= CANDIDATE_INLIERS]
    if plausible:
        return Result(
            status="candidates",
            confidence=_confidence(best.inliers),
            candidates=plausible[:MAX_CANDIDATES],
            route=route,
        )
    nearest = best if best.inliers >= NEAREST_MIN_INLIERS else None
    return Result(status="no_match", confidence=0.0, route=route, nearest=nearest)


def even_out_light(image: np.ndarray) -> np.ndarray:
    """Stretch lightness so the darkest 1% is black and the brightest 1% white.

    Poor cameras give dim, flat, washed-out photos; this restores the contrast the matcher
    needs. Colour is left alone, and the image is normalised first so the cost stays small.
    """
    work = normalise(image)
    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    lightness = lab[:, :, 0].astype(np.float32)
    low, high = _light_bounds(lightness)
    if high - low < MIN_LIGHT_RANGE:
        # One even colour (a blank wall): nothing to stretch, and stretching would turn it black.
        return work
    lab[:, :, 0] = np.clip((lightness - low) * 255 / (high - low), 0, 255).astype(np.uint8)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def _light_bounds(lightness: np.ndarray) -> tuple[float, float]:
    low, high = np.percentile(lightness, LIGHT_PERCENTILES)
    return float(low), float(high)


def light_range(image: np.ndarray) -> float:
    """How far the photo's lightness spans, darkest 1% to brightest 1%, on 0-255."""
    lightness = cv2.cvtColor(normalise(image), cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32)
    low, high = _light_bounds(lightness)
    return high - low


def _embeddings_ready(client: QdrantClient) -> bool:
    """Whether (nearly) every indexed artwork has its ArtLens-1 vector. Checked once a minute.

    A partly filled collection (an interrupted build_index, or only gallery uploads embedded so
    far) would cut the shortlist from 200 to 10 for every artwork it lacks, so search waits.
    """
    global _ready_checked_at, _ready
    now = time.monotonic()
    if now - _ready_checked_at < READY_CHECK_S:
        return _ready
    _ready_checked_at = now
    try:
        if not client.collection_exists(index.EMBEDDINGS_COLLECTION):
            stored, total = 0, 1
        else:
            stored = client.count(index.EMBEDDINGS_COLLECTION, exact=True).count
            total = client.count(index.COLLECTION, exact=True).count
    except Exception as exc:  # noqa: BLE001 - an unanswered check must not fail the scan; words still answer
        logger.error("could not count ArtLens-1 vectors (%s), using visual words alone", type(exc).__name__)
        _ready = False
        return _ready
    _ready = total > 0 and stored >= total * EMBEDDINGS_READY_SHARE
    if not _ready:
        logger.warning(
            "ArtLens-1 vectors for %d of %d artworks, so the shortlist uses visual words alone; run build_index",
            stored,
            total,
        )
    return _ready


def _crops_ready(client: QdrantClient) -> bool:
    """Whether (nearly) every indexed artwork has its crop vectors. Checked once a minute.

    Crops of only some artworks would favour those over the rest, so search waits for build_index.
    """
    global _crops_checked_at, _crops_ready_now
    now = time.monotonic()
    if now - _crops_checked_at < READY_CHECK_S:
        return _crops_ready_now
    _crops_checked_at = now
    try:
        if not client.collection_exists(index.CROPS_COLLECTION):
            stored, total = 0, 1
        else:
            stored = client.count(index.CROPS_COLLECTION, exact=True).count
            total = client.count(index.EMBEDDINGS_COLLECTION, exact=True).count * crops.CROP_COUNT
    except Exception as exc:  # noqa: BLE001 - an unanswered check must not fail the scan; the whole image still answers
        logger.error("could not count ArtLens-1 crop vectors (%s), using whole images alone", type(exc).__name__)
        _crops_ready_now = False
        return _crops_ready_now
    _crops_ready_now = total > 0 and stored >= total * EMBEDDINGS_READY_SHARE
    if stored and not _crops_ready_now:
        logger.warning(
            "ArtLens-1 crops of %d of %d artworks: not used until build_index stores the rest",
            stored // crops.CROP_COUNT,
            total // crops.CROP_COUNT,
        )
    return _crops_ready_now


def _with_crop_hits(
    client: QdrantClient, vector: np.ndarray, nearest: list[tuple[str, float]]
) -> list[tuple[str, float]]:
    """The whole-image shortlist, kept whole, plus up to EMBEDDING_TOP artworks only a crop found.

    Crop hits get their own slots: a small crop of a busy artwork can outscore the right
    full view, so pooling both into one top 10 would push the right artwork out.
    """
    global _crops_ready_now
    try:
        found = index.search_crops(client, vector, EMBEDDING_TOP)
    except Exception as exc:  # noqa: BLE001 - a failed crop search must not fail the scan; the whole image still answers
        logger.error("ArtLens-1 crop search failed (%s), using whole images alone", type(exc).__name__)
        _crops_ready_now = False
        return nearest
    seen = {artwork_id for artwork_id, _ in nearest}
    return nearest + [(artwork_id, score) for artwork_id, score in found if artwork_id not in seen]


def _fast_on(settings: Settings) -> bool:
    return settings.fast_path


def _fast(vector: np.ndarray, client: QdrantClient) -> Result | None:
    """ArtLens-1's answer when it is sure enough on its own (FAST_SIMILARITY, FAST_MARGIN), else None."""
    try:
        nearest = index.search_embeddings(client, vector, 2)
    except Exception as exc:  # noqa: BLE001 - the full check still answers
        logger.error("ArtLens-1 fast path failed (%s), using the full check", type(exc).__name__)
        return None
    if len(nearest) < 2:
        return None
    (artwork_id, similarity), (_, rival) = nearest
    sure = similarity >= FAST_SIMILARITY and similarity - rival >= FAST_MARGIN
    logger.info(
        "ArtLens-1 fast path %s: similarity %.3f, margin %.3f",
        "answered" if sure else "passed",
        similarity,
        similarity - rival,
    )
    if not sure:
        return None
    # Passing both gates is as sure as a full SIFT match (0 of 601 let through), so it reports
    # the same confidence rather than the raw similarity.
    return Result(status="match", confidence=STRONG_CONFIDENCE, artwork_id=artwork_id, route="artlens_fast")


def _embedded(image: np.ndarray, settings: Settings, client: QdrantClient) -> np.ndarray | None:
    """The photo's ArtLens-1 vector, or None (visual words alone) when it cannot be used."""
    if not embedding.available(settings) or not _embeddings_ready(client):
        return None
    try:
        with timing.stage("embed"):
            return embedding.embed(settings, image)
    except Exception as exc:  # noqa: BLE001 - a model failure must not fail the scan; words still answer
        logger.error("ArtLens-1 failed on a photo (%s), using visual words alone", type(exc).__name__)
        return None


def search(
    image_bytes: bytes,
    settings: Settings,
    client: QdrantClient,
    cache: redis.Redis,
) -> Result:
    """Identify the artwork in `image_bytes`.

    The photo is tried as it is first. Only if that is not a sure match is it tried again
    with its light evened out, so a good photo is never changed, and a dim, flat or
    washed-out one from a poor camera gets a second chance. The last try is for a photo taken
    from far to the side.
    """
    with timing.stage("decode"):
        image = decode(image_bytes)
    _measure(image_bytes, image)
    # ArtLens-1 first: a sure answer needs no fingerprint, words or SIFT (#269). (Embedding in a
    # thread alongside the fingerprint was slower: the two compete for the same cores, #238.)
    vector = _embedded(image, settings, client)
    if vector is not None and _fast_on(settings):
        with timing.stage("fast"):
            fast = _fast(vector, client)
        if fast is not None:
            return fast
    with timing.stage("fingerprint"):
        print_ = fingerprint(image, QUERY_KEYPOINTS)
    photo.note(points=len(print_.keypoints), closest=0)
    exact = _exact_match(settings, cache, print_, VERIFY_TOP)
    if exact is not None:
        return exact
    first = _search(image, settings, client, cache, VERIFY_TOP, print_, vector, phash_checked=True)
    if first.status == "match":
        return first
    if vector is not None and light_range(image) >= LIGHT_GATE:
        # Well lit: evening out the light would not help, but the retry's wider words-only
        # shortlist still might, so check that many on the photo as it is.
        retry = "wide"
        with timing.stage("wide"):
            second = _search(image, settings, client, cache, RETRY_VERIFY_TOP, print_, phash_checked=True)
    else:
        retry = "light"
        with timing.stage("light"):
            second = _search(even_out_light(image), settings, client, cache, RETRY_VERIFY_TOP, vector=vector)
    if second.status == "match":
        return replace(second, route=f"{second.route}+{retry}")
    if len(print_.keypoints) < LOWRES_GATE_POINTS:
        with timing.stage("lowres"):
            small = _lowres(image, settings, client)
        if small is not None:
            return small
    if vector is not None and _steep_on(settings):
        with timing.stage("steep"):
            straight = _steep(image, settings, client, cache)
        if straight is not None:
            return straight
    if first.status == "no_match" and second.status == "candidates":
        return replace(second, route=f"{second.route}+{retry}")
    if first.status == second.status == "no_match" and _stronger(second.nearest, first.nearest):
        return replace(first, nearest=second.nearest, route=f"{first.route}, nearest from {second.route}+{retry}")
    return first


def _measure(image_bytes: bytes, image: np.ndarray) -> None:
    """Note what the photo is like (#493). Costs nothing when nobody is collecting."""
    if not photo.collecting():
        return
    with timing.stage("measure"):
        height, width = image.shape[:2]
        work = normalise(image)
        photo.note(
            w=width,
            h=height,
            kb=len(image_bytes) / 1024,
            sharp=photo.sharpness(work),
            light=light_range(work),
        )


def _stronger(candidate: Candidate | None, than: Candidate | None) -> bool:
    return candidate is not None and (than is None or candidate.inliers > than.inliers)


def _steep_on(settings: Settings) -> bool:
    return settings.steep_angle


def _stretched(image: np.ndarray) -> np.ndarray:
    """The middle 1/STEEP_STRETCH of the photo's width, stretched back to the full width."""
    height, width = image.shape[:2]
    cut = min(round(width * (1 - 1 / STEEP_STRETCH) / 2), (width - 1) // 2)  # at least one column stays
    return cv2.resize(image[:, cut : width - cut], (width, height), interpolation=cv2.INTER_CUBIC)


def _steep(image: np.ndarray, settings: Settings, client: QdrantClient, cache: redis.Redis) -> Result | None:
    """A sure match for a photo taken from far to the side, or None. Only ever answers "match".

    The match is always proven by geometry on the stretched photo: ArtLens-1's own gates (_fast)
    were never measured on stretched photos, so there it only shortlists. The region is the part
    of the artwork in the photo's middle, so it is narrower than what the photo shows.
    """
    straight = _stretched(image)
    vector = _embedded(straight, settings, client)
    if vector is None:
        return None
    # Not an exact copy of anything, so its pHash is not looked up.
    found = _search(straight, settings, client, cache, RETRY_VERIFY_TOP, vector=vector, phash_checked=True)
    return replace(found, route=f"{found.route}+steep") if found.status == "match" else None


def _lowres(image: np.ndarray, settings: Settings, client: QdrantClient) -> Result | None:
    """A sure match against the small references, or None. Only ever answers "match"."""
    words = _vocabulary(settings)
    if words is None:
        return None
    if not client.collection_exists(index.LOWRES_WORDS_COLLECTION):
        # Code updated but build_index not yet run: answer as before rather than fail the scan.
        global _warned_no_lowres
        if not _warned_no_lowres:
            logger.warning("no small references yet, so poor-camera photos get no second chance; run build_index")
            _warned_no_lowres = True
        return None
    small = normalise(even_out_light(image), LOWRES_SIDE)
    points, descriptors = keypoints(small, LOWRES_KEYPOINTS)
    if len(descriptors) == 0:
        return None
    ranked = index.search_words(
        client, *vocabulary.weights(descriptors, words), LOWRES_VERIFY_TOP, index.LOWRES_WORDS_COLLECTION
    )
    sample = descriptors[::PREFILTER_STEP]
    best: Result | None = None
    for artwork_id, _ in ranked:
        stored = index.load_lowres_keypoints(settings, artwork_id)
        if stored is None or len(ratio_test_pairs(sample, stored.descriptors)[0]) < PREFILTER_MATCHES:
            continue
        outcome = verify(
            points, descriptors, stored.points, stored.descriptors, (small.shape[1], small.shape[0]), stored.size
        )
        photo.note_closest(outcome.inliers)
        if outcome.inliers < MATCH_INLIERS or _covered(outcome, stored.size) < LOWRES_MIN_COVERAGE:
            continue
        if best is None or outcome.inliers > best.candidates[0].inliers:
            best = Result(
                status="match",
                confidence=_confidence(outcome.inliers),
                artwork_id=artwork_id,
                area=as_fractions(outcome.region, stored.size),
                candidates=[Candidate(artwork_id=artwork_id, inliers=outcome.inliers, score=0.0)],
                route="lowres",
            )
    return best


def _search(
    image: np.ndarray,
    settings: Settings,
    client: QdrantClient,
    cache: redis.Redis,
    verify_top: int = VERIFY_TOP,
    print_: Fingerprint | None = None,
    vector: np.ndarray | None = None,
    phash_checked: bool = False,
) -> Result:
    """One pass. With an ArtLens-1 `vector`, the shortlist is words and embedding top EMBEDDING_TOP each."""
    if print_ is None:
        with timing.stage("fingerprint"):
            print_ = fingerprint(image, QUERY_KEYPOINTS)

    if not phash_checked:
        exact = _exact_match(settings, cache, print_, verify_top)
        if exact is not None:
            return exact

    words = _vocabulary(settings)
    if words is not None:
        with timing.stage("words"):
            ranked = index.search_words(
                client,
                *vocabulary.weights(print_.descriptors, words),
                verify_top if vector is None else EMBEDDING_TOP,
            )
        route = "words"
        if vector is not None:
            route = "words+artlens"
            with timing.stage("words"):
                nearest = index.search_embeddings(client, vector, EMBEDDING_TOP)
            if _crops_ready(client) and settings.crop_embeddings:
                with timing.stage("artlens_crops"):
                    nearest = _with_crop_hits(client, vector, nearest)
            ranked = _with_nearest(ranked, nearest)
    else:
        global _warned_no_vocabulary
        if not _warned_no_vocabulary:
            logger.warning("no vocabulary yet, so the shortlist uses skeleton vectors; run build_index")
            _warned_no_vocabulary = True
        hits = index.search_vectors(client, print_, verify_top)
        ranked = sorted(
            (
                (artwork_id, SKELETON_WEIGHT * skeleton + PALETTE_WEIGHT * palette)
                for artwork_id, skeleton, palette in hits
            ),
            key=lambda pair: -pair[1],
        )
        route = "vector"
    whole = _merge([artwork_id for artwork_id, _ in ranked[:verify_top]], [])
    scores = dict(ranked)
    checked = _verified(settings, print_, whole, scores)
    # The centre crops' candidates come after the whole photo's, so a sure match among those
    # would stop the check before reaching them: search the crops only when there is none.
    if words is not None and not any(_is_sure(candidate) for candidate in checked):
        with timing.stage("crops"):
            crop_lists = [
                index.search_words(client, *vocabulary.weights(descriptors, words), CROP_VERIFY)
                for descriptors in _centre_descriptors(image)
            ]
        extra = _merge(whole, crop_lists)[len(whole) :]
        checked = _best_first(checked + _verified(settings, print_, extra, scores))
    return _decide(checked, route=route)


def _exact_match(settings: Settings, cache: redis.Redis, print_: Fingerprint, verify_top: int) -> Result | None:
    """Fast path: a screenshot or a saved copy hashes to the same value as the stored image."""
    with timing.stage("phash"):
        exact = index.phash_lookup(cache, print_.phash)
    if exact:
        result = _decide(_verified(settings, print_, exact[:verify_top], {}), route="phash")
        if result.status == "match":
            return result
    return None


def _centre_descriptors(image: np.ndarray) -> list[np.ndarray]:
    """Keypoint descriptors of each centre crop, enlarged back to the working size."""
    height, width = image.shape[:2]
    found = []
    for share in CENTRE_CROPS:
        crop_height, crop_width = int(height * share), int(width * share)
        top, left = (height - crop_height) // 2, (width - crop_width) // 2
        _, descriptors = keypoints(normalise(image[top : top + crop_height, left : left + crop_width]), QUERY_KEYPOINTS)
        if len(descriptors):
            found.append(descriptors)
    return found


def _with_nearest(words: list[tuple[str, float]], nearest: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """ArtLens-1's nearest first, then the words' best, without repeats; scores stay the words'."""
    scores = dict(words)
    merged = dict.fromkeys([artwork_id for artwork_id, _ in nearest] + [artwork_id for artwork_id, _ in words])
    return [(artwork_id, scores.get(artwork_id, 0.0)) for artwork_id in merged]


def _merge(first: list[str], others: list[list[tuple[str, float]]]) -> list[str]:
    """The whole photo's candidates, then each crop's, in order, without repeats."""
    merged = list(dict.fromkeys(first))
    for ranked in others:
        merged.extend(artwork_id for artwork_id, _ in ranked if artwork_id not in merged)
    return merged


_warned_no_vocabulary = False
_warned_no_lowres = False
_ready_checked_at = -READY_CHECK_S
_ready = False
_crops_checked_at = -READY_CHECK_S
_crops_ready_now = False


def _vocabulary(settings: Settings) -> vocabulary.Vocabulary | None:
    return vocabulary.load(vocabulary.path(settings.data_dir))


def fingerprint_file(path: "object") -> Fingerprint:
    """Fingerprint an image already on disk."""
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"could not read {path}")
    return with_faint_lines_lifted(np.ascontiguousarray(image))


def with_faint_lines_lifted(image: np.ndarray) -> Fingerprint:
    """Fingerprint a catalogue image, lifting faint lines when it has too few keypoints.

    Only the keypoints change, so pHash, skeleton and palette still match an exact copy, and an
    artwork with enough points is stored exactly as before.
    """
    print_ = fingerprint(image)
    if len(print_.keypoints) >= FAINT_KEYPOINTS:
        return print_
    points, descriptors = keypoints(even_out_light(image))
    if len(points) <= len(print_.keypoints):
        return print_
    return replace(print_, keypoints=points, descriptors=descriptors)
