"""The phone's artwork data file (#271): its format, its limits and its own check before writing."""

import json
import os
import re
import struct
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from artlens_ai import embedding, phone_catalogue, search, train, views
from helpers_ai import artwork

SHA = "a" * 64


def unit(count, dim=embedding.DIM, seed=1):
    vectors = np.random.default_rng(seed).normal(size=(count, dim)).astype(np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def ids(count):
    return [f"met:{number}" for number in range(count)]


def test_a_file_reads_back_as_it_was_packed():
    packed = phone_catalogue.pack(ids(5), unit(5), SHA)
    read = phone_catalogue.from_bytes(phone_catalogue.to_bytes(packed))
    assert (read.ids, read.model_sha256) == (ids(5), SHA)
    assert np.array_equal(read.numbers, packed.numbers)
    assert np.array_equal(read.scales, packed.scales)


@pytest.mark.parametrize("extra", range(4))
def test_the_layout_is_the_documented_one(extra):
    """What the app's reader relies on, worked out here without the module's own reader."""
    count, model = 3, SHA + "a" * extra  # four header lengths, so the padding is needed in three
    vectors = unit(count, 8)
    data = phone_catalogue.to_bytes(phone_catalogue.pack(ids(count), vectors, model))
    assert data[:8] == b"ARTLENS1"
    start = 12 + struct.unpack("<I", data[8:12])[0]
    assert start % 4 == 0
    assert json.loads(data[12:start]) == {
        "format": 1,
        "model_sha256": model,
        "count": count,
        "dim": 8,
        "ids": ids(count),
    }
    scales = struct.unpack(f"<{count}f", data[start : start + 4 * count])
    numbers = struct.unpack(f"{8 * count}b", data[start + 4 * count :])
    for row in range(count):
        found = [scales[row] * number for number in numbers[8 * row : 8 * row + 8]]
        assert found == pytest.approx(vectors[row].tolist(), abs=0.005)


def test_packing_hardly_moves_a_score():
    vectors, photos = unit(200), unit(50, seed=2)
    found = phone_catalogue.pack(ids(200), vectors, SHA).scores(photos)
    assert np.abs(found - photos @ vectors.T).max() < 0.005


@pytest.mark.parametrize(
    "names, vectors, message",
    [
        (["met:1"], unit(2), "1 ids for 2 vectors"),
        ([], np.empty((0, 4), np.float32), "0 ids"),
        (["met:1", "met:1"], unit(2), "listed twice"),
        (["met:1"], np.zeros((1, 4), np.float32), "empty or broken"),
        (["met:1"], np.array([[1, np.nan]], np.float32), "empty or broken"),
    ],
)
def test_a_bad_catalogue_is_not_packed(names, vectors, message):
    with pytest.raises(ValueError, match=message):
        phone_catalogue.pack(names, vectors, SHA)


def _file(header, body=b""):
    text = header if isinstance(header, bytes) else json.dumps(header).encode()
    return phone_catalogue.MAGIC + struct.pack("<I", len(text)) + text + body


GOOD = {"format": 1, "model_sha256": SHA, "count": 1, "dim": 4, "ids": ["met:1"]}
BODY = struct.pack("<f4b", 0.5, 1, 2, 3, 4)


def test_a_whole_file_is_accepted():
    assert phone_catalogue.from_bytes(_file(GOOD, BODY)).ids == ["met:1"]


@pytest.mark.parametrize(
    "change",
    [
        {"format": 2},
        {"format": True},
        {"count": 2},
        {"count": "1"},
        {"count": 1.0},
        {"count": 0, "ids": []},
        {"dim": 4.0},
        {"dim": -4},
        {"ids": "x"},
        {"ids": [1]},
        {"model_sha256": 5},
    ],
)
def test_a_file_with_a_wrong_header_is_refused(change):
    with pytest.raises(ValueError, match=r"header is broken|incomplete or of another format"):
        phone_catalogue.from_bytes(_file({**GOOD, **change}, BODY))


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"ARTLENS1",
        b"NOTARTLENS-------",
        _file(b"not json"),
        _file(b"[" * 100_000),
        _file([1, 2]),
        _file({"format": 1}),
        _file(GOOD, BODY[:-1]),
        _file(GOOD, BODY + b"x"),
        _file({**GOOD, "count": 2, "ids": ["met:1", "met:1"]}, struct.pack("<2f8b", 1, 1, *range(8))),
        *(_file(GOOD, struct.pack("<f4b", scale, 1, 2, 3, 4)) for scale in (0, -1, float("nan"), float("inf"))),
        phone_catalogue.MAGIC + struct.pack("<I", 2**32 - 1) + b"{}",
    ],
)
def test_a_broken_file_is_refused(data):
    with pytest.raises(ValueError):
        phone_catalogue.from_bytes(data)


@pytest.fixture
def images(tmp_path):
    folder = tmp_path / "data" / "images"
    for museum, count in (("met", 3), ("aic", 2), ("gallery", 1)):
        (folder / museum).mkdir(parents=True)
        for number in range(count):
            cv2.imwrite(str(folder / museum / f"{number}.jpg"), artwork(number + 10 * count))
    return folder


def test_a_gallerys_own_pictures_are_left_out(images):
    assert list(phone_catalogue.artworks(images)) == ["aic:0", "aic:1", "met:0", "met:1", "met:2"]


def test_a_folder_without_artworks_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no artworks"):
        phone_catalogue.artworks(tmp_path)


def test_a_worse_catalogue_has_problems():
    vectors = unit(20)
    good = phone_catalogue.pack(ids(20), vectors, SHA)
    expected = list(range(20))
    assert phone_catalogue.problems(good, vectors, expected, vectors) == []
    mixed = phone_catalogue.pack(ids(20), vectors[::-1].copy(), SHA)
    found = phone_catalogue.problems(mixed, vectors, expected, vectors)
    assert found[0] == "recognises 0 test photos, 20 before packing"
    assert "a score moved by" in found[1]


def picture_vector(ready):
    """A stand-in model: the picture itself, very small."""
    small = cv2.resize(ready.transpose(1, 2, 0), (8, 8), interpolation=cv2.INTER_AREA).ravel()
    return (small / np.linalg.norm(small)).astype(np.float32)


def test_the_test_photos_cover_every_view_and_are_the_same_each_time(images):
    pictures = phone_catalogue.artworks(images)
    expected, vectors = phone_catalogue.photo_vectors(picture_vector, pictures, 3)
    assert expected == [0] * 7 + [2] * 7 + [4] * 7
    assert len(vectors) == 3 * len(views.VIEW_TYPES)
    assert np.array_equal(vectors, phone_catalogue.photo_vectors(picture_vector, pictures, 3)[1])


@pytest.fixture
def run(images, monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(data), os.path.realpath(data)))
    monkeypatch.setattr(phone_catalogue, "load", lambda onnx: picture_vector)
    (data / "m.onnx").write_bytes(b"model")
    out = data / "models" / "catalogue.bin"

    def start(target=out):
        argv = ["phone_catalogue", "--onnx", str(data / "m.onnx"), "--images", str(images), "--out", str(target)]
        monkeypatch.setattr(sys, "argv", argv)
        phone_catalogue.main()

    return start, out


def test_the_command_writes_a_file_that_finds_each_artwork(run, images):
    start, out = run
    start()
    read = phone_catalogue.from_bytes(out.read_bytes())
    pictures = phone_catalogue.artworks(images)
    assert read.ids == list(pictures)
    assert read.model_sha256 == embedding.sha256(images.parent / "m.onnx")
    vectors = np.array([picture_vector(embedding.prepare(cv2.imread(str(path)))) for path in pictures.values()])
    assert read.scores(vectors).argmax(axis=1).tolist() == [0, 1, 2, 3, 4]
    assert [path.name for path in out.parent.iterdir()] == [out.name]


def test_nothing_is_written_when_recognition_gets_worse(run, monkeypatch):
    start, out = run
    monkeypatch.setattr(phone_catalogue, "problems", lambda *_: ["recognises 1 test photos, 2 before packing"])
    with pytest.raises(SystemExit, match="not written: recognises 1"):
        start()
    assert not out.parent.exists()


def test_an_unreadable_picture_stops_it(run, images):
    start, out = run
    (images / "met" / "9.jpg").write_bytes(b"not a picture")
    with pytest.raises(ValueError, match=r"9\.jpg can't be read"):
        start()
    assert not out.exists()


def test_an_existing_file_is_never_replaced(run):
    start, out = run
    out.parent.mkdir()
    out.write_bytes(b"old")
    with pytest.raises(SystemExit):
        start()
    assert out.read_bytes() == b"old"


def test_it_writes_only_in_the_data_folder(run, tmp_path):
    start, _ = run
    with pytest.raises(SystemExit):
        start(tmp_path / "elsewhere.bin")
    assert not (tmp_path / "elsewhere.bin").exists()


def test_the_models_vectors_are_unit_length_and_an_empty_one_is_an_error(monkeypatch):
    import onnxruntime

    answers = [np.full((1, 4), 2, np.float32), np.zeros((1, 4), np.float32)]

    class Session:
        def __init__(self, path, providers):
            assert (path, providers) == ("m.onnx", ["CPUExecutionProvider"])

        def run(self, names, given):
            assert given["pixel_values"].shape == (1, 3, 224, 224)
            return [answers.pop(0)]

    monkeypatch.setattr(onnxruntime, "InferenceSession", Session)
    embed = phone_catalogue.load("m.onnx")
    ready = np.zeros((3, 224, 224), np.float32)
    assert embed(ready).tolist() == [0.5] * 4
    with pytest.raises(ValueError, match="empty vector"):
        embed(ready)


def test_the_phone_is_as_strict_as_the_server():
    """The app's own copy of the sure rule: change both together."""
    app = (Path(__file__).parents[2] / "mobile/src/phoneScan.ts").read_text(encoding="utf-8")
    rule = {name: float(value) for name, value in re.findall(r"export const (SURE_\w+) = ([\d.]+);", app)}
    assert rule == {"SURE_SIMILARITY": search.FAST_SIMILARITY, "SURE_LEAD": search.FAST_MARGIN}
