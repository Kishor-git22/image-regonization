"""What a scanned photo was like, in numbers (#493), without changing what is found."""

import cv2
import numpy as np
from artlens_ai import photo


def test_facts_are_rounded_and_kept_in_order():
    with photo.collect() as facts:
        photo.note(w=1024, h=768, sharp=211.6)
        photo.note(points=812)
    assert photo.as_field(facts) == "w:1024,h:768,sharp:212,points:812"
    assert photo.as_field({}) == ""


def test_the_closest_artwork_keeps_its_highest_count():
    with photo.collect() as facts:
        for agreeing in (4, 11, 7):
            photo.note_closest(agreeing)
    assert facts == {"closest": 11}


def test_outside_a_collection_nothing_is_kept():
    photo.note(points=5)
    photo.note_closest(5)
    assert not photo.collecting()
    with photo.collect() as facts:
        assert photo.collecting()
    assert facts == {}


def test_a_blurred_photo_is_less_sharp():
    crisp = np.random.default_rng(1).integers(0, 255, (200, 200, 3), np.uint8)
    assert photo.sharpness(cv2.GaussianBlur(crisp, (9, 9), 0)) < photo.sharpness(crisp) / 10
    assert photo.sharpness(np.full((50, 50, 3), 90, np.uint8)) == 0
