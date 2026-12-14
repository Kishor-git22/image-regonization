"""Crops of each catalogue artwork, each stored as its own ArtLens-1 vector (#268).

A zoomed or partial photo shows a small part of the artwork, while one vector of the whole
image describes all of it, so the right artwork can rank too low to be shortlisted. Storing
crops at two zoom levels gives such a photo something its own size to be compared with:

- level 1: the four quarters and a centre crop, each half the width and height;
- level 2: a 3 x 3 grid, each a third of the width and height.

The whole image keeps its own vector in the embeddings collection; search keeps the whole-image
top and adds the artworks that only a crop found.
"""

import numpy as np

# (left, top, width, height) as fractions of the image.
_HALF = 0.5
_THIRD = 1 / 3
REGIONS: tuple[tuple[float, float, float, float], ...] = (
    (0.0, 0.0, _HALF, _HALF),
    (_HALF, 0.0, _HALF, _HALF),
    (0.0, _HALF, _HALF, _HALF),
    (_HALF, _HALF, _HALF, _HALF),
    (0.25, 0.25, _HALF, _HALF),
    *((col * _THIRD, row * _THIRD, _THIRD, _THIRD) for row in range(3) for col in range(3)),
)
CROP_COUNT = len(REGIONS)
# A crop smaller than this on its short side holds too little to describe; it is skipped.
MIN_CROP_SIDE = 32


def boxes(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Each region as whole pixels (x, y, w, h) inside a width x height image, in REGIONS order."""
    found = []
    for left, top, share_w, share_h in REGIONS:
        x, y = round(left * width), round(top * height)
        w, h = min(round(share_w * width), width - x), min(round(share_h * height), height - y)
        found.append((x, y, w, h))
    return found


def crops(image: np.ndarray) -> list[np.ndarray]:
    """The image's crops, in REGIONS order; none when the image is too small to crop usefully."""
    height, width = image.shape[:2]
    if min(width, height) * _THIRD < MIN_CROP_SIDE:
        return []
    return [np.ascontiguousarray(image[y : y + h, x : x + w]) for x, y, w, h in boxes(width, height)]
