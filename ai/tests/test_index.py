"""Index storage. The pure parts run anywhere; the rest needs the real services."""

import os

import cv2
import numpy as np
import pytest
from artlens_ai import build_index, crops, embedding, index
from artlens_ai.fingerprint import fingerprint
from artlens_ai.index import PHASH_BANDS, bands, point_id
from artlens_ai.settings import Settings
from helpers_ai import artwork

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")
# build_index counts when the ArtLens-1 model is not downloaded, as in CI.
NO_MODEL = {
    "embeddings_indexed": 0,
    "embeddings_failed": 0,
    "crops_indexed": 0,
    "crops_too_small": 0,
    "crops_failed": 0,
}


def test_point_id_is_stable_and_unique_per_artwork():
    assert point_id("met:1") == point_id("met:1")
    assert point_id("met:1") != point_id("met:2")
    assert point_id("met:1") != point_id("aic:1")


def test_bands_split_the_hash_and_match_for_an_identical_hash():
    assert len(bands(0)) == PHASH_BANDS
    assert bands(12345) == bands(12345)
    assert set(bands(0)) & set(bands(2**64 - 1)) == set()


def test_a_one_bit_difference_still_shares_most_bands():
    shared = set(bands(0xFFFF_FFFF_FFFF_FFFF)) & set(bands(0xFFFF_FFFF_FFFF_FFFE))
    assert len(shared) == PHASH_BANDS - 1


@pytest.fixture
def services(tmp_path, monkeypatch):
    """Point every part of the index at throwaway names.

    Collections and Valkey keys are all renamed, so these tests can never read, overwrite
    or delete the real index, the real visual words, or the real pHash store.
    """
    settings = Settings(data_dir=tmp_path)
    client = index.qdrant(settings)
    cache = index.valkey(settings)
    monkeypatch.setattr(index, "COLLECTION", "artworks_test")
    monkeypatch.setattr(index, "WORDS_COLLECTION", "artwork_words_test")
    monkeypatch.setattr(index, "LOWRES_WORDS_COLLECTION", "artwork_words_lowres_test")
    monkeypatch.setattr(index, "EMBEDDINGS_COLLECTION", "artwork_embeddings_test")
    monkeypatch.setattr(index, "CROPS_COLLECTION", "artwork_crops_test")
    monkeypatch.setattr(index, "PHASH_PREFIX", "phash-test")

    def clean() -> None:
        for collection in (
            index.COLLECTION,
            index.WORDS_COLLECTION,
            index.LOWRES_WORDS_COLLECTION,
            index.EMBEDDINGS_COLLECTION,
            index.CROPS_COLLECTION,
        ):
            if client.collection_exists(collection):
                client.delete_collection(collection)
        for key in cache.scan_iter("phash-test:*", count=1000):
            cache.delete(key)

    clean()
    index.ensure_collection(client)
    yield settings, client, cache
    clean()


@integration
def test_stored_artwork_is_findable_and_its_keypoints_come_back(services):
    settings, client, cache = services
    image = artwork(1, (600, 500))
    print_ = fingerprint(image)
    index.store(client, cache, settings, "met:1", print_)

    hits = index.search_vectors(client, print_, 10)
    assert [artwork_id for artwork_id, _, _ in hits] == ["met:1"]
    skeleton_score = hits[0][1]
    assert skeleton_score > 0.99

    stored = index.load_keypoints(settings, "met:1")
    assert stored.points.shape == print_.keypoints.shape
    assert stored.descriptors.shape == print_.descriptors.shape
    assert stored.size == print_.size
    assert index.indexed_ids(client) == {"met:1"}


@integration
def test_storing_the_same_artwork_twice_replaces_it(services):
    settings, client, cache = services
    print_ = fingerprint(artwork(2, (600, 500)))
    index.store(client, cache, settings, "met:2", print_)
    index.store(client, cache, settings, "met:2", print_)
    assert client.count(index.COLLECTION).count == 1


@integration
def test_phash_lookup_finds_an_identical_image_and_ignores_a_different_one(services):
    settings, client, cache = services
    first = fingerprint(artwork(3, (600, 500)))
    index.store(client, cache, settings, "met:3", first)
    assert index.phash_lookup(cache, first.phash) == ["met:3"]
    second = fingerprint(artwork(4, (600, 500)))
    assert "met:3" not in index.phash_lookup(cache, second.phash)


@integration
def test_similar_by_words_ranks_the_others_and_leaves_the_artwork_itself_out(services):
    _, client, _ = services
    index.ensure_words_collection(client)
    shared, few, none = np.array([1, 2]), np.array([2, 3]), np.array([8, 9])
    half = np.array([0.5, 0.5], np.float32)
    index.store_words(client, [("aic:1", shared, half), ("aic:2", shared, half), ("aic:3", few, half)])
    index.store_words(client, [("aic:4", none, half)])

    found = index.similar_by_words(client, ["aic:1", "aic:4"], limit=5)

    assert found == {"aic:1": ["aic:2", "aic:3"], "aic:4": []}


@integration
def test_a_removed_artwork_is_gone_from_every_store_and_the_others_stay(services):
    settings, client, cache = services
    index.ensure_words_collection(client)
    first, second = fingerprint(artwork(5, (600, 500))), fingerprint(artwork(6, (600, 500)))
    for artwork_id, print_ in (("aic:5", first), ("aic:6", second)):
        index.store(client, cache, settings, artwork_id, print_)
        index.store_words(client, [(artwork_id, np.array([1, 2]), np.array([0.5, 0.5], np.float32))])

    index.remove(client, cache, settings, "aic:5")

    assert index.indexed_ids(client) == {"aic:6"}
    assert index.indexed_ids(client, index.WORDS_COLLECTION) == {"aic:6"}
    assert index.phash_lookup(cache, first.phash) == []
    assert cache.hget(index.phash_values_key(), "aic:5") is None
    assert index.load_keypoints(settings, "aic:5") is None
    assert index.phash_lookup(cache, second.phash) == ["aic:6"]
    assert index.load_keypoints(settings, "aic:6") is not None


@integration
def test_removing_twice_or_removing_an_artwork_never_indexed_is_harmless(services):
    settings, client, cache = services
    index.store(client, cache, settings, "aic:7", fingerprint(artwork(7, (600, 500))))
    index.remove(client, cache, settings, "aic:7")
    index.remove(client, cache, settings, "aic:7")
    index.remove(client, cache, settings, "aic:never")
    assert index.indexed_ids(client) == set()


@integration
def test_missing_keypoints_return_none(services):
    settings, _, _ = services
    assert index.load_keypoints(settings, "met:nothing") is None


class FakeConnection:
    """Stands in for the catalog queries build_index makes. Rows are (id, image path, title)."""

    def __init__(self, rows: list[tuple[str, str, str]]):
        self.rows, self.width = rows, 3

    def execute(self, sql, *_):
        self.width = 3 if "id, image_path, title" in sql else 2
        return self

    def fetchall(self):
        return [row[: self.width] for row in self.rows]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def catalog(services, monkeypatch, tmp_path):
    """Write synthetic artworks to disk and point build_index at them."""
    import cv2

    _, client, cache = services

    def arrange(seeds: list[int], broken: bool = False) -> list[str]:
        rows = []
        for seed in seeds:
            path = tmp_path / "images" / "met" / f"{seed}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            if broken:
                path.write_bytes(b"not an image")
            else:
                cv2.imwrite(str(path), artwork(seed, (600, 500)))
            rows.append((f"met:{seed}", f"images/met/{seed}.jpg", f"Title {seed}"))
        monkeypatch.setattr(build_index, "connect", lambda settings: FakeConnection(rows))
        monkeypatch.setattr(build_index.index, "qdrant", lambda settings: client)
        monkeypatch.setattr(build_index.index, "valkey", lambda settings: cache)
        # The fake catalog cannot run migrations; record the links instead of saving them.
        monkeypatch.setattr(
            build_index, "save_duplicates", lambda settings, groups, parts: saved.append((groups, parts))
        )
        return [row[0] for row in rows]

    saved: list[tuple[dict[str, str], dict[str, str]]] = []
    arrange.saved = saved

    return arrange


@integration
def test_build_index_is_resumable(services, catalog):
    settings, client, _ = services
    # Three artworks, not one: with a single artwork every word is in "every" artwork, so
    # tf-idf rightly gives all of them zero weight.
    catalog([5, 6, 7])
    first = build_index.run(settings, words=64)
    no_duplicates = {"duplicate_groups": 0, "duplicate_artworks": 0, "part_artworks": 0}
    small = {"lowres_indexed": 3, "lowres_failed": 0} | NO_MODEL
    assert (
        first == {"indexed": 3, "skipped": 0, "failed": 0, "words_indexed": 3, "words_empty": 0} | small | no_duplicates
    )
    # Second pass: fingerprints, words and small references are all there, so nothing is rewritten.
    second = build_index.run(settings, words=64)
    small = {"lowres_indexed": 0, "lowres_failed": 0} | NO_MODEL
    assert (
        second
        == {"indexed": 0, "skipped": 3, "failed": 0, "words_indexed": 0, "words_empty": 0} | small | no_duplicates
    )
    assert client.count(index.COLLECTION).count == 3
    assert client.count(index.WORDS_COLLECTION).count == 3
    assert client.count(index.LOWRES_WORDS_COLLECTION).count == 3
    assert all(index.load_lowres_keypoints(settings, f"met:{n}") is not None for n in (5, 6, 7))


@integration
def test_build_index_saves_the_groups_and_the_part_links_it_found(services, catalog, monkeypatch):
    settings, _, _ = services
    catalog([5, 6, 7])
    found = {"met:5": "met:5", "met:6": "met:5"}, {"met:7": "met:5"}
    given = []
    monkeypatch.setattr(build_index.duplicates, "find", lambda *args: given.extend(args[3:]) or found)
    counts = build_index.run(settings, words=64)
    assert given == [
        {f"met:{n}": f"images/met/{n}.jpg" for n in (5, 6, 7)},
        {f"met:{n}": f"Title {n}" for n in (5, 6, 7)},
    ]
    assert catalog.saved == [found]
    assert (counts["duplicate_groups"], counts["duplicate_artworks"], counts["part_artworks"]) == (1, 2, 1)


@integration
def test_build_index_counts_an_unreadable_file_as_failed_and_carries_on(services, catalog):
    settings, _, _ = services
    catalog([9], broken=True)
    assert build_index.run(settings, words=64) == {
        "indexed": 0,
        "skipped": 0,
        "failed": 1,
        "words_indexed": 0,
        "words_empty": 0,
        "lowres_indexed": 0,
        "lowres_failed": 0,
        "embeddings_indexed": 0,
        "embeddings_failed": 0,
        "crops_indexed": 0,
        "crops_too_small": 0,
        "crops_failed": 0,
        "duplicate_groups": 0,
        "duplicate_artworks": 0,
        "part_artworks": 0,
    }


@integration
def test_visual_words_find_each_artwork_from_a_phone_like_view(services, catalog):
    from artlens_ai import views, vocabulary
    from artlens_ai.fingerprint import fingerprint

    settings, client, _ = services
    ids = catalog([11, 12, 13, 14, 15, 16])
    build_index.run(settings, words=1024)
    model = vocabulary.load(vocabulary.path(settings.data_dir))
    assert model is not None
    for number, artwork_id in enumerate(ids):
        image = artwork(11 + number, (600, 500))
        query = fingerprint(views.make(image, "angled", number))
        hits = index.search_words(client, *vocabulary.weights(query.descriptors, model), 5)
        assert hits[0][0] == artwork_id


@integration
def test_a_new_vocabulary_replaces_every_stored_word(services, catalog):
    from artlens_ai import vocabulary

    settings, client, _ = services
    catalog([21, 22, 23])
    build_index.run(settings, words=64)
    first = vocabulary.load(vocabulary.path(settings.data_dir))
    rebuilt = build_index.run(settings, rebuild_vocabulary=True, words=32)
    # Words from the old vocabulary are meaningless now, so all three were re-stored.
    assert rebuilt["words_indexed"] == 3
    assert client.count(index.WORDS_COLLECTION).count == 3
    assert vocabulary.load(vocabulary.path(settings.data_dir)).size != first.size


@integration
def test_tests_leave_the_real_pHash_store_alone(services):
    _, _, cache = services
    print_ = fingerprint(artwork(31, (600, 500)))
    index.store(services[1], cache, services[0], "met:31", print_)
    assert cache.hexists("phash-test:value", "met:31")
    assert not cache.hexists("phash:value", "met:31")


@integration
def test_keypoint_files_store_uint8_descriptors(services):
    settings, client, cache = services
    print_ = fingerprint(artwork(41, (600, 500)))
    index.store(client, cache, settings, "met:41", print_)
    stored = index.load_keypoints(settings, "met:41")
    assert stored.descriptors.dtype == np.uint8
    assert np.array_equal(stored.descriptors, print_.descriptors)


@integration
def test_an_old_float32_keypoint_file_still_loads(services):
    settings, _, _ = services
    print_ = fingerprint(artwork(42, (600, 500)))
    path = index.keypoint_path(settings, "met:42")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path, points=print_.keypoints, descriptors=print_.descriptors.astype(np.float32), size=np.array(print_.size)
    )
    stored = index.load_keypoints(settings, "met:42")
    assert stored.descriptors.dtype == np.float32
    assert np.array_equal(stored.descriptors, print_.descriptors.astype(np.float32))


def test_keypoints_are_saved_uncompressed_and_round_trip(tmp_path):
    settings = Settings(data_dir=tmp_path)
    print_ = fingerprint(artwork(43, (600, 500)))
    path = index.keypoint_path(settings, "met:43")
    index.save_keypoints(path, print_.keypoints, print_.descriptors, print_.size)
    with np.load(path) as data:
        assert all(info.compress_type == 0 for info in data.zip.infolist())
    stored = index.load_keypoints(settings, "met:43")
    assert np.array_equal(stored.points, print_.keypoints)
    assert np.array_equal(stored.descriptors, print_.descriptors)
    assert stored.size == print_.size
    assert list(path.parent.iterdir()) == [path]  # no partial file left behind


def test_older_compressed_files_are_rewritten_uncompressed_with_the_same_content(tmp_path):
    settings = Settings(data_dir=tmp_path)
    old = fingerprint(artwork(44, (600, 500)))
    new = fingerprint(artwork(45, (600, 500)))
    old_path, new_path = index.keypoint_path(settings, "met:44"), index.keypoint_path(settings, "aic:45")
    old_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(old_path, points=old.keypoints, descriptors=old.descriptors, size=np.array(old.size))
    index.save_keypoints(new_path, new.keypoints, new.descriptors, new.size)

    assert index.uncompress_keypoints(settings) == 1
    assert index.uncompress_keypoints(settings) == 0  # nothing left to do
    with np.load(old_path) as data:
        assert all(info.compress_type == 0 for info in data.zip.infolist())
    stored = index.load_keypoints(settings, "met:44")
    assert np.array_equal(stored.descriptors, old.descriptors)
    assert stored.size == old.size


def test_uncompressing_an_empty_data_folder_does_nothing(tmp_path):
    assert index.uncompress_keypoints(Settings(data_dir=tmp_path)) == 0


def test_a_small_reference_is_saved_at_384_px_and_loads_back(tmp_path):
    settings = Settings(data_dir=tmp_path)
    descriptors = index.store_lowres(settings, "met:46", artwork(46, (900, 1200)))
    stored = index.load_lowres_keypoints(settings, "met:46")
    assert max(stored.size) == 384
    assert 0 < len(stored.points) <= 1000
    assert np.array_equal(stored.descriptors, descriptors)
    assert index.lowres_keypoint_path(settings, "met:46").parent.name == "met"
    assert index.load_keypoints(settings, "met:46") is None  # kept apart from the main keypoints


def test_a_missing_small_reference_loads_as_none(tmp_path):
    assert index.load_lowres_keypoints(Settings(data_dir=tmp_path), "met:none") is None


@integration
def test_small_reference_words_live_in_their_own_collection_and_are_removed_with_the_artwork(services):
    settings, client, cache = services
    index.ensure_words_collection(client)
    index.ensure_words_collection(client, collection=index.LOWRES_WORDS_COLLECTION)
    index.store(client, cache, settings, "aic:8", fingerprint(artwork(8, (600, 500))))
    index.store_lowres(settings, "aic:8", artwork(8, (600, 500)))
    words = (np.array([3, 4]), np.array([0.5, 0.5], np.float32))
    index.store_words(client, [("aic:8", *words)], index.LOWRES_WORDS_COLLECTION)
    assert index.indexed_ids(client, index.LOWRES_WORDS_COLLECTION) == {"aic:8"}
    assert index.indexed_ids(client, index.WORDS_COLLECTION) == set()
    assert [a for a, _ in index.search_words(client, *words, 5, index.LOWRES_WORDS_COLLECTION)] == ["aic:8"]

    index.remove(client, cache, settings, "aic:8")

    assert index.indexed_ids(client, index.LOWRES_WORDS_COLLECTION) == set()
    assert index.load_lowres_keypoints(settings, "aic:8") is None


@integration
def test_recreating_the_small_reference_words_empties_only_that_collection(services):
    _, client, _ = services
    index.ensure_words_collection(client)
    index.ensure_words_collection(client, collection=index.LOWRES_WORDS_COLLECTION)
    item = ("aic:9", np.array([1]), np.array([1.0], np.float32))
    index.store_words(client, [item])
    index.store_words(client, [item], index.LOWRES_WORDS_COLLECTION)
    assert index.ensure_words_collection(client, recreate=True, collection=index.LOWRES_WORDS_COLLECTION) is True
    assert index.indexed_ids(client, index.LOWRES_WORDS_COLLECTION) == set()
    assert index.indexed_ids(client, index.WORDS_COLLECTION) == {"aic:9"}


# ---------- ArtLens-1 embeddings (#238) ----------


def unit(seed: int) -> np.ndarray:
    vector = np.random.default_rng(seed).standard_normal(embedding.DIM).astype(np.float32)
    return vector / np.linalg.norm(vector)


@integration
def test_embeddings_are_found_nearest_first_and_removed_with_the_artwork(services):
    settings, client, cache = services
    assert index.ensure_embeddings_collection(client) is True
    assert index.ensure_embeddings_collection(client) is False
    index.store(client, cache, settings, "aic:1", fingerprint(artwork(1, (600, 500))))
    index.store_embeddings(client, [("aic:1", unit(1)), ("aic:2", unit(2))])
    found = index.search_embeddings(client, unit(2), 2)
    assert [artwork_id for artwork_id, _ in found] == ["aic:2", "aic:1"]
    assert found[0][1] == pytest.approx(1.0, abs=1e-4)

    index.remove(client, cache, settings, "aic:2")

    assert index.indexed_ids(client, index.EMBEDDINGS_COLLECTION) == {"aic:1"}


@integration
def test_recreating_the_embeddings_empties_only_that_collection(services):
    _, client, _ = services
    index.ensure_embeddings_collection(client)
    index.ensure_words_collection(client)
    index.store_embeddings(client, [("aic:3", unit(3))])
    index.store_words(client, [("aic:3", np.array([1]), np.array([1.0], np.float32))])
    assert index.ensure_embeddings_collection(client, recreate=True) is True
    assert index.indexed_ids(client, index.EMBEDDINGS_COLLECTION) == set()
    assert index.indexed_ids(client, index.WORDS_COLLECTION) == {"aic:3"}


@pytest.fixture
def fake_model(monkeypatch):
    """ArtLens-1 'loaded': each image's vector comes from its pixels, so the same picture is closest."""

    def embed(settings, image):
        small = cv2.resize(image, (16, 8), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()[: embedding.DIM]
        small -= small.mean()
        return small / np.linalg.norm(small)

    monkeypatch.setattr(embedding, "available", lambda settings: True)
    monkeypatch.setattr(embedding, "embed", embed)


@integration
def test_build_index_stores_every_embedding_and_resumes(services, catalog, fake_model):
    settings, client, _ = services
    catalog([5, 6, 7])
    assert build_index.run(settings, words=64)["embeddings_indexed"] == 3
    assert build_index.run(settings, words=64)["embeddings_indexed"] == 0
    assert index.indexed_ids(client, index.EMBEDDINGS_COLLECTION) == {"met:5", "met:6", "met:7"}
    assert build_index.run(settings, rebuild=True, words=64)["embeddings_indexed"] == 3


@integration
def test_build_index_counts_an_artwork_it_cannot_embed_and_carries_on(services, catalog, fake_model, monkeypatch):
    settings, _, _ = services
    catalog([5, 6, 7])

    def embed(settings, image):
        raise RuntimeError("bad")

    monkeypatch.setattr(embedding, "embed", embed)
    counts = build_index.run(settings, words=64)
    assert (counts["indexed"], counts["embeddings_indexed"], counts["embeddings_failed"]) == (3, 0, 3)


@integration
@pytest.mark.parametrize("model", [True, False], ids=["artlens", "words-alone"])
def test_search_finds_a_phone_view_with_and_without_artlens(services, catalog, monkeypatch, request, model):
    from artlens_ai import search, views
    from helpers_ai import jpeg

    settings, client, cache = services
    catalog([5, 6, 7])
    if model:
        request.getfixturevalue("fake_model")  # each picture's vector is nearest its own artwork's
    build_index.run(settings, words=64)
    monkeypatch.setattr(search, "_ready_checked_at", -search.READY_CHECK_S)
    monkeypatch.setattr(search, "_ready", False)
    vectors = []
    real_embedded = search._embedded
    monkeypatch.setattr(search, "_embedded", lambda *a: vectors.append(real_embedded(*a)) or vectors[-1])
    view = views.make(artwork(6, (600, 500)), "angled", 1)
    result = search.search(jpeg(view), settings, client, cache)
    assert (result.status, result.artwork_id) == ("match", "met:6")
    assert client.collection_exists(index.EMBEDDINGS_COLLECTION) is model
    assert (vectors[0] is not None) is model
    assert search._ready is model
    assert result.route.startswith("words") and ("artlens" in result.route) is model
    if model:
        assert index.search_embeddings(client, vectors[0], 1)[0][0] == "met:6"


# ---------- ArtLens-1 crop vectors (#268) ----------


@integration
def test_crops_are_found_one_entry_per_artwork_at_its_best_crop(services):
    _, client, _ = services
    assert index.ensure_crops_collection(client) is True
    assert index.ensure_crops_collection(client) is False
    index.store_crops(client, [("aic:1", [unit(10), unit(11), unit(12)]), ("aic:2", [unit(20), unit(21)])])
    found = index.search_crops(client, unit(11), 5)
    assert [artwork_id for artwork_id, _ in found] == ["aic:1", "aic:2"]
    assert found[0][1] == pytest.approx(1.0, abs=1e-4)
    assert index.indexed_ids(client, index.CROPS_COLLECTION) == {"aic:1", "aic:2"}


@integration
def test_storing_an_artworks_crops_again_replaces_them(services):
    _, client, _ = services
    index.ensure_crops_collection(client)
    index.store_crops(client, [("aic:1", [unit(1), unit(2)])])
    index.store_crops(client, [("aic:1", [unit(3), unit(4)])])
    assert client.count(index.CROPS_COLLECTION, exact=True).count == 2
    assert index.search_crops(client, unit(3), 1)[0][1] == pytest.approx(1.0, abs=1e-4)


@integration
def test_each_store_holds_whole_artworks_only(services, monkeypatch):
    _, client, _ = services
    index.ensure_crops_collection(client)
    sizes = []
    real = client.upsert

    def upsert(collection, points, wait):
        sizes.append(len(points))
        return real(collection, points=points, wait=wait)

    monkeypatch.setattr(client, "upsert", upsert)
    monkeypatch.setattr(index, "WORDS_BATCH", 5)
    index.store_crops(client, [(f"aic:{n}", [unit(n * 10 + c) for c in range(3)]) for n in range(1, 4)])
    assert sizes == [3, 3, 3]


@integration
def test_removing_an_artwork_removes_all_its_crops(services):
    settings, client, cache = services
    index.ensure_crops_collection(client)
    index.store(client, cache, settings, "aic:1", fingerprint(artwork(1, (600, 500))))
    index.store_crops(client, [("aic:1", [unit(1), unit(2)]), ("aic:2", [unit(3)])])
    index.remove(client, cache, settings, "aic:1")
    assert index.indexed_ids(client, index.CROPS_COLLECTION) == {"aic:2"}


@integration
def test_build_index_stores_every_artworks_crops_and_resumes(services, catalog, fake_model):
    settings, client, _ = services
    catalog([5, 6, 7])
    assert build_index.run(settings, words=64)["crops_indexed"] == 3
    assert build_index.run(settings, words=64)["crops_indexed"] == 0
    assert client.count(index.CROPS_COLLECTION, exact=True).count == 3 * crops.CROP_COUNT
    assert build_index.run(settings, rebuild=True, words=64)["crops_indexed"] == 3


@integration
def test_removing_one_artworks_crops_leaves_the_others(services):
    _, client, _ = services
    index.ensure_crops_collection(client)
    index.store_crops(client, [("aic:1", [unit(1), unit(2)]), ("aic:2", [unit(3)])])
    index.remove_crops(client, "aic:1")
    assert index.indexed_ids(client, index.CROPS_COLLECTION) == {"aic:2"}
