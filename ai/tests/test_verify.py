import os
from itertools import pairwise

import cv2
import numpy as np
import pytest
from artlens_ai import search, views
from artlens_ai.fingerprint import fingerprint
from artlens_ai.verify import MIN_MATCHES, _spread, coverage, verify
from helpers_ai import artwork


def check(query_image, target_image):
    query, target = fingerprint(query_image), fingerprint(target_image)
    return verify(query.keypoints, query.descriptors, target.keypoints, target.descriptors, query.size, target.size)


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
    assert (
        verify(empty_points, empty_descriptors, print_.keypoints, print_.descriptors, (10, 10), print_.size).inliers
        == 0
    )
    assert (
        verify(print_.keypoints, print_.descriptors, empty_points, empty_descriptors, print_.size, (10, 10)).inliers
        == 0
    )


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


# coverage(): how much of the artwork the photo's frame covers.

SIZE = (400, 300)


def test_the_whole_artwork_has_full_coverage():
    assert coverage([[0, 0], [400, 0], [400, 300], [0, 300]], SIZE) == pytest.approx(1.0)


def test_a_quarter_crop_covers_a_quarter():
    assert coverage([[0, 0], [200, 0], [200, 150], [0, 150]], SIZE) == pytest.approx(0.25)


def test_a_frame_larger_than_the_artwork_is_capped_at_one():
    assert coverage([[-50, -50], [450, -50], [450, 350], [-50, 350]], SIZE) == pytest.approx(1.0)


def test_a_frame_entirely_outside_the_artwork_covers_nothing():
    assert coverage([[500, 500], [600, 500], [600, 600], [500, 600]], SIZE) == 0.0


def test_a_twisted_frame_is_not_a_real_view():
    # Corners in bow-tie order: no real photo of a flat surface maps to this.
    assert coverage([[0, 0], [400, 300], [400, 0], [0, 300]], SIZE) == 0.0


@pytest.mark.parametrize("region", [None, [[0, 0], [1, 1]], []])
def test_no_or_malformed_region_covers_nothing(region):
    assert coverage(region, SIZE) == 0.0


def test_a_zero_sized_artwork_covers_nothing():
    assert coverage([[0, 0], [1, 0], [1, 1], [0, 1]], (0, 0)) == 0.0


def test_a_real_view_of_an_artwork_covers_it():
    image = artwork(9, (600, 500))
    query, target = fingerprint(views.make(image, "angled", 2)), fingerprint(image)
    outcome = verify(query.keypoints, query.descriptors, target.keypoints, target.descriptors, query.size, target.size)
    assert coverage(outcome.region, target.size) > 0.5


def test_uint8_and_float32_descriptors_give_identical_results():
    # Old keypoint files hold float32; new ones hold uint8. Both must verify the same.
    image = artwork(11, (600, 500))
    query, target = fingerprint(views.make(image, "angled", 3)), fingerprint(image)
    as_uint8 = verify(query.keypoints, query.descriptors, target.keypoints, target.descriptors, query.size, target.size)
    as_float = verify(
        query.keypoints,
        query.descriptors.astype(np.float32),
        target.keypoints,
        target.descriptors.astype(np.float32),
        query.size,
        target.size,
    )
    assert as_uint8 == as_float
    assert as_uint8.inliers >= MIN_MATCHES


def test_a_uint8_query_verifies_against_an_old_float32_file():
    image = artwork(12, (600, 500))
    query, target = fingerprint(image), fingerprint(image)
    outcome = verify(
        query.keypoints,
        query.descriptors,
        target.keypoints,
        target.descriptors.astype(np.float32),
        query.size,
        target.size,
    )
    assert outcome.inliers > 100


def _with_stamp(image: np.ndarray, corner: tuple[int, int]) -> np.ndarray:
    """The picture with one collector's stamp on it: the same small, detailed mark every time."""
    marked, (top, left) = image.copy(), corner
    stamp = cv2.resize(artwork(99, (300, 300)), (72, 72), interpolation=cv2.INTER_AREA)
    marked[top : top + 72, left : left + 72] = stamp
    return marked


def test_two_artworks_with_one_stamp_agree_only_on_a_small_spot():
    first = _with_stamp(artwork(21, (1000, 800)), (900, 700))
    second = _with_stamp(artwork(22, (1000, 800)), (40, 60))
    outcome = check(first, second)
    assert outcome.inliers >= search.CANDIDATE_INLIERS  # the stamp alone looked like evidence
    assert 0 < outcome.spread < search.MIN_SPREAD
    assert search._covered(outcome, (800, 1000)) == 0


def test_a_stamped_artwork_still_matches_itself():
    marked = _with_stamp(artwork(21, (1000, 800)), (900, 700))
    outcome = check(marked, marked)
    assert outcome.spread > 10 * search.MIN_SPREAD
    assert search._covered(outcome, (800, 1000)) > 0.9


def _detailed(seed: int, side: int, cells: int) -> np.ndarray:
    """A picture with detail of one size everywhere, so a small piece of it still has enough."""
    noise = np.random.default_rng(seed).integers(0, 255, (cells, cells, 3), np.uint8)
    return cv2.resize(noise, (side, side), interpolation=cv2.INTER_CUBIC)


def test_a_close_up_is_spread_over_the_photo_though_small_on_the_artwork():
    whole = _detailed(23, 1200, 150)
    photo = cv2.resize(whole[540:660, 540:660], (480, 480), interpolation=cv2.INTER_CUBIC)
    outcome = check(photo, whole)
    assert outcome.inliers >= search.CANDIDATE_INLIERS
    assert outcome.spread > 10 * search.MIN_SPREAD


def test_an_artwork_far_away_is_spread_over_itself_though_small_in_the_photo():
    whole = _detailed(24, 800, 24)
    wall = np.full((1200, 1200, 3), 210, np.uint8)
    wall[540:660, 540:660] = cv2.resize(whole, (120, 120), interpolation=cv2.INTER_AREA)
    outcome = check(wall, whole)
    assert outcome.inliers >= search.CANDIDATE_INLIERS
    assert outcome.spread > 10 * search.MIN_SPREAD


def test_a_few_chance_matches_elsewhere_do_not_widen_a_small_mark():
    for count in (6, 10, 28):  # with the two below: the fewest that count at all, a suggestion, a match
        mark = np.random.default_rng(count).uniform(100, 130, (count, 2))
        for far in ([[5, 5], [990, 990]], [[990, 990], [980, 960]]):
            assert _spread(np.vstack([mark, far]), (1000, 1000)) < search.MIN_SPREAD


@pytest.mark.parametrize("degrees", [0, 5, 20, 45, 87])
def test_a_scale_bar_is_a_small_mark_at_any_angle(degrees):
    # Half the picture long and 2% of it high, as printed beside many museum photographs.
    bar = np.random.default_rng(3).uniform((-250, -10), (250, 10), (60, 2))
    turn = np.radians(degrees)
    turned = bar @ np.array([[np.cos(turn), np.sin(turn)], [-np.sin(turn), np.cos(turn)]]) + 500
    assert _spread(turned, (1000, 1000)) < search.MIN_SPREAD


def test_points_on_one_line_or_too_few_have_no_spread():
    line = np.stack([np.linspace(0, 900, 40), np.linspace(100, 700, 40)], axis=1)
    assert _spread(line, (1000, 1000)) < search.MIN_SPREAD
    assert _spread(line[:4], (1000, 1000)) == 0


def test_the_spread_is_the_same_for_a_turned_photo():
    points = np.random.default_rng(4).uniform(-200, 200, (200, 2))
    turn = np.radians(30)
    turned = points @ np.array([[np.cos(turn), np.sin(turn)], [-np.sin(turn), np.cos(turn)]])
    assert _spread(turned + 500, (1000, 1000)) == pytest.approx(_spread(points + 500, (1000, 1000)), rel=0.1)
