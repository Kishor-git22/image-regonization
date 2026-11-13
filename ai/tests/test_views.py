import numpy as np
import pytest
from artlens_ai import views
from helpers_ai import artwork


@pytest.mark.parametrize("view_type", views.VIEW_TYPES)
def test_every_view_returns_a_usable_image_of_the_same_shape(view_type):
    image = artwork()
    view = views.make(image, view_type, 1)
    assert view.shape == image.shape
    assert view.dtype == np.uint8
    # Not a blank frame: a view with no variation would teach the matcher nothing.
    assert view.std() > 5


@pytest.mark.parametrize("view_type", views.VIEW_TYPES)
def test_the_same_seed_gives_the_same_view(view_type):
    image = artwork()
    assert np.array_equal(views.make(image, view_type, 42), views.make(image, view_type, 42))


@pytest.mark.parametrize("view_type", views.VIEW_TYPES)
def test_different_seeds_give_different_views(view_type):
    image = artwork()
    assert not np.array_equal(views.make(image, view_type, 1), views.make(image, view_type, 2))


def test_unknown_view_type_is_refused():
    with pytest.raises(ValueError, match="unknown view type"):
        views.make(artwork(), "upside-down", 1)


def test_a_screen_view_adds_glare():
    # Dimmed first: a fixture containing pure white has no headroom left to brighten.
    image = (artwork() * 0.5).astype(np.uint8)
    view = views.make(image, "screen", 3)
    assert view.max() > image.max()


@pytest.mark.parametrize("size", [(64, 64), (300, 80), (80, 300)])
def test_views_work_on_awkward_shapes(size):
    image = artwork(size=size)
    for view_type in views.VIEW_TYPES:
        assert views.make(image, view_type, 1).shape == image.shape


def test_a_cluttered_view_keeps_the_whole_artwork_small_and_surrounds_it():
    import cv2

    image = artwork()
    view = views.cluttered(image, np.random.default_rng(5))
    assert view.shape == image.shape
    # Find the shrunken artwork in the photo by template matching at the sizes the view uses.
    height, width = image.shape[:2]
    best = (0.0, 0.0)
    for share in np.linspace(0.3, 0.5, 21):
        side = float(np.sqrt(share))
        small = cv2.resize(image, (int(width * side), int(height * side)), interpolation=cv2.INTER_AREA)
        score = cv2.matchTemplate(view, small, cv2.TM_CCOEFF_NORMED).max()
        best = max(best, (float(score), float(share)))
    score, share = best
    assert score > 0.95, "the whole artwork is in the photo"
    assert 0.3 <= share <= 0.5, "it fills 30–50% of the photo"
