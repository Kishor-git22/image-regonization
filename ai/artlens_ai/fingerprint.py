"""Turn an image into the signals used to find and prove an artwork.

None of this is trained. pHash catches exact digital copies, the skeleton describes
composition from lightness only (so gallery lighting and screen casts matter less),
the palette is a soft tie-break, and SIFT keypoints are what prove a match.
"""

import math
from dataclasses import dataclass

import cv2
import numpy as np

# Long side every image is resized to before any heavy work. Caps the cost of a scan.
# 1024 rather than 512 so a close-up's detail is still there to match (13 Nov 2026: with the
# larger museum images, zoomed 18% -> 33%, partial 47% -> 65%, full 96% -> 98% on a sample).
WORK_SIZE = 1024
# A hostile upload could decode to a huge array, so the pixel count is capped first.
MAX_PIXELS = 50_000_000
PHASH_SIZE = 8
SKELETON_GRID = 8
SKELETON_ORIENTATIONS = 8
# 8 cells of edge density + 8x8x8 orientation histogram.
SKELETON_DIM = SKELETON_GRID * SKELETON_GRID * (SKELETON_ORIENTATIONS + 1)
PALETTE_COLOURS = 8
PALETTE_DIM = PALETTE_COLOURS * 4
# Keypoints kept for a stored artwork, and for a visitor's photo (fewer, to keep scans quick).
# 420 test photos: 2000 query points gave p95 1.8 s; 1500 gave 1.45 s; 1000 gave 0.94 s with
# the same overall recall (82.4% vs 82.6%) and no wrong matches.
MAX_KEYPOINTS = 3000
QUERY_KEYPOINTS = 1000
# A second, small reference per artwork, for photos from poor cameras. Such a photo is shrunk,
# blurred and dim: at 1024 px SIFT finds a median of 28 points in the ones that failed, and the
# stored points are fine detail the photo no longer has. Compared at 384 px with even light,
# 49 of 68 failed poor-camera photos were provable instead of 18 (15 Nov 2026; 256 px: 44, 512: 43).
LOWRES_SIDE = 384
LOWRES_KEYPOINTS = 1000


class ImageError(Exception):
    """The bytes could not be read as an image we can work with."""


@dataclass(frozen=True)
class Fingerprint:
    phash: int
    skeleton: np.ndarray
    palette: np.ndarray
    keypoints: np.ndarray
    descriptors: np.ndarray
    size: tuple[int, int]


def decode(data: bytes) -> np.ndarray:
    """Read image bytes into a BGR array, refusing anything too large to process safely."""
    if not data:
        raise ImageError("no image data")
    try:
        array = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise ImageError("could not decode the image") from exc
    if array is None:
        raise ImageError("could not decode the image")
    if array.shape[0] * array.shape[1] > MAX_PIXELS:
        raise ImageError("image has too many pixels")
    return array


def normalise(image: np.ndarray, size: int = WORK_SIZE) -> np.ndarray:
    """Scale so the long side is `size`. Shrinks only, so a small image is left alone."""
    height, width = image.shape[:2]
    if max(height, width) <= size:
        return image
    scale = size / max(height, width)
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return cv2.resize(image, new_size, interpolation=cv2.INTER_AREA)


def phash(image: np.ndarray) -> int:
    """64-bit perceptual hash: the sign of the low-frequency DCT against its median."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(grey, (PHASH_SIZE * 4, PHASH_SIZE * 4), interpolation=cv2.INTER_AREA)
    frequencies = cv2.dct(small.astype(np.float32))[:PHASH_SIZE, :PHASH_SIZE]
    # The top-left term is overall brightness, which says nothing about content.
    bits = frequencies > np.median(frequencies.flatten()[1:])
    return int("".join("1" if bit else "0" for bit in bits.flatten()), 2)


def hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def skeleton(image: np.ndarray) -> np.ndarray:
    """Edge strength and direction over a grid, from lightness only.

    Colour is dropped on purpose: the same artwork under warm gallery light, on a
    screen, or in a faded print keeps its composition but not its colours.

    Bit-for-bit repeatable on every machine: only +, -, *, sqrt and comparisons (exact in
    IEEE arithmetic) and sequential sums are used. NumPy's vectorised arctan2 and float32
    sums can round differently depending on where an array sits in memory (seen on x86 CI).
    """
    lightness = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)[:, :, 0]
    lightness = cv2.GaussianBlur(lightness, (3, 3), 0)
    # From 8-bit input the Sobel values are whole numbers, so float64 holds them exactly.
    dx = cv2.Sobel(lightness, cv2.CV_32F, 1, 0, ksize=3).astype(np.float64)
    dy = cv2.Sobel(lightness, cv2.CV_32F, 0, 1, ksize=3).astype(np.float64)
    magnitude = np.sqrt(dx * dx + dy * dy)
    # Orientation is taken modulo 180°, so a line reads the same from either end: turn every
    # gradient into the upper half-plane, then count the bucket borders it lies past.
    flip = (dy < 0) | ((dy == 0) & (dx < 0))
    fx, fy = np.where(flip, -dx, dx), np.where(flip, -dy, dy)
    bucket = np.zeros(magnitude.shape, np.int64)
    for border in range(1, SKELETON_ORIENTATIONS):
        theta = border * math.pi / SKELETON_ORIENTATIONS
        bucket += (fy * math.cos(theta) - fx * math.sin(theta)) >= 0

    height, width = magnitude.shape
    rows = np.linspace(0, height, SKELETON_GRID + 1).astype(int)
    columns = np.linspace(0, width, SKELETON_GRID + 1).astype(int)
    cells = []
    for row in range(SKELETON_GRID):
        for column in range(SKELETON_GRID):
            tile_magnitude = magnitude[rows[row] : rows[row + 1], columns[column] : columns[column + 1]]
            tile_bucket = bucket[rows[row] : rows[row + 1], columns[column] : columns[column + 1]]
            # bincount adds in a plain loop, so its sums do not depend on memory layout.
            histogram = np.bincount(
                tile_bucket.ravel(), weights=tile_magnitude.ravel(), minlength=SKELETON_ORIENTATIONS
            )
            density = math.fsum(histogram.tolist()) / tile_magnitude.size if tile_magnitude.size else 0.0
            cells.append(np.append(histogram, density))
    vector = np.concatenate(cells)
    # Unit length, so overall contrast drops out and only the pattern remains. math.fsum is exact.
    norm = math.sqrt(math.fsum((vector * vector).tolist()))
    return (vector / norm if norm > 0 else vector).astype(np.float32)


def palette(image: np.ndarray, colours: int = PALETTE_COLOURS) -> np.ndarray:
    """The dominant colours in Lab space, each with the share of the image it covers.

    Only ever a tie-break: lighting shifts colour far more than it shifts composition.
    """
    lab = cv2.cvtColor(normalise(image, 128), cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    wanted = min(colours, len(np.unique(lab, axis=0)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0)
    # k-means starts from random centres drawn from OpenCV's global RNG. Without a fixed
    # seed the same artwork would get a slightly different palette on every re-index.
    cv2.setRNGSeed(0)
    _, labels, centres = cv2.kmeans(lab, wanted, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    shares = np.bincount(labels.ravel(), minlength=wanted) / len(labels)
    order = np.argsort(-shares)
    rows = [np.append(centres[index] / 255.0, shares[index]) for index in order]
    rows += [np.zeros(4, np.float32)] * (colours - wanted)
    return np.concatenate(rows).astype(np.float32)


def keypoints(image: np.ndarray, limit: int = MAX_KEYPOINTS) -> tuple[np.ndarray, np.ndarray]:
    """SIFT keypoints and descriptors. These are what prove a match later."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    detector = cv2.SIFT_create(nfeatures=limit)
    found, descriptors = detector.detectAndCompute(grey, None)
    if descriptors is None or len(found) == 0:
        return np.zeros((0, 2), np.float32), np.zeros((0, 128), np.uint8)
    points = np.array([point.pt for point in found], np.float32)
    # OpenCV's SIFT values are whole numbers from 0 to about 220, so uint8 holds them exactly
    # in a quarter of the space. Matching converts back to float where the maths needs it.
    return points, np.clip(descriptors, 0, 255).astype(np.uint8)


def fingerprint(image: np.ndarray, keypoint_limit: int = MAX_KEYPOINTS) -> Fingerprint:
    """Every signal for one image. The image is normalised first, so costs stay bounded."""
    work = normalise(image)
    points, descriptors = keypoints(work, keypoint_limit)
    return Fingerprint(
        phash=phash(work),
        skeleton=skeleton(work),
        palette=palette(work),
        keypoints=points,
        descriptors=descriptors,
        size=(work.shape[1], work.shape[0]),
    )


def lowres_keypoints(image: np.ndarray) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    """Keypoints of the image at LOWRES_SIDE, with that working size as (width, height)."""
    small = normalise(image, LOWRES_SIDE)
    points, descriptors = keypoints(small, LOWRES_KEYPOINTS)
    return points, descriptors, (small.shape[1], small.shape[0])
