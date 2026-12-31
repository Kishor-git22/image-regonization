"""Prove a candidate is the same artwork, using keypoint geometry.

Vector search only shortlists. This step is what makes an answer exact: a homography
with many inliers can only be found between two views of the same flat surface.
It also returns where on the artwork the photo was taken from.
"""

from dataclasses import dataclass

import cv2
import numpy as np

# Lowe's ratio test: a match counts only if it is clearly better than the runner-up.
RATIO = 0.75
MIN_MATCHES = 8
RANSAC_THRESHOLD_PX = 4.0
# The spread leaves out the outermost tenth of the points on each side, and always at least two, so
# one or two chance matches elsewhere cannot make a small mark look spread out.
SPREAD_LEFT_OUT = 10  # one in this many
SPREAD_MIN_LEFT_OUT = 2
# The directions the box is tried in. A quarter turn gives the same box again.
SPREAD_ANGLES = np.radians(np.arange(0, 90, 2))


@dataclass(frozen=True)
class Verification:
    inliers: int
    region: list[list[float]] | None
    # The share of the picture the matching points span, from 0 (one spot or line) to 1; see _spread.
    spread: float = 0.0


EMPTY = Verification(inliers=0, region=None)


def coverage(region: list[list[float]] | None, target_size: tuple[int, int]) -> float:
    """Share of the target artwork that the photo's frame covers, from 0 to 1.

    A genuine view of a flat artwork, however tightly zoomed, maps the photo's frame to a
    convex quadrilateral that overlaps the artwork. Different artworks that share a mount,
    frame or scan target can still produce many inliers, but their homography maps the frame
    to nothing sensible: a twisted shape, or one outside the artwork. Both score 0.
    """
    if region is None:
        return 0.0
    quad = np.array(region, np.float32)
    if quad.shape != (4, 2) or not cv2.isContourConvex(quad.reshape(-1, 1, 2)):
        return 0.0
    width, height = target_size
    if width <= 0 or height <= 0:
        return 0.0
    frame = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    overlap, _ = cv2.intersectConvexConvex(quad, frame)
    return float(min(1.0, overlap / (width * height)))


def _spread(points: np.ndarray, size: tuple[int, int]) -> float:
    """The area of the smallest box holding most of `points`, as a share of the picture.

    The area and not the longer side, because a museum's scale bar is long but thin. The box may be
    turned: around a bar in a slightly tilted photo, an upright box would be much larger than the bar.
    """
    points = points.reshape(-1, 2)
    left_out = max(SPREAD_MIN_LEFT_OUT, len(points) // SPREAD_LEFT_OUT)
    if len(points) <= 2 * left_out:
        return 0.0
    cos, sin = np.cos(SPREAD_ANGLES), np.sin(SPREAD_ANGLES)
    along = np.sort(points @ np.stack([cos, sin]), axis=0)
    across = np.sort(points @ np.stack([-sin, cos]), axis=0)
    sides = [line[-1 - left_out] - line[left_out] for line in (along, across)]
    return float((sides[0] * sides[1]).min() / max(size[0] * size[1], 1))


def _pair(query: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Indices of descriptors that match one-to-one and pass the ratio test."""
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    # Stored descriptors may be uint8 (current) or float32 (older keypoint files).
    pairs = matcher.knnMatch(np.asarray(query, np.float32), np.asarray(target, np.float32), k=2)
    query_index, target_index = [], []
    for pair in pairs:
        if len(pair) == 2 and pair[0].distance < RATIO * pair[1].distance:
            query_index.append(pair[0].queryIdx)
            target_index.append(pair[0].trainIdx)
    return np.array(query_index, int), np.array(target_index, int)


def verify(
    query_points: np.ndarray,
    query_descriptors: np.ndarray,
    target_points: np.ndarray,
    target_descriptors: np.ndarray,
    query_size: tuple[int, int],
    target_size: tuple[int, int],
) -> Verification:
    """Count inliers between two keypoint sets, and map the query's frame onto the target.

    `region` is the four corners of the query image expressed in the target artwork's
    coordinates, which is the area of the original the photo shows.

    `spread` is taken in both pictures and the larger one counts: a close-up fills the photo with
    a small piece of the artwork, and an artwork far away is small in the photo but whole. Only
    a small mark on both, such as a collector's stamp or a scale bar, is small in both.
    """
    if len(query_descriptors) < MIN_MATCHES or len(target_descriptors) < MIN_MATCHES:
        return EMPTY
    query_index, target_index = _pair(query_descriptors, target_descriptors)
    if len(query_index) < MIN_MATCHES:
        return EMPTY
    source = query_points[query_index].reshape(-1, 1, 2)
    destination = target_points[target_index].reshape(-1, 1, 2)
    # MAGSAC++ is steadier than plain RANSAC when many matches are wrong.
    matrix, mask = cv2.findHomography(source, destination, cv2.USAC_MAGSAC, RANSAC_THRESHOLD_PX)
    if matrix is None or mask is None:
        return EMPTY
    inliers = int(mask.sum())
    if inliers < MIN_MATCHES:
        return Verification(inliers=inliers, region=None)
    agreed = mask.ravel() > 0
    spread = max(_spread(source[agreed], query_size), _spread(destination[agreed], target_size))
    width, height = query_size
    corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, matrix).reshape(4, 2)
    if not np.isfinite(projected).all():
        return Verification(inliers=inliers, region=None, spread=spread)
    return Verification(inliers=inliers, region=projected.round(1).tolist(), spread=spread)
