"""Crops of each catalogue artwork for ArtLens-1 (#268): the layout and the build step."""

import numpy as np
import pytest
from artlens_ai import build_index, crops


def test_there_are_five_half_crops_and_nine_third_crops():
    halves = [region for region in crops.REGIONS if region[2] == 0.5]
    thirds = [region for region in crops.REGIONS if region[2] == pytest.approx(1 / 3)]
    assert (len(halves), len(thirds), crops.CROP_COUNT) == (5, 9, 14)


def test_every_box_lies_inside_the_image_and_has_its_share_of_the_size():
    for width, height in [(600, 400), (401, 997), (99, 99)]:
        for (x, y, w, h), (_, _, share_w, share_h) in zip(crops.boxes(width, height), crops.REGIONS, strict=True):
            assert x >= 0 and y >= 0 and x + w <= width and y + h <= height
            assert abs(w - share_w * width) <= 1 and abs(h - share_h * height) <= 1


def test_the_quarters_and_the_third_grid_cover_the_whole_image():
    width, height = 600, 450
    for group in (crops.boxes(width, height)[:4], crops.boxes(width, height)[5:]):
        covered = np.zeros((height, width), bool)
        for x, y, w, h in group:
            covered[y : y + h, x : x + w] = True
        assert covered.all()


def test_the_centre_crop_is_centred():
    x, y, w, h = crops.boxes(800, 600)[4]
    assert (x + w / 2, y + h / 2) == (400, 300)


def test_crops_cut_the_pixels_of_their_boxes():
    image = np.arange(300 * 200 * 3, dtype=np.uint32).reshape(300, 200, 3).astype(np.uint8)
    for crop, (x, y, w, h) in zip(crops.crops(image), crops.boxes(200, 300), strict=True):
        assert np.array_equal(crop, image[y : y + h, x : x + w])
        assert crop.flags["C_CONTIGUOUS"]


def test_an_image_too_small_to_crop_usefully_gets_no_crops():
    side = int(crops.MIN_CROP_SIDE * 3) - 1
    assert crops.crops(np.zeros((side, 500, 3), np.uint8)) == []
    assert len(crops.crops(np.zeros((crops.MIN_CROP_SIDE * 3, 500, 3), np.uint8))) == crops.CROP_COUNT


# ---------- build_index: the crop step ----------


@pytest.fixture
def crops_build(monkeypatch, tmp_path):
    rows = [(f"met:{n}", f"images/met/{n}.jpg") for n in range(1, 6)]
    stored: list[list[str]] = []
    recreated: list[bool] = []

    class Connection:
        def execute(self, sql):
            return self

        def fetchall(self):
            return rows

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def indexed_ids(client, collection=None):
        return client.cropped if collection == build_index.index.CROPS_COLLECTION else client.indexed

    monkeypatch.setattr(build_index, "connect", lambda settings: Connection())
    monkeypatch.setattr(build_index, "_read", lambda path: np.zeros((300, 300, 3), np.uint8))
    monkeypatch.setattr(build_index.index, "indexed_ids", indexed_ids)
    monkeypatch.setattr(build_index.index, "ensure_crops_collection", lambda c, recreate: recreated.append(recreate))
    monkeypatch.setattr(build_index.index, "store_crops", lambda client, items: stored.append([i for i, _ in items]))
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: True)
    monkeypatch.setattr(build_index.embedding, "embed", lambda settings, image: np.ones(3, np.float32))
    # Two artworks' crops per store.
    monkeypatch.setattr(build_index.index, "WORDS_BATCH", 2 * crops.CROP_COUNT)
    client = type("Client", (), {"indexed": {i for i, _ in rows}, "cropped": set()})()
    settings = type("S", (), {"data_dir": tmp_path})()
    return type("Build", (), {"client": client, "settings": settings, "stored": stored, "recreated": recreated})()


def test_every_artwork_gets_all_its_crop_vectors_in_batches(crops_build, monkeypatch):
    b = crops_build
    embedded = []

    def embed(settings, image):
        embedded.append(image.shape)
        return np.ones(3)

    monkeypatch.setattr(build_index.embedding, "embed", embed)
    counts = build_index.index_crops(b.settings, b.client, recreate=True)
    assert counts == {"crops_indexed": 5, "crops_too_small": 0, "crops_failed": 0}
    assert b.stored == [["met:1", "met:2"], ["met:3", "met:4"], ["met:5"]]
    assert len(embedded) == 5 * crops.CROP_COUNT
    assert b.recreated == [True]


def test_artworks_with_crops_already_or_not_indexed_are_skipped(crops_build):
    b = crops_build
    b.client.cropped = {"met:1", "met:2"}
    b.client.indexed = {"met:1", "met:2", "met:3", "met:5"}
    assert build_index.index_crops(b.settings, b.client)["crops_indexed"] == 2
    assert b.stored == [["met:3", "met:5"]]


def test_without_the_model_no_crops_are_stored_and_it_says_why(crops_build, monkeypatch, caplog):
    b = crops_build
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: False)
    assert build_index.index_crops(b.settings, b.client)["crops_indexed"] == 0
    assert "make model" in caplog.text
    assert b.stored == b.recreated == []


def test_an_image_too_small_to_crop_is_counted_and_gets_none(crops_build, monkeypatch):
    b = crops_build
    monkeypatch.setattr(build_index, "_read", lambda path: np.zeros((20, 20, 3), np.uint8))
    counts = build_index.index_crops(b.settings, b.client)
    assert counts == {"crops_indexed": 0, "crops_too_small": 5, "crops_failed": 0}
    assert b.stored == []


def test_an_artwork_that_cannot_be_cropped_is_counted_and_the_rest_carry_on(crops_build, monkeypatch):
    b = crops_build
    reads = iter([ValueError("bad file")] + [np.zeros((300, 300, 3), np.uint8)] * 4)

    def read(path):
        value = next(reads)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(build_index, "_read", read)
    counts = build_index.index_crops(b.settings, b.client)
    assert counts == {"crops_indexed": 4, "crops_too_small": 0, "crops_failed": 1}
