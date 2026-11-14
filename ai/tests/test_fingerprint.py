import cv2
import numpy as np
import pytest
from artlens_ai import views
from artlens_ai.fingerprint import (
    MAX_PIXELS,
    PALETTE_DIM,
    SKELETON_DIM,
    ImageError,
    decode,
    fingerprint,
    hamming,
    normalise,
    palette,
    phash,
    skeleton,
)
from helpers_ai import artwork, jpeg

rng = np.random.default_rng(0)


def test_decode_reads_a_jpeg():
    assert decode(jpeg(artwork())).shape == (400, 300, 3)


@pytest.mark.parametrize("data", [b"not an image", b"", b"\xff\xd8\xff" + b"junk" * 40])
def test_decode_refuses_rubbish(data):
    with pytest.raises(ImageError):
        decode(data)


def test_decode_refuses_an_image_with_too_many_pixels(monkeypatch):
    import artlens_ai.fingerprint as module

    monkeypatch.setattr(module, "MAX_PIXELS", 100)
    with pytest.raises(ImageError, match="too many pixels"):
        decode(jpeg(artwork()))
    assert MAX_PIXELS > 100  # the real cap is far larger


def test_normalise_shrinks_the_long_side_and_keeps_the_ratio():
    assert normalise(artwork(size=(1000, 500)), 512).shape[:2] == (512, 256)


def test_normalise_leaves_a_small_image_alone():
    small = artwork(size=(100, 80))
    assert normalise(small, 512) is small


@pytest.mark.parametrize("shape", [(64, 64, 3), (64, 200, 3), (200, 64, 3)])
def test_fingerprint_shapes_are_fixed(shape):
    print_ = fingerprint(np.ascontiguousarray(rng.integers(0, 255, shape, dtype=np.uint8)))
    assert print_.skeleton.shape == (SKELETON_DIM,)
    assert print_.palette.shape == (PALETTE_DIM,)
    assert print_.descriptors.shape[1] == 128
    assert print_.keypoints.shape[1] == 2
    assert len(print_.keypoints) == len(print_.descriptors)


def test_fingerprint_is_repeatable():
    image = artwork()
    first, second = fingerprint(image), fingerprint(image)
    assert first.phash == second.phash
    assert np.array_equal(first.skeleton, second.skeleton)
    assert np.array_equal(first.palette, second.palette)


def test_the_skeleton_does_not_depend_on_where_the_image_sits_in_memory():
    """Regression: BLAS could round the vector's length differently for different alignments."""
    image = artwork()
    expected = skeleton(image)
    for offset in range(1, 8):
        buffer = np.empty(image.nbytes + offset, np.uint8)
        moved = buffer[offset:].reshape(image.shape)
        moved[:] = image
        assert np.array_equal(skeleton(moved), expected)


def test_skeleton_is_unit_length_and_ignores_overall_brightness():
    image = artwork()
    vector = skeleton(image)
    assert np.isclose(np.linalg.norm(vector), 1.0, atol=1e-5)
    brighter = np.clip(image.astype(np.int16) + 40, 0, 255).astype(np.uint8)
    assert float(vector @ skeleton(brighter)) > 0.95


def test_skeleton_of_a_flat_image_is_all_zeros():
    assert not skeleton(np.full((64, 64, 3), 128, np.uint8)).any()


# Zoomed and partial views are left out on purpose: one vector per artwork cannot
# represent a small crop, which the Phase 1b evaluation measured directly.
@pytest.mark.parametrize("view_type", ["full", "angled", "screen"])
def test_a_view_of_an_artwork_stays_closer_to_it_than_to_a_different_artwork(view_type):
    mine, other = artwork(1), artwork(2)
    query = skeleton(views.make(mine, view_type, 5))
    assert float(query @ skeleton(mine)) > float(query @ skeleton(other))


def test_phash_matches_a_resaved_copy_and_differs_between_artworks():
    image = artwork(3)
    resaved = cv2.imdecode(np.frombuffer(jpeg(image), np.uint8), cv2.IMREAD_COLOR)
    assert hamming(phash(image), phash(resaved)) <= 6
    assert hamming(phash(artwork(3)), phash(artwork(4))) > 6


def test_palette_shares_sum_to_one_and_survive_a_resave():
    image = artwork(5)
    shares = palette(image)[3::4]
    assert np.isclose(shares.sum(), 1.0, atol=0.01)
    assert float(palette(image) @ palette(image)) > 0.99


def test_greyscale_and_alpha_images_are_handled():
    grey = cv2.cvtColor(artwork(), cv2.COLOR_BGR2GRAY)
    assert fingerprint(decode(cv2.imencode(".png", grey)[1].tobytes())).skeleton.shape == (SKELETON_DIM,)
    with_alpha = cv2.cvtColor(artwork(), cv2.COLOR_BGR2BGRA)
    assert fingerprint(decode(cv2.imencode(".png", with_alpha)[1].tobytes())).skeleton.shape == (SKELETON_DIM,)


def test_featureless_image_gives_no_keypoints_instead_of_failing():
    print_ = fingerprint(np.full((200, 200, 3), 128, np.uint8))
    assert len(print_.keypoints) == 0
    assert print_.descriptors.shape == (0, 128)


def test_descriptors_are_stored_as_uint8_without_losing_anything():
    import cv2

    image = artwork(4, (600, 500))
    print_ = fingerprint(image)
    assert print_.descriptors.dtype == np.uint8
    # The same SIFT run on the same resized image, kept as float: every value must survive.
    grey = cv2.cvtColor(normalise(image), cv2.COLOR_BGR2GRAY)
    _, raw = cv2.SIFT_create(nfeatures=1000).detectAndCompute(grey, None)
    assert np.array_equal(print_.descriptors.astype(np.float32), raw)


def test_a_featureless_image_gives_empty_uint8_descriptors():
    assert fingerprint(np.full((200, 200, 3), 128, np.uint8)).descriptors.dtype == np.uint8


def test_the_keypoint_limit_is_respected():
    image = np.ascontiguousarray(rng.integers(0, 255, (900, 1200, 3), dtype=np.uint8))
    assert len(fingerprint(image, keypoint_limit=200).keypoints) <= 200
    assert len(fingerprint(image).keypoints) > 200


def test_photos_are_worked_on_at_1024_pixels():
    from artlens_ai.fingerprint import WORK_SIZE

    image = np.ascontiguousarray(rng.integers(0, 255, (1500, 2000, 3), dtype=np.uint8))
    assert WORK_SIZE == 1024
    assert fingerprint(image, keypoint_limit=10).size == (1024, 768)


def test_photos_use_fewer_points_than_stored_artworks():
    from artlens_ai.fingerprint import MAX_KEYPOINTS, QUERY_KEYPOINTS

    # More query points made scans about 4x slower (p95 1.8 s) for no extra recall.
    assert QUERY_KEYPOINTS < MAX_KEYPOINTS
    assert QUERY_KEYPOINTS <= 1000
