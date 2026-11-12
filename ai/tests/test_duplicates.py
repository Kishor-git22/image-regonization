import os

import pytest
from artlens_ai import duplicates, index, views
from artlens_ai.catalog import Artwork, upsert
from artlens_ai.db import connect, migrate
from artlens_ai.duplicates import MAX_BUCKET, candidate_pairs, group, is_duplicate, save, summary
from artlens_ai.fingerprint import fingerprint
from artlens_ai.settings import Settings
from helpers_ai import artwork

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")


class FakeCache:
    """Just enough of Valkey for candidate_pairs: the stored pHash of each artwork."""

    def __init__(self, hashes: dict[str, int]):
        self.hashes = hashes

    def hgetall(self, _key):
        return {key.encode(): str(value).encode() for key, value in self.hashes.items()}


# Grouping


def test_pairs_that_chain_become_one_group_keyed_by_the_smallest_id():
    assert group([("met:2", "met:3"), ("met:3", "aic:9")]) == {"aic:9": "aic:9", "met:2": "aic:9", "met:3": "aic:9"}


def test_unrelated_pairs_stay_separate_groups():
    groups = group([("a", "b"), ("c", "d")])
    assert groups == {"a": "a", "b": "a", "c": "c", "d": "c"}
    assert summary(groups) == {"duplicate_groups": 2, "duplicate_artworks": 4}


def test_no_pairs_means_no_groups():
    assert group([]) == {}
    assert summary({}) == {"duplicate_groups": 0, "duplicate_artworks": 0}


# Candidate pairs from pHash


def test_identical_and_close_hashes_pair_up_but_distant_ones_do_not():
    close = 0b1011 << 40
    cache = FakeCache({"a": close, "b": close ^ 0b111, "c": close ^ ((1 << 64) - 1)})
    assert candidate_pairs(cache) == [("a", "b")]


def test_an_overfull_bucket_is_ignored():
    # Dozens of near-identical hashes mean near-blank images, not duplicates.
    cache = FakeCache({f"met:{n}": 0 for n in range(MAX_BUCKET + 1)})
    assert candidate_pairs(cache) == []


# Confirming a pair with geometry


@pytest.fixture
def keypoints(monkeypatch):
    stored = {}
    monkeypatch.setattr(duplicates.index, "load_keypoints", lambda settings, artwork_id: stored.get(artwork_id))

    def put(artwork_id, image):
        print_ = fingerprint(image)
        stored[artwork_id] = index.Keypoints(print_.keypoints, print_.descriptors, print_.size)

    return put


def test_the_same_image_under_two_records_is_a_duplicate(keypoints):
    image = artwork(1, (600, 500))
    keypoints("met:1", image)
    keypoints("aic:1", image)
    assert is_duplicate(None, "met:1", "aic:1") is True


def test_two_different_artworks_are_not_duplicates(keypoints):
    keypoints("met:1", artwork(1, (600, 500)))
    keypoints("met:2", artwork(2, (600, 500)))
    assert is_duplicate(None, "met:1", "met:2") is False


def test_a_detail_of_an_artwork_is_not_a_duplicate_record(keypoints):
    # A crop shares keypoints but covers only part of the work: a different record, not a copy.
    image = artwork(3, (600, 500))
    keypoints("met:3", image)
    keypoints("met:30", views.make(image, "partial", 1))
    assert is_duplicate(None, "met:30", "met:3") is False


def test_missing_keypoints_are_not_a_duplicate(keypoints):
    keypoints("met:1", artwork(1, (600, 500)))
    assert is_duplicate(None, "met:1", "met:absent") is False


# Saving groups


TEST_DB = "artlens_duplicates_test"


@pytest.fixture
def database(tmp_path):
    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    settings = Settings(postgres_db=TEST_DB, data_dir=tmp_path)
    with connect(settings) as connection:
        migrate(connection)
        for source_id in ("1", "2", "3"):
            upsert(
                connection,
                Artwork(
                    source="met",
                    source_id=source_id,
                    title="t",
                    source_url="u",
                    image_url="https://images.metmuseum.org/a.jpg",
                    licence="CC0",
                ),
            )
    yield settings
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@integration
def test_groups_are_saved_and_read_back(database):
    with connect(database) as connection:
        save(connection, {"met:1": "met:1", "met:2": "met:1"})
    assert duplicates.load_groups(database) == {"met:1": "met:1", "met:2": "met:1"}


@integration
def test_saving_again_replaces_the_old_groups(database):
    with connect(database) as connection:
        save(connection, {"met:1": "met:1", "met:2": "met:1"})
    with connect(database) as connection:
        save(connection, {"met:2": "met:2", "met:3": "met:2"})
    assert duplicates.load_groups(database) == {"met:2": "met:2", "met:3": "met:2"}
