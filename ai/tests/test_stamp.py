"""Spotting the museum caption "Not for publication" on an image."""

import cv2
import numpy as np
import pytest
from artlens_ai.stamp import STAMP_SCORE, has_publication_stamp, stamp_score
from helpers_ai import artwork, stamped


def grey(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def test_a_stamped_image_is_spotted():
    assert has_publication_stamp(grey(stamped(artwork(1, (600, 843)))))


def test_an_ordinary_image_is_not_stamped():
    for seed in range(5):
        assert not has_publication_stamp(grey(artwork(seed, (600, 843))))


@pytest.mark.parametrize("scale", [0.6, 0.823, 1.2, 1.45])
def test_the_caption_is_spotted_at_other_served_sizes(scale):
    marked = stamped(artwork(2, (600, 843)))
    resized = cv2.resize(marked, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA)
    assert has_publication_stamp(grey(resized))


def test_the_caption_survives_jpeg_compression():
    encoded = cv2.imencode(".jpg", stamped(artwork(3, (600, 843))), [cv2.IMWRITE_JPEG_QUALITY, 70])[1]
    assert has_publication_stamp(cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE))


def test_a_white_margin_with_dark_ruled_lines_is_not_a_stamp():
    # Mounted drawings have exactly this along their edges; they scored 0.67 at most.
    image = np.full((600, 843), 245, np.uint8)
    cv2.line(image, (10, 6), (800, 6), 40, 2)
    cv2.line(image, (10, 11), (800, 11), 90, 1)
    assert stamp_score(image) < STAMP_SCORE


@pytest.mark.parametrize("turn", [1, 2, 3])
def test_a_caption_down_a_side_or_along_the_bottom_is_spotted(turn):
    # The museum also prints it sideways down the right edge; every edge is checked.
    assert has_publication_stamp(grey(np.ascontiguousarray(np.rot90(stamped(artwork(5, (600, 843))), turn))))


def test_a_caption_away_from_the_corner_of_the_top_edge_is_spotted():
    marked = np.full((600, 843, 3), 250, np.uint8)
    marked[:, :] = artwork(6, (600, 843))
    caption = stamped(np.full((14, 250, 3), 255, np.uint8))
    marked[:14, 400:650] = caption
    assert has_publication_stamp(grey(marked))


def test_a_caption_elsewhere_in_the_picture_is_not_a_stamp():
    marked = stamped(artwork(4, (600, 843)))
    moved = np.roll(marked, 300, axis=0)
    assert not has_publication_stamp(grey(moved))


@pytest.mark.parametrize("shape", [(1, 1), (5, 2000), (2000, 5), (10, 100)])
def test_an_image_too_small_to_hold_the_caption_scores_nothing(shape):
    assert stamp_score(np.zeros(shape, np.uint8)) == 0.0


def test_a_blank_image_scores_nothing():
    assert stamp_score(np.full((600, 843), 255, np.uint8)) == 0.0
    assert stamp_score(np.zeros((600, 843), np.uint8)) == 0.0
