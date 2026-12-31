import cv2
import numpy as np
import pytest
from artlens_ai import views
from helpers_ai import artwork

EVERY_TYPE = views.VIEW_TYPES + views.HARD_VIEW_TYPES


@pytest.mark.parametrize("view_type", EVERY_TYPE)
def test_every_view_returns_a_usable_image_of_the_same_shape(view_type):
    image = artwork()
    view = views.make(image, view_type, 1)
    assert view.shape == image.shape
    assert view.dtype == np.uint8
    # Not a blank frame: a view with no variation would teach the matcher nothing.
    assert view.std() > 5


@pytest.mark.parametrize("view_type", EVERY_TYPE)
def test_the_same_seed_gives_the_same_view(view_type):
    image = artwork()
    assert np.array_equal(views.make(image, view_type, 42), views.make(image, view_type, 42))


@pytest.mark.parametrize("view_type", EVERY_TYPE)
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
    for view_type in EVERY_TYPE:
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


def _detail(image: np.ndarray) -> float:
    """Fine detail: how much the image changes from one pixel to the next."""
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(np.abs(cv2.Laplacian(grey, cv2.CV_32F)).mean())


def test_an_old_camera_loses_detail_and_light_but_keeps_the_shape():
    rng = np.random.default_rng(0)
    image = rng.integers(0, 256, (900, 1200, 3), dtype=np.uint8)
    image = cv2.GaussianBlur(image, (3, 3), 0)  # an artwork has some detail, not pure noise
    view = views.oldcam(image, np.random.default_rng(1))
    assert view.shape == image.shape
    assert _detail(view) < _detail(image) * 0.5
    assert view.mean() < image.mean() * 0.9


def test_an_old_camera_view_is_soft_at_any_seed():
    image = np.zeros((600, 800, 3), np.uint8)
    image[:, 400:] = 255  # one sharp edge
    for seed in range(5):
        row = views.oldcam(image, np.random.default_rng(seed))[300].astype(int).mean(axis=1)
        # The jump from dark to light is spread over several pixels, not one.
        assert np.count_nonzero((row > 40) & (row < 0.9 * row.max())) >= 3


def test_a_small_image_is_not_enlarged_before_the_old_camera_shrinks_it():
    image = np.full((200, 300, 3), 180, np.uint8)
    assert views.oldcam(image, np.random.default_rng(2)).shape == (200, 300, 3)


def test_the_hard_types_stay_out_of_the_standard_ones():
    # Training and the standard results both use VIEW_TYPES.
    assert not set(views.HARD_VIEW_TYPES) & set(views.VIEW_TYPES)
    assert set(views.GENERATORS) == set(EVERY_TYPE)


def _wall_free_width(view: np.ndarray) -> float:
    """The share of the photo's width, along its middle row, that is not wall."""
    middle = view[view.shape[0] // 2].astype(int)
    return float((np.abs(middle - (205, 210, 212)).max(axis=1) > 3).mean())


@pytest.mark.parametrize("seed", range(4))
def test_a_steep_view_squeezes_the_width_and_shows_wall_at_the_sides(seed):
    view = views.steep(artwork(3, (600, 600)), np.random.default_rng(seed))
    assert 0.2 < _wall_free_width(view) < 0.75
    assert np.abs(view[:, 0].astype(int) - (205, 210, 212)).max() <= 3  # wall at the left edge


def test_glare_burns_out_part_of_the_picture():
    image = np.full((300, 400, 3), 60, np.uint8)
    burnt = (views.glare(image, np.random.default_rng(1)).min(axis=2) > 235).mean()
    assert 0.01 < burnt < 0.7


def test_a_dim_view_is_dark_and_a_blurred_one_loses_detail():
    image = artwork(5, (600, 800))
    assert views.dim(image, np.random.default_rng(1)).mean() < image.mean() * 0.4
    assert _detail(views.blur(image, np.random.default_rng(1))) < _detail(image) * 0.5


def test_a_cut_off_view_is_an_enlarged_piece():
    ramp = np.repeat(np.linspace(0, 255, 400, dtype=np.uint8)[None, :, None], 300, axis=0).repeat(3, axis=2)
    view = views.cutoff(ramp, np.random.default_rng(1))
    assert view.shape == ramp.shape
    assert int(view.max()) - int(view.min()) < 255 * 0.65
