"""The colour palette and skeleton drawing shown for uploaded artworks, and indexing one artwork."""

import cv2
import numpy as np
import pytest
from artlens_ai import appearance, build_index


def two_colours() -> np.ndarray:
    """A blue picture (BGR) with a yellow square covering a third of it."""
    image = np.zeros((300, 400, 3), np.uint8)
    image[:] = (200, 80, 40)  # blue in BGR
    image[50:250, 100:300] = (30, 220, 220)  # yellow in BGR
    return image


def test_the_palette_lists_real_colours_biggest_first():
    colours = appearance.palette_colours(two_colours())
    assert [c["hex"] for c in colours] == ["#2850c8", "#dcdc1e"]
    assert colours[0]["share"] == pytest.approx(2 / 3, abs=0.01)
    assert sum(c["share"] for c in colours) == pytest.approx(1.0, abs=0.01)


def test_the_palette_is_the_same_every_time():
    image = np.random.default_rng(1).integers(0, 256, (120, 160, 3), dtype=np.uint8)
    assert appearance.palette_colours(image) == appearance.palette_colours(image)


def test_the_palette_has_at_most_five_colours_and_drops_specks():
    image = np.random.default_rng(2).integers(0, 256, (120, 160, 3), dtype=np.uint8)
    assert 1 <= len(appearance.palette_colours(image)) <= appearance.PALETTE_COLOURS
    speck = two_colours()
    speck[0:3, 0:3] = (255, 255, 255)  # 9 pixels of 120,000
    assert len(appearance.palette_colours(speck)) == 2


def test_a_one_colour_picture_has_one_colour():
    image = np.full((50, 50, 3), (10, 20, 30), np.uint8)
    assert appearance.palette_colours(image) == [{"hex": "#1e140a", "share": 1.0}]


def _decode(png: bytes) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)


def test_the_skeleton_draws_the_edges_dark_on_white():
    drawing = _decode(appearance.skeleton_png(two_colours()))
    assert drawing.shape == (300, 400)
    assert drawing[150, 50] == 255  # inside a plain area: white paper
    assert drawing[150, 99:102].min() == 0  # the square's left edge: a dark line
    assert (drawing == 0).mean() < 0.1  # mostly paper, not ink


def test_a_plain_picture_has_an_empty_skeleton():
    assert _decode(appearance.skeleton_png(np.full((80, 80, 3), 128, np.uint8))).min() == 255


def test_big_pictures_are_drawn_at_most_1024_pixels():
    big = cv2.resize(two_colours(), (3000, 2000), interpolation=cv2.INTER_NEAREST)
    assert max(_decode(appearance.skeleton_png(big)).shape) == 1024


# ---------- indexing one new artwork ----------


@pytest.fixture
def calls(monkeypatch):
    seen = {"store": [], "words": [], "lowres_words": []}
    monkeypatch.setattr(build_index.index, "ensure_collection", lambda client: None)
    monkeypatch.setattr(build_index.index, "remove_crops", lambda client, artwork_id: None)
    monkeypatch.setattr(build_index.index, "ensure_words_collection", lambda client, collection=None: None)
    monkeypatch.setattr(
        build_index.index, "store", lambda client, cache, settings, artwork_id, print_: seen["store"].append(artwork_id)
    )

    def store_words(client, items, collection=None):
        key = "lowres_words" if collection == build_index.index.LOWRES_WORDS_COLLECTION else "words"
        seen[key].extend(item[0] for item in items)

    monkeypatch.setattr(build_index.index, "store_words", store_words)
    return seen


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "art.jpg"
    rng = np.random.default_rng(3)
    cv2.imwrite(str(path), rng.integers(0, 256, (400, 400, 3), dtype=np.uint8))
    return path


def test_a_new_artwork_gets_its_fingerprint_and_words(monkeypatch, calls, photo, tmp_path):
    class Model:
        pass

    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: Model())
    monkeypatch.setattr(
        build_index.vocabulary, "weights", lambda descriptors, model: (np.array([1, 5]), np.array([0.6, 0.8]))
    )
    settings = type("S", (), {"data_dir": tmp_path})()
    assert build_index.index_one(settings, object(), object(), "gallery:abc", photo) is True
    assert calls == {"store": ["gallery:abc"], "words": ["gallery:abc"], "lowres_words": ["gallery:abc"]}
    # A gallery upload gets its small reference too, so poor-camera photos of it can match.
    assert build_index.index.load_lowres_keypoints(settings, "gallery:abc") is not None


def test_without_a_vocabulary_only_the_fingerprint_is_stored(monkeypatch, calls, photo, tmp_path):
    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: None)
    settings = type("S", (), {"data_dir": tmp_path})()
    assert build_index.index_one(settings, object(), object(), "gallery:abc", photo) is False
    assert calls == {"store": ["gallery:abc"], "words": [], "lowres_words": []}


def test_an_artwork_with_no_keypoints_stores_no_words(monkeypatch, calls, photo, tmp_path):
    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: object())
    monkeypatch.setattr(build_index.vocabulary, "weights", lambda descriptors, model: (np.zeros(0), np.zeros(0)))
    settings = type("S", (), {"data_dir": tmp_path})()
    assert build_index.index_one(settings, object(), object(), "gallery:abc", photo) is False
    assert calls["words"] == []


def test_shapes_that_differ_only_in_colour_are_drawn():
    # Red and green of about the same lightness: invisible to a lightness-only edge finder.
    image = np.zeros((200, 200, 3), np.uint8)
    image[:] = cv2.cvtColor(np.uint8([[[60, 180, 160]]]), cv2.COLOR_LAB2BGR)[0, 0]
    image[50:150, 50:150] = cv2.cvtColor(np.uint8([[[60, 80, 160]]]), cv2.COLOR_LAB2BGR)[0, 0]
    drawing = _decode(appearance.skeleton_png(image))
    assert drawing[100, 48:53].min() == 0


@pytest.fixture
def with_artlens_upload(monkeypatch, tmp_path):
    """index_one with the model: records what is stored and removed, in order."""
    events = []
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: True)
    monkeypatch.setattr(build_index.embedding, "embed", lambda settings, image: np.ones(3, np.float32))
    monkeypatch.setattr(build_index.index, "ensure_embeddings_collection", lambda client: None)
    monkeypatch.setattr(
        build_index.index, "store_embeddings", lambda client, items: events.extend(("embedding", *i) for i in items)
    )
    monkeypatch.setattr(
        build_index.index, "remove_crops", lambda client, artwork_id: events.append(("remove", artwork_id))
    )
    monkeypatch.setattr(build_index.index, "ensure_crops_collection", lambda client: None)
    monkeypatch.setattr(
        build_index.index, "store_crops", lambda client, items: events.extend(("crops", a, len(v)) for a, v in items)
    )
    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: None)
    return type("Upload", (), {"events": events, "settings": type("S", (), {"data_dir": tmp_path})()})()


def test_with_artlens_a_new_artwork_gets_its_embedding_too(calls, with_artlens_upload, photo):
    u = with_artlens_upload
    build_index.index_one(u.settings, object(), object(), "gallery:abc", photo)
    embedding_event = next(e for e in u.events if e[0] == "embedding")
    assert (embedding_event[1], list(embedding_event[2])) == ("gallery:abc", [1, 1, 1])
    # Its crops too, so a zoomed photo of a new upload is found straight away (#268); any old
    # crops (a replaced image) go first, so they never answer for the new image.
    crop_events = [e for e in u.events if e[0] != "embedding"]
    assert crop_events == [("remove", "gallery:abc"), ("crops", "gallery:abc", build_index.crops.CROP_COUNT)]


def test_a_replacement_image_too_small_to_crop_keeps_no_old_crops(calls, with_artlens_upload, photo, monkeypatch):
    u = with_artlens_upload
    monkeypatch.setattr(build_index.crops, "crops", lambda image: [])
    build_index.index_one(u.settings, object(), object(), "gallery:abc", photo)
    assert [e for e in u.events if e[0] != "embedding"] == [("remove", "gallery:abc")]


def test_an_upload_whose_crops_fail_keeps_its_embedding_and_says_why(
    calls, with_artlens_upload, photo, monkeypatch, caplog
):
    u = with_artlens_upload

    def broken(settings, image):
        raise RuntimeError("onnx says no")

    monkeypatch.setattr(build_index, "_crop_vectors", broken)
    build_index.index_one(u.settings, object(), object(), "gallery:abc", photo)
    assert [e[0] for e in u.events] == ["remove", "embedding"]
    assert "gallery:abc crops failed: RuntimeError" in caplog.text


def test_without_artlens_a_new_artwork_stores_no_embedding(monkeypatch, calls, photo, tmp_path):
    monkeypatch.setattr(build_index.index, "store_embeddings", lambda client, items: pytest.fail("stored"))
    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: None)
    settings = type("S", (), {"data_dir": tmp_path})()
    assert build_index.index_one(settings, object(), object(), "gallery:abc", photo) is False


def test_an_upload_the_model_cannot_embed_is_still_indexed_by_words(monkeypatch, calls, photo, tmp_path):
    def broken(settings, image):
        raise RuntimeError("onnx says no")

    monkeypatch.setattr(build_index.embedding, "available", lambda settings: True)
    monkeypatch.setattr(build_index.embedding, "embed", broken)
    monkeypatch.setattr(build_index.index, "store_embeddings", lambda client, items: pytest.fail("stored"))
    monkeypatch.setattr(build_index.vocabulary, "load", lambda source: object())
    monkeypatch.setattr(
        build_index.vocabulary, "weights", lambda descriptors, model: (np.array([1, 5]), np.array([0.6, 0.8]))
    )
    settings = type("S", (), {"data_dir": tmp_path})()
    assert build_index.index_one(settings, object(), object(), "gallery:abc", photo) is True
    assert calls["words"] == ["gallery:abc"]


@pytest.fixture
def embeddings_build(monkeypatch, tmp_path):
    """index_embeddings over five catalogue rows, with fakes for Qdrant, the database and the model."""
    rows = [(f"met:{n}", f"images/{n}.jpg") for n in range(1, 6)]
    stored, recreated = [], []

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
        return client.embedded if collection == build_index.index.EMBEDDINGS_COLLECTION else client.indexed

    monkeypatch.setattr(build_index, "connect", lambda settings: Connection())
    monkeypatch.setattr(build_index, "_read", lambda path: np.zeros((4, 4, 3), np.uint8))
    monkeypatch.setattr(build_index.index, "indexed_ids", indexed_ids)
    monkeypatch.setattr(
        build_index.index, "ensure_embeddings_collection", lambda c, recreate: recreated.append(recreate)
    )
    monkeypatch.setattr(
        build_index.index, "store_embeddings", lambda client, items: stored.append([i for i, _ in items])
    )
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: True)
    monkeypatch.setattr(build_index.embedding, "embed", lambda settings, image: np.ones(3, np.float32))
    monkeypatch.setattr(build_index.index, "WORDS_BATCH", 2)
    client = type("Client", (), {"indexed": {i for i, _ in rows}, "embedded": set()})()
    settings = type("S", (), {"data_dir": tmp_path})()
    return type("Build", (), {"client": client, "settings": settings, "stored": stored, "recreated": recreated})()


def test_embeddings_are_stored_in_full_batches_then_the_rest(embeddings_build):
    b = embeddings_build
    counts = build_index.index_embeddings(b.settings, b.client, recreate=True)
    assert counts == {"embeddings_indexed": 5, "embeddings_failed": 0}
    assert b.stored == [["met:1", "met:2"], ["met:3", "met:4"], ["met:5"]]
    assert b.recreated == [True]


def test_embeddings_skip_artworks_done_already_or_not_indexed(embeddings_build):
    b = embeddings_build
    b.client.embedded = {"met:1", "met:2"}
    b.client.indexed = {"met:1", "met:2", "met:3", "met:5"}
    assert build_index.index_embeddings(b.settings, b.client)["embeddings_indexed"] == 2
    assert b.stored == [["met:3", "met:5"]]


def test_without_the_model_no_embeddings_are_stored_and_it_says_why(embeddings_build, monkeypatch, caplog):
    b = embeddings_build
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: False)
    assert build_index.index_embeddings(b.settings, b.client) == {"embeddings_indexed": 0, "embeddings_failed": 0}
    assert "make model" in caplog.text
    assert b.stored == b.recreated == []


def test_with_nothing_indexed_the_model_is_not_even_asked(embeddings_build, monkeypatch):
    b = embeddings_build
    b.client.indexed = set()
    monkeypatch.setattr(build_index.embedding, "available", lambda settings: pytest.fail("asked"))
    assert build_index.index_embeddings(b.settings, b.client) == {"embeddings_indexed": 0, "embeddings_failed": 0}


def test_an_artwork_that_cannot_be_embedded_is_counted_and_the_rest_carry_on(embeddings_build, monkeypatch):
    b = embeddings_build

    def embed(settings, image):
        if len(b.stored) == 0 and not getattr(embed, "failed", False):
            embed.failed = True
            raise RuntimeError("bad")
        return np.ones(3, np.float32)

    monkeypatch.setattr(build_index.embedding, "embed", embed)
    assert build_index.index_embeddings(b.settings, b.client) == {"embeddings_indexed": 4, "embeddings_failed": 1}
    assert b.stored == [["met:2", "met:3"], ["met:4", "met:5"]]
