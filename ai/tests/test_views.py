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
