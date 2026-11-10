import os
from itertools import pairwise

import cv2
import numpy as np
import pytest
from artlens_ai import views
from artlens_ai.fingerprint import fingerprint
from artlens_ai.verify import MIN_MATCHES, verify
from helpers_ai import artwork


def check(query_image, target_image):
    query, target = fingerprint(query_image), fingerprint(target_image)
    return verify(query.keypoints, query.descriptors, target.keypoints, target.descriptors, query.size)


def test_the_same_image_gives_many_inliers_and_a_region():
    image = artwork(1)
    outcome = check(image, image)
    assert outcome.inliers > 100
    assert outcome.region is not None
    assert len(outcome.region) == 4


def test_two_different_artworks_give_almost_no_inliers():
    assert check(artwork(1), artwork(2)).inliers < MIN_MATCHES


# A generated fixture cannot stand in for a zoomed or cropped painting: once a small
# crop is blown up, synthetic texture has no detail left for a detector to match, while
# real brushwork does. Those two views are covered against real artworks below.
SYNTHETIC_VIEWS = ("full", "angled", "screen")


@pytest.mark.parametrize("view_type", SYNTHETIC_VIEWS)
def test_a_phone_like_view_still_verifies_against_the_original(view_type):
    image = artwork(7, size=(600, 500))
    assert check(views.make(image, view_type, 3), image).inliers >= MIN_MATCHES


def real_artworks(count: int) -> list[np.ndarray]:
    """Ingested museum images. Only available once ingest has run."""
    folder = os.environ.get("ARTLENS_DATA_DIR", "data")
    paths = sorted(__import__("pathlib").Path(folder).glob("images/*/*.jpg"))[:count]
    images = [cv2.imread(str(path), cv2.IMREAD_COLOR) for path in paths]
    return [image for image in images if image is not None]


@pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs ingested museum images")
@pytest.mark.parametrize("view_type", ["zoomed", "partial"])
def test_a_zoomed_or_partial_view_of_a_real_artwork_verifies(view_type):
    images = real_artworks(5)
    if not images:
        pytest.skip("no ingested images")
    verified = [check(views.make(image, view_type, 3), image).inliers >= MIN_MATCHES for image in images]
    # Not every crop lands on a detailed part of every painting, so most, not all.
    assert sum(verified) >= max(1, len(images) // 2)


@pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs ingested museum images")
def test_a_zoomed_view_maps_back_inside_the_artwork():
    images = real_artworks(1)
    if not images:
        pytest.skip("no ingested images")
    image = images[0]
    print_ = fingerprint(image)
    outcome = check(views.make(image, "zoomed", 4), image)
    assert outcome.region is not None
    corners = np.array(outcome.region)
    width, height = print_.size
    # The photo showed part of this artwork, so its frame lands within a margin of it.
    assert corners[:, 0].min() > -width * 0.5
    assert corners[:, 0].max() < width * 1.5
    assert corners[:, 1].min() > -height * 0.5
    assert corners[:, 1].max() < height * 1.5


def test_too_few_keypoints_is_handled_without_failing():
    empty_points = np.zeros((0, 2), np.float32)
    empty_descriptors = np.zeros((0, 128), np.float32)
    print_ = fingerprint(artwork())
    assert verify(empty_points, empty_descriptors, print_.keypoints, print_.descriptors, (10, 10)).inliers == 0
    assert verify(print_.keypoints, print_.descriptors, empty_points, empty_descriptors, print_.size).inliers == 0


def test_different_real_artworks_do_not_verify_against_each_other():
    if os.getenv("ARTLENS_INTEGRATION") != "1":
        pytest.skip("needs ingested museum images")
    images = real_artworks(4)
    if len(images) < 2:
        pytest.skip("not enough ingested images")
    for first, second in pairwise(images):
        assert check(first, second).inliers < MIN_MATCHES


def test_a_blank_image_does_not_verify_against_an_artwork():
    assert check(np.full((200, 200, 3), 128, np.uint8), artwork()).inliers == 0
