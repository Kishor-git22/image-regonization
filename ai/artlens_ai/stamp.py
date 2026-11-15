"""Spot a museum image that carries the caption "Not for publication".

Some Art Institute images have "Image © The Art Institute of Chicago. Not for publication."
printed along one edge (across the top, or down a side). The museum's API still marks those works public domain, so the
caption is the only sign. Such an image must not be stored: it is not ours to show, and any
two of them match each other on the caption alone (the highest wrong score in the
14 Nov 2026 safety test, 25 inliers, was exactly that).
"""

from functools import cache
from pathlib import Path

import cv2
import numpy as np

REFERENCE = Path(__file__).with_name("aic_caption.png")
# The caption runs along one edge: across the top, or down a side (read sideways). Each edge
# is turned to the top and this deep a strip of it, at the reference's scale, is searched.
SEARCH_HEIGHT = 40
# The caption's size follows the size the museum serves the image at, so a range is tried.
# The steps are fine because the match is sharp: 1% off in size drops a perfect 1.00 to 0.68.
SCALES = tuple(round(0.6 + 0.005 * step, 3) for step in range(181))
# Catalog and held-out images on 14-15 Nov 2026 (10,670, every edge): the 50 stamped ones
# scored 0.78 to 1.00, everything else 0.67 or less (ruled lines and mount edges). Midway.
STAMP_SCORE = 0.73


@cache
def _reference() -> np.ndarray:
    strip = cv2.imread(str(REFERENCE), cv2.IMREAD_GRAYSCALE)
    if strip is None:
        raise RuntimeError(f"the caption reference is missing: {REFERENCE}")
    return strip


def _edge_score(edge: np.ndarray, reference: np.ndarray) -> float:
    """Best match of the caption along the top of `edge`, over every size tried."""
    best = 0.0
    for scale in SCALES:
        strip = edge[: int(SEARCH_HEIGHT / scale) + 1]
        size = (round(strip.shape[1] * scale), round(strip.shape[0] * scale))
        if size[1] < reference.shape[0] or size[0] < reference.shape[1]:
            continue
        strip = cv2.resize(strip, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        score = float(cv2.matchTemplate(strip, reference, cv2.TM_CCOEFF_NORMED).max())
        # A flat strip has no variation to compare, and OpenCV then reports nan or inf.
        if np.isfinite(score):
            best = max(best, score)
    return best


def stamp_score(grey: np.ndarray) -> float:
    """How closely any edge matches the caption: 1.0 is identical, 0.0 nothing alike."""
    reference = _reference()
    return max(_edge_score(np.ascontiguousarray(np.rot90(grey, turn)), reference) for turn in range(4))


def has_publication_stamp(grey: np.ndarray) -> bool:
    """True when a greyscale image carries the "Not for publication" caption on any edge."""
    return stamp_score(grey) >= STAMP_SCORE
