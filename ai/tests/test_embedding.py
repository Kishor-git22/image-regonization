"""ArtLens-1 loading, checking and input preparation (#238). No model download needed."""

import hashlib
import os
from pathlib import Path

import numpy as np
import onnxruntime
import pytest
from artlens_ai import embedding
from artlens_ai.settings import Settings
from helpers_ai import artwork

# The repository's data folder, wherever pytest is started from. With ARTLENS_REQUIRE_MODEL=1 a missing
# model fails the test instead of skipping it, for a job that has run `make model`.
DATA = Path(__file__).resolve().parents[2] / "data"
REAL_MODEL = DATA / "models" / embedding.MODEL_NAME
REQUIRE_MODEL = os.environ.get("ARTLENS_REQUIRE_MODEL") == "1"


@pytest.fixture(autouse=True)
def fresh_cache():
    embedding._load.cache_clear()
    yield
    embedding._load.cache_clear()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path)


def put_model(settings: Settings, content: bytes) -> str:
    path = embedding.model_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def test_input_is_a_normalised_224_square_from_the_centre():
    image = np.zeros((300, 600, 3), np.uint8)
    image[:, 200:400] = (0, 0, 255)  # a red band in the middle third, in BGR
    pixels = embedding.prepare(image)
    assert pixels.shape == (3, embedding.SIDE, embedding.SIDE)
    assert pixels.dtype == np.float32
    # The centre square is 300 of 600 wide, so the band spans its middle two thirds; red is channel 0.
    red = (1 - embedding.MEAN[0]) / embedding.STD[0]
    assert pixels[0, 112, 112] == pytest.approx(red, abs=0.01)
    assert pixels[0, 112, 5] == pytest.approx(-embedding.MEAN[0] / embedding.STD[0], abs=0.01)


def test_a_big_photo_and_its_768_px_copy_give_the_same_input():
    import cv2

    big = cv2.resize(artwork(1, (600, 500)), (2400, 2000), interpolation=cv2.INTER_CUBIC)
    small = cv2.resize(big, (768, 640), interpolation=cv2.INTER_AREA)
    assert np.allclose(embedding.prepare(big), embedding.prepare(small))


def test_a_tiny_image_is_enlarged_to_fill_the_square():
    assert embedding.prepare(np.zeros((20, 30, 3), np.uint8)).shape == (3, 224, 224)


def test_a_missing_model_is_not_used_and_says_how_to_get_it(settings, caplog):
    assert embedding.available(settings) is False
    assert "make model" in caplog.text
    with pytest.raises(FileNotFoundError):
        embedding.embed(settings, np.zeros((10, 10, 3), np.uint8))


def test_a_model_that_is_not_the_pinned_file_is_never_loaded(settings, monkeypatch, caplog):
    put_model(settings, b"tampered")
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda *a, **kw: pytest.fail("loaded"))
    assert embedding.available(settings) is False
    assert "does not match its pinned SHA-256" in caplog.text


def test_the_pinned_model_is_loaded_once_and_its_output_made_unit_length(settings, monkeypatch):
    digest = put_model(settings, b"model bytes")
    monkeypatch.setattr(embedding, "MODEL_SHA256", digest)
    loads = []

    class FakeSession:
        def __init__(self, path, providers):
            loads.append((path, providers))

        def run(self, outputs, feeds):
            assert feeds["pixel_values"].shape == (1, 3, 224, 224)
            return [np.array([[3.0, 4.0]], np.float32)]

    monkeypatch.setattr(onnxruntime, "InferenceSession", FakeSession)
    image = artwork(2, (300, 300))
    assert list(embedding.embed(settings, image)) == pytest.approx([0.6, 0.8])
    embedding.embed(settings, image)
    # Loaded from the very bytes that were hashed, not by opening the path again.
    assert loads == [(b"model bytes", ["CPUExecutionProvider"])]


def test_check_accepts_only_the_pinned_file(settings):
    with pytest.raises(FileNotFoundError, match="make model"):
        embedding.check(settings)
    digest = put_model(settings, b"abc")
    with pytest.raises(ValueError, match="expected"):
        embedding.check(settings, expected="0" * 64)
    assert embedding.check(settings, expected=digest) == embedding.model_path(settings)


def test_a_model_downloaded_after_start_is_picked_up_without_a_restart(settings, monkeypatch):
    assert embedding.available(settings) is False
    monkeypatch.setattr(embedding, "MODEL_SHA256", put_model(settings, b"model bytes"))
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda path, providers: object())
    assert embedding.available(settings) is True


def test_an_empty_vector_is_an_error_not_nan(settings, monkeypatch):
    monkeypatch.setattr(embedding, "MODEL_SHA256", put_model(settings, b"model bytes"))

    class Zeros:
        def __init__(self, path, providers):
            pass

        def run(self, outputs, feeds):
            return [np.zeros((1, 4), np.float32)]

    monkeypatch.setattr(onnxruntime, "InferenceSession", Zeros)
    with pytest.raises(ValueError, match="empty vector"):
        embedding.embed(settings, artwork(2, (300, 300)))


def test_sha256_reads_the_whole_file(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(b"x" * (3 << 20))
    assert embedding.sha256(path) == hashlib.sha256(b"x" * (3 << 20)).hexdigest()


def test_a_real_onnx_file_runs_through_onnxruntime(settings, monkeypatch):
    onnx = pytest.importorskip("onnx")
    from onnx import TensorProto, helper

    # The smallest model with the same input and output names: average each channel.
    graph = helper.make_graph(
        [helper.make_node("ReduceMean", ["pixel_values"], ["embedding"], axes=[2, 3], keepdims=0)],
        "tiny",
        [helper.make_tensor_value_info("pixel_values", TensorProto.FLOAT, [None, 3, 224, 224])],
        [helper.make_tensor_value_info("embedding", TensorProto.FLOAT, [None, 3])],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    monkeypatch.setattr(embedding, "MODEL_SHA256", put_model(settings, model.SerializeToString()))
    onnx.checker.check_model(model)
    vector = embedding.embed(settings, artwork(3, (400, 300)))
    assert vector.shape == (3,)
    assert np.linalg.norm(vector) == pytest.approx(1.0)


@pytest.mark.skipif(not REAL_MODEL.exists() and not REQUIRE_MODEL, reason="ArtLens-1 not downloaded (make model)")
def test_the_released_model_puts_a_phone_view_next_to_its_artwork_not_another():
    from artlens_ai import views

    settings = Settings(data_dir=DATA)
    assert embedding.check(settings)
    one, other = artwork(4, (600, 500)), artwork(5, (600, 500))
    view = views.make(one, "angled", 3)
    vectors = [embedding.embed(settings, image) for image in (one, other, view)]
    assert all(vector.shape == (embedding.DIM,) for vector in vectors)
    assert vectors[2] @ vectors[0] > vectors[2] @ vectors[1]


def test_a_replaced_model_is_loaded_again_and_an_unchanged_one_is_not(settings, monkeypatch):
    monkeypatch.setattr(embedding, "MODEL_SHA256", put_model(settings, b"model bytes"))
    loads = []
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda model, providers: loads.append(model) or object())
    assert embedding.available(settings)
    assert embedding.available(settings)
    assert len(loads) == 1
    # The cache key is the file's mtime: a replaced file with the very same mtime would not be noticed.
    os.utime(embedding.model_path(settings), ns=(1, 1))
    assert embedding.available(settings)
    assert len(loads) == 2
    assert embedding._load.cache_info().currsize == 1  # the old session is released


def test_a_model_that_will_not_load_is_skipped_once_not_on_every_scan(settings, monkeypatch, caplog):
    monkeypatch.setattr(embedding, "MODEL_SHA256", put_model(settings, b"model bytes"))
    tries = []

    def broken(model, providers):
        tries.append(model)
        raise RuntimeError("unsupported opset 99")

    monkeypatch.setattr(onnxruntime, "InferenceSession", broken)
    assert embedding.available(settings) is False
    assert embedding.available(settings) is False
    assert len(tries) == 1
    assert "failed to load (RuntimeError)" in caplog.text
    assert "opset 99" not in caplog.text
    with pytest.raises(FileNotFoundError):
        embedding.embed(settings, artwork(2, (300, 300)))
