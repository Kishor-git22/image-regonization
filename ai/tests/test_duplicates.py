import os
from types import SimpleNamespace

import cv2
import numpy as np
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
def stored(monkeypatch, tmp_path):
    """Keep each artwork's keypoints in memory and its image on disk, as the catalog does."""
    keypoints = {}
    paths: dict[str, str] = {}
    monkeypatch.setattr(duplicates.index, "load_keypoints", lambda settings, artwork_id: keypoints.get(artwork_id))

    def put(artwork_id, image, saved=None):
        print_ = fingerprint(image)
        keypoints[artwork_id] = index.Keypoints(print_.keypoints, print_.descriptors, print_.size)
        relative = f"images/{artwork_id.replace(':', '_')}.png"
        (tmp_path / "images").mkdir(exist_ok=True)
        cv2.imwrite(str(tmp_path / relative), image if saved is None else saved)
        paths[artwork_id] = relative

    put.settings = SimpleNamespace(data_dir=tmp_path)
    put.paths = paths
    return put


def check(stored, first, second):
    return is_duplicate(stored.settings, first, second, stored.paths)


def framed(picture: np.ndarray, frame: np.ndarray, border: int = 120) -> np.ndarray:
    """`picture` inside a wide, identical `frame`: a shared mount, border or colour strip."""
    out = frame.copy()
    out[border:-border, border:-border] = cv2.resize(picture, (out.shape[1] - 2 * border, out.shape[0] - 2 * border))
    return out


def test_the_same_image_under_two_records_is_a_duplicate(stored):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    assert check(stored, "met:1", "aic:1") is True


def test_the_same_picture_saved_again_with_compression_is_a_duplicate(stored):
    image = artwork(4, (600, 500))
    resaved = cv2.imdecode(cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 70])[1], cv2.IMREAD_COLOR)
    stored("met:4", image)
    stored("aic:4", resaved)
    assert check(stored, "met:4", "aic:4") is True


def test_the_same_work_photographed_again_is_still_a_duplicate(stored):
    # Another museum's photograph: a different size, a slight tilt and different tones.
    image = artwork(5, (900, 750))
    height, width = image.shape[:2]
    small = cv2.resize(image, (int(width * 0.8), int(height * 0.8)), interpolation=cv2.INTER_AREA)
    turn = cv2.getRotationMatrix2D((small.shape[1] / 2, small.shape[0] / 2), 0.7, 1.0)
    turn[:, 2] += (2.5, -1.5)
    other = cv2.warpAffine(small, turn, (small.shape[1], small.shape[0]), borderMode=cv2.BORDER_REFLECT)
    other = np.clip(((other / 255.0) ** 1.3) * 255, 0, 255).astype(np.uint8)
    stored("met:5", image)
    stored("aic:5", other)
    assert check(stored, "met:5", "aic:5") is True


def test_a_pair_whose_image_is_missing_is_logged(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    del stored.paths["aic:1"]
    assert check(stored, "met:1", "aic:1") is False
    assert "an image is missing" in caplog.text


def test_an_unreadable_image_file_is_logged_and_not_grouped(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    (stored.settings.data_dir / stored.paths["aic:1"]).write_bytes(b"not an image")
    assert check(stored, "met:1", "aic:1") is False
    assert "an image is missing" in caplog.text


def test_an_image_replaced_without_re_indexing_is_logged_and_not_grouped(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    cv2.imwrite(str(stored.settings.data_dir / stored.paths["aic:1"]), cv2.resize(image, (300, 360)))
    assert check(stored, "met:1", "aic:1") is False
    assert "differ in size" in caplog.text


def test_find_groups_only_confirmed_pairs_using_the_catalog_image_paths(stored, monkeypatch):
    image = artwork(6, (600, 500))
    stored("met:6", image)
    stored("aic:6", image)
    stored("met:7", artwork(7, (600, 500)))

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            assert "image_path" in sql
            return SimpleNamespace(fetchall=lambda: list(stored.paths.items()))

    import artlens_ai.db

    monkeypatch.setattr(artlens_ai.db, "connect", lambda settings: Connection())
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [("aic:6", "met:6"), ("met:6", "met:7")])
    assert duplicates.find(stored.settings, None) == {"aic:6": "aic:6", "met:6": "aic:6"}


def test_find_uses_the_image_paths_it_is_given_without_the_database(stored, monkeypatch):
    image = artwork(6, (600, 500))
    stored("met:6", image)
    stored("aic:6", image)
    import artlens_ai.db

    monkeypatch.setattr(artlens_ai.db, "connect", lambda settings: pytest.fail("the catalog was opened"))
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [("aic:6", "met:6")])
    assert duplicates.find(stored.settings, None, dict(stored.paths)) == {"aic:6": "aic:6", "met:6": "aic:6"}


def test_two_different_artworks_are_not_duplicates(stored):
    stored("met:1", artwork(1, (600, 500)))
    stored("met:2", artwork(2, (600, 500)))
    assert check(stored, "met:1", "met:2") is False


def test_different_pictures_in_an_identical_frame_are_not_duplicates(stored):
    # The frame alone gives plenty of inliers over the whole image, so only the middle tells them apart.
    frame = artwork(9, (900, 800))
    first, second = framed(artwork(10, (600, 500)), frame), framed(artwork(11, (600, 500)), frame)
    stored("met:10", first)
    stored("met:11", second)
    keypoints_first = duplicates.index.load_keypoints(None, "met:10")
    keypoints_second = duplicates.index.load_keypoints(None, "met:11")
    outcome = duplicates.verify(
        keypoints_first.points, keypoints_first.descriptors, keypoints_second.points, keypoints_second.descriptors,
        keypoints_first.size,
    )  # fmt: skip
    assert outcome.inliers >= duplicates.MIN_INLIERS  # the old rule would have grouped them
    assert duplicates.coverage(outcome.region, keypoints_second.size) >= duplicates.MIN_COVERAGE
    assert check(stored, "met:10", "met:11") is False


def test_the_same_picture_in_the_same_frame_is_still_a_duplicate(stored):
    frame, picture = artwork(9, (900, 800)), artwork(12, (600, 500))
    stored("met:12", framed(picture, frame))
    stored("aic:12", framed(picture, frame))
    assert check(stored, "met:12", "aic:12") is True


def test_a_detail_of_an_artwork_is_not_a_duplicate_record(stored):
    # A crop shares keypoints but covers only part of the work: a different record, not a copy.
    image = artwork(3, (600, 500))
    stored("met:3", image)
    stored("met:30", views.make(image, "partial", 1))
    assert check(stored, "met:30", "met:3") is False


def test_missing_keypoints_are_not_a_duplicate(stored):
    stored("met:1", artwork(1, (600, 500)))
    assert check(stored, "met:1", "met:absent") is False


def test_a_flat_middle_gives_no_evidence():
    blank = np.full((400, 400, 3), 255, np.uint8)
    corners = [[0, 0], [400, 0], [400, 400], [0, 400]]
    assert duplicates.centre_correlation(blank, blank, corners) == 0.0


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
