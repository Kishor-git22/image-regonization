"""Index storage. The pure parts run anywhere; the rest needs the real services."""

import os

import pytest
from artlens_ai import build_index, index
from artlens_ai.fingerprint import fingerprint
from artlens_ai.index import PHASH_BANDS, bands, point_id
from artlens_ai.settings import Settings
from helpers_ai import artwork

integration = pytest.mark.skipif(
    os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services"
)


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
def services(tmp_path):
    """Point the index at a throwaway collection and key prefix."""
    settings = Settings(data_dir=tmp_path)
    client = index.qdrant(settings)
    cache = index.valkey(settings)
    collection = "artworks_test"
    original = index.COLLECTION
    index.COLLECTION = collection
    if client.collection_exists(collection):
        client.delete_collection(collection)
    index.ensure_collection(client)
    for key in [*bands(0), "phash:value"]:
        cache.delete(key)
    yield settings, client, cache
    client.delete_collection(collection)
    index.COLLECTION = original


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

    points, descriptors = index.load_keypoints(settings, "met:1")
    assert points.shape == print_.keypoints.shape
    assert descriptors.shape == print_.descriptors.shape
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
def test_missing_keypoints_return_none(services):
    settings, _, _ = services
    assert index.load_keypoints(settings, "met:nothing") is None


@integration
def test_build_index_is_resumable(services, monkeypatch, tmp_path):
    settings, client, cache = services
    image_path = tmp_path / "images" / "met" / "1.jpg"
    image_path.parent.mkdir(parents=True)
    import cv2

    cv2.imwrite(str(image_path), artwork(5, (600, 500)))

    class FakeConnection:
        def execute(self, *_):
            return self

        def fetchall(self):
            return [("met:1", "images/met/1.jpg")]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(build_index, "connect", lambda settings: FakeConnection())
    monkeypatch.setattr(build_index.index, "qdrant", lambda settings: client)
    monkeypatch.setattr(build_index.index, "valkey", lambda settings: cache)

    assert build_index.run(settings) == {"indexed": 1, "skipped": 0, "failed": 0}
    # Second pass: already indexed, so it is skipped rather than written again.
    assert build_index.run(settings) == {"indexed": 0, "skipped": 1, "failed": 0}
    assert client.count(index.COLLECTION).count == 1


@integration
def test_build_index_counts_an_unreadable_file_as_failed_and_carries_on(services, monkeypatch, tmp_path):
    settings, client, cache = services
    (tmp_path / "images" / "met").mkdir(parents=True)
    (tmp_path / "images" / "met" / "broken.jpg").write_bytes(b"not an image")

    class FakeConnection:
        def execute(self, *_):
            return self

        def fetchall(self):
            return [("met:broken", "images/met/broken.jpg")]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(build_index, "connect", lambda settings: FakeConnection())
    monkeypatch.setattr(build_index.index, "qdrant", lambda settings: client)
    monkeypatch.setattr(build_index.index, "valkey", lambda settings: cache)
    assert build_index.run(settings) == {"indexed": 0, "skipped": 0, "failed": 1}
