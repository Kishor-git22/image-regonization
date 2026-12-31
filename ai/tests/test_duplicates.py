import os
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from artlens_ai import duplicates, index
from artlens_ai.catalog import Artwork, upsert
from artlens_ai.db import connect, migrate
from artlens_ai.duplicates import (
    MAX_BUCKET,
    candidate_pairs,
    compare,
    families,
    group,
    link_parts,
    same_work,
    save,
    summary,
)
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
    assert summary(groups, {"e": "a"}) == {"duplicate_groups": 2, "duplicate_artworks": 4, "part_artworks": 1}


def test_no_pairs_means_no_groups():
    assert group([]) == {}
    assert summary({}, {}) == {"duplicate_groups": 0, "duplicate_artworks": 0, "part_artworks": 0}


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
    return compare(stored.settings, first, second, stored.paths)


def framed(picture: np.ndarray, frame: np.ndarray, border: int = 120) -> np.ndarray:
    """`picture` inside a wide, identical `frame`: a shared mount, border or colour strip."""
    out = frame.copy()
    out[border:-border, border:-border] = cv2.resize(picture, (out.shape[1] - 2 * border, out.shape[0] - 2 * border))
    return out


def test_the_same_image_under_two_records_is_a_duplicate(stored):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    assert check(stored, "met:1", "aic:1") == "same"


def test_the_same_picture_saved_again_with_compression_is_a_duplicate(stored):
    image = artwork(4, (600, 500))
    resaved = cv2.imdecode(cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 70])[1], cv2.IMREAD_COLOR)
    stored("met:4", image)
    stored("aic:4", resaved)
    assert check(stored, "met:4", "aic:4") == "same"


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
    assert check(stored, "met:5", "aic:5") == "same"


def test_a_pair_whose_image_is_missing_is_logged(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    del stored.paths["aic:1"]
    assert check(stored, "met:1", "aic:1") is None
    assert "an image is missing" in caplog.text


def test_an_unreadable_image_file_is_logged_and_not_grouped(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    (stored.settings.data_dir / stored.paths["aic:1"]).write_bytes(b"not an image")
    assert check(stored, "met:1", "aic:1") is None
    assert "an image is missing" in caplog.text


def test_an_image_replaced_without_re_indexing_is_logged_and_not_grouped(stored, caplog):
    image = artwork(1, (600, 500))
    stored("met:1", image)
    stored("aic:1", image)
    cv2.imwrite(str(stored.settings.data_dir / stored.paths["aic:1"]), cv2.resize(image, (300, 360)))
    assert check(stored, "met:1", "aic:1") is None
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
            assert "id, image_path, title" in sql
            return SimpleNamespace(fetchall=lambda: [(*item, "Title of " + item[0]) for item in stored.paths.items()])

    import artlens_ai.db

    monkeypatch.setattr(artlens_ai.db, "connect", lambda settings: Connection())
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [("aic:6", "met:6"), ("met:6", "met:7")])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [])
    seen, real = {}, duplicates.title_candidates
    monkeypatch.setattr(duplicates, "title_candidates", lambda titles: seen.update(titles) or real(titles))
    assert duplicates.find(stored.settings, None, None) == ({"aic:6": "aic:6", "met:6": "aic:6"}, {})
    assert seen == {artwork_id: "Title of " + artwork_id for artwork_id in ("met:6", "aic:6", "met:7")}


def test_find_uses_the_image_paths_it_is_given_without_the_database(stored, monkeypatch):
    image = artwork(6, (600, 500))
    stored("met:6", image)
    stored("aic:6", image)
    import artlens_ai.db

    monkeypatch.setattr(artlens_ai.db, "connect", lambda settings: pytest.fail("the catalog was opened"))
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [("aic:6", "met:6")])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [])
    assert duplicates.find(stored.settings, None, None, dict(stored.paths), {}) == (
        {"aic:6": "aic:6", "met:6": "aic:6"},
        {},
    )


def test_two_different_artworks_are_not_duplicates(stored):
    stored("met:1", artwork(1, (600, 500)))
    stored("met:2", artwork(2, (600, 500)))
    assert check(stored, "met:1", "met:2") is None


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
        keypoints_first.size, keypoints_second.size,
    )  # fmt: skip
    assert outcome.inliers >= duplicates.MIN_INLIERS  # the old rule would have grouped them
    assert duplicates.coverage(outcome.region, keypoints_second.size) >= duplicates.MIN_COVERAGE
    assert check(stored, "met:10", "met:11") is None


def test_the_same_picture_in_the_same_frame_is_still_a_duplicate(stored):
    frame, picture = artwork(9, (900, 800)), artwork(12, (600, 500))
    stored("met:12", framed(picture, frame))
    stored("aic:12", framed(picture, frame))
    assert check(stored, "met:12", "aic:12") == "same"


def screen_pair() -> tuple[np.ndarray, np.ndarray]:
    """Two folding screens one above the other, and a separate photo of the upper one: aic:198899 and aic:23481."""
    upper, lower = artwork(3, (260, 900)), artwork(4, (260, 900))
    whole = np.vstack([upper, np.full((20, 900, 3), 235, np.uint8), lower])
    # A photo of its own: a slightly different size, softer and brighter.
    part = cv2.convertScaleAbs(cv2.GaussianBlur(cv2.resize(upper, (840, 243)), (0, 0), 0.8), alpha=0.95, beta=8)
    return whole, part


def test_a_part_with_its_own_record_is_linked_to_its_whole_whichever_comes_first(stored):
    whole, part = screen_pair()
    stored("aic:198899", whole)
    stored("aic:23481", part)
    assert check(stored, "aic:198899", "aic:23481") == "part"
    assert check(stored, "aic:23481", "aic:198899") == "whole"


def test_the_other_screen_of_a_pair_is_not_the_same_artwork(stored):
    whole, part = screen_pair()
    stored("aic:1", part)
    stored("aic:2", whole[-260:])
    assert check(stored, "aic:1", "aic:2") is None


def test_a_part_in_the_same_frame_as_a_different_whole_is_not_grouped(stored):
    # The shared frame matches well, but the picture inside it is another one.
    frame = artwork(9, (900, 800))
    stored("met:20", np.vstack([framed(artwork(10, (600, 500)), frame), artwork(13, (900, 800))]))
    stored("met:21", framed(artwork(11, (600, 500)), frame))
    assert check(stored, "met:20", "met:21") is None
    assert check(stored, "met:21", "met:20") is None


def test_part_candidates_are_each_artworks_nearest_by_words_once_per_pair(monkeypatch):
    nearest = {"aic:1": ["met:2"], "met:2": ["aic:1", "met:3"], "met:3": []}
    monkeypatch.setattr(duplicates.index, "indexed_ids", lambda client, collection: set(nearest))

    def similar(client, artwork_ids, limit):
        assert artwork_ids == sorted(nearest) and limit == duplicates.PART_NEIGHBOURS
        return nearest

    monkeypatch.setattr(duplicates.index, "similar_by_words", similar)
    assert duplicates.part_candidates(None) == [("aic:1", "met:2"), ("met:2", "met:3")]


@pytest.mark.parametrize(("height", "relation"), [(0.85, "same"), (0.6, "part")])
def test_a_slightly_cropped_photo_is_the_same_picture_but_a_much_smaller_piece_is_a_part(stored, height, relation):
    image = artwork(5, (900, 750))
    stored("met:1", image)
    stored("met:2", image[: int(len(image) * height)])
    assert check(stored, "met:1", "met:2") == relation


def test_find_links_a_part_whose_phash_is_close_instead_of_grouping_it(stored, monkeypatch):
    whole, part = screen_pair()
    stored("aic:1", part)
    stored("aic:2", whole)
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [("aic:1", "aic:2")])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [("aic:1", "aic:2")])
    assert duplicates.find(stored.settings, None, None, dict(stored.paths), {}) == ({}, {"aic:1": "aic:2"})


def test_find_links_a_part_that_only_the_words_suggest(stored, monkeypatch):
    whole, part = screen_pair()
    stored("aic:198899", whole)
    stored("aic:23481", part)
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [("aic:198899", "aic:23481")])
    assert duplicates.find(stored.settings, None, None, dict(stored.paths), {}) == ({}, {"aic:23481": "aic:198899"})


def test_find_links_a_part_that_only_the_title_suggests(stored, monkeypatch):
    # As aic:23480: its colours are so different that the words never bring it up.
    whole, part = screen_pair()
    stored("aic:198899", whole)
    stored("aic:23480", part)
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [])
    titles = {"aic:198899": "Southern Barbarians", "aic:23480": "Southern  barbarians"}
    assert duplicates.find(stored.settings, None, None, dict(stored.paths), titles) == (
        {},
        {"aic:23480": "aic:198899"},
    )


def test_title_candidates_share_a_title_and_a_source():
    titles = {"aic:2": "The  Wave", "aic:1": "the wave", "met:1": "The Wave", "aic:3": "Dish"}
    untitled = {"aic:4": "", "aic:5": None, "aic:6": ""}
    # Uploads count as one source, whichever gallery they are from.
    uploads = {"gallery:b": "Harbour", "gallery:a": "Harbour"}
    assert duplicates.title_candidates(titles | untitled | uploads) == [("aic:1", "aic:2"), ("gallery:a", "gallery:b")]


def test_a_title_shared_by_too_many_artworks_suggests_nothing(monkeypatch, caplog):
    caplog.set_level("INFO", logger=duplicates.__name__)
    monkeypatch.setattr(duplicates, "MAX_SAME_TITLE", 2)
    assert duplicates.title_candidates({"aic:1": "Dish", "aic:2": "Dish"}) == [("aic:1", "aic:2")]
    assert duplicates.title_candidates(dict.fromkeys(("aic:1", "aic:2", "aic:3"), "Dish")) == []
    assert "1 titles are shared by more than 2 artworks" in caplog.text


def test_missing_keypoints_are_not_a_duplicate(stored):
    stored("met:1", artwork(1, (600, 500)))
    assert check(stored, "met:1", "met:absent") is None


def test_a_flat_middle_gives_no_evidence():
    blank = np.full((400, 400, 3), 255, np.uint8)
    corners = [[0, 0], [400, 0], [400, 400], [0, 400]]
    assert duplicates.centre_correlation(blank, blank, corners) == 0.0


# Parts and wholes


def test_each_part_is_linked_to_its_whole_and_not_to_the_other_part():
    groups, parts = {}, link_parts([("left", "pair"), ("right", "pair")], {})
    assert parts == {"left": "pair", "right": "pair"}
    assert same_work("left", "pair", groups, parts) and same_work("pair", "right", groups, parts)
    assert not same_work("left", "right", groups, parts)


def test_every_record_of_a_part_is_linked_to_every_record_of_the_whole():
    groups = group([("pair", "pair2"), ("left", "left2")])
    parts = link_parts([("left2", "pair2")], groups)
    assert parts == {"left": "pair", "left2": "pair"}
    assert all(same_work(one, other, groups, parts) for one in ("left", "left2") for other in ("pair", "pair2"))


def test_a_part_of_two_wholes_is_linked_to_the_first_and_logged(caplog):
    assert link_parts([("detail", "met:2"), ("detail", "met:1")], {}) == {"detail": "met:1"}
    assert "linked to the first only" in caplog.text


def test_a_pair_already_in_one_group_is_not_also_a_part():
    assert link_parts([("a", "b")], group([("a", "b")])) == {}


def test_nothing_found_is_never_the_same_work():
    assert not same_work(None, "met:1", {}, {}) and not same_work("met:1", None, {}, {})


def test_families_join_parts_and_wholes_so_training_never_tells_them_apart():
    joined = families({"b": "b", "c": "b"}, {"a": "b", "d": "b", "f": "e"})
    assert len({joined[one] for one in "abcd"}) == 1 and joined["e"] == joined["f"] != joined["a"]


def fixed_match(monkeypatch, inliers):
    """Every pair lines up edge to edge with exactly this many matching points."""
    outcome = SimpleNamespace(inliers=inliers, region=[[0, 0], [500, 0], [500, 600], [0, 600]])
    monkeypatch.setattr(duplicates, "verify", lambda *_: outcome)


def test_a_pair_only_the_words_suggest_needs_more_matching_points(stored, monkeypatch):
    # met:670541 and met:670542: two different scrolls in the same mount, with 40 matching points.
    stored("met:1", artwork(1, (600, 500)))
    stored("met:2", artwork(1, (600, 500)))
    fixed_match(monkeypatch, 49)
    assert compare(stored.settings, "met:1", "met:2", stored.paths, alike=False) is None
    assert compare(stored.settings, "met:1", "met:2", stored.paths, alike=True) == "same"
    fixed_match(monkeypatch, 50)
    assert compare(stored.settings, "met:1", "met:2", stored.paths, alike=False) == "same"


def test_the_quick_look_passes_a_part_and_stops_unrelated_works(stored):
    whole, part = screen_pair()
    stored("aic:1", whole)
    stored("aic:2", part)
    stored("aic:3", artwork(21, (600, 500)))
    assert duplicates.shares_details(stored.settings, "aic:1", "aic:2")
    assert duplicates.shares_details(stored.settings, "aic:2", "aic:1")
    assert not duplicates.shares_details(stored.settings, "aic:1", "aic:3")
    assert not duplicates.shares_details(stored.settings, "aic:1", "aic:absent")


def test_find_links_both_halves_to_the_whole_and_only_fully_checks_likely_pairs(stored, monkeypatch):
    whole, part = screen_pair()
    stored("aic:1", part)
    stored("aic:2", whole)
    stored("aic:3", whole[-260:])
    stored("aic:4", artwork(21, (600, 500)))
    pairs = [("aic:1", "aic:2"), ("aic:1", "aic:3"), ("aic:2", "aic:3"), ("aic:2", "aic:4")]
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: pairs)
    checked, real = [], duplicates.compare
    monkeypatch.setattr(duplicates, "compare", lambda s, a, b, *rest: checked.append((a, b)) or real(s, a, b, *rest))
    assert duplicates.find(stored.settings, None, None, dict(stored.paths), {}) == (
        {},
        {"aic:1": "aic:2", "aic:3": "aic:2"},
    )
    assert ("aic:2", "aic:4") not in checked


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
        save(connection, {"met:1": "met:1", "met:2": "met:1"}, {"met:3": "met:1"})
    assert duplicates.load_links(database) == ({"met:1": "met:1", "met:2": "met:1"}, {"met:3": "met:1"})


@integration
def test_saving_again_replaces_the_old_groups(database):
    with connect(database) as connection:
        save(connection, {"met:1": "met:1", "met:2": "met:1"}, {"met:3": "met:1"})
    with connect(database) as connection:
        save(connection, {"met:2": "met:2", "met:3": "met:2"}, {})
    assert duplicates.load_links(database) == ({"met:2": "met:2", "met:3": "met:2"}, {})


def test_a_checked_part_is_linked_even_when_the_pictures_alone_would_not_link_it(stored, monkeypatch):
    # The real pair differs in angle and colour; here the pictures have nothing in common (#556).
    for number, artwork_id in enumerate(("aic:156484", "aic:239818")):
        stored(artwork_id, artwork(60 + number, (600, 500)))
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [("aic:156484", "aic:239818")])
    groups, parts = duplicates.find(stored.settings, None, None, dict(stored.paths), {})
    assert (groups, parts) == ({}, {"aic:156484": "aic:239818"})
    assert duplicates.same_work("aic:156484", "aic:239818", groups, parts)


@pytest.mark.parametrize("missing", ["aic:156484", "aic:239818"])
def test_a_checked_part_needs_both_pictures(stored, monkeypatch, missing):
    stored("aic:156484", artwork(60, (600, 500)))
    stored("aic:239818", artwork(61, (600, 500)))
    paths = {artwork_id: path for artwork_id, path in stored.paths.items() if artwork_id != missing}
    monkeypatch.setattr(duplicates, "candidate_pairs", lambda cache: [])
    monkeypatch.setattr(duplicates, "part_candidates", lambda client: [])
    assert duplicates.find(stored.settings, None, None, paths, {}) == ({}, {})


def test_the_checked_list_links_parts_to_wholes_within_one_museum_only():
    wholes = set(duplicates.CHECKED_PARTS.values())
    assert not wholes & set(duplicates.CHECKED_PARTS)  # no whole is itself a part
    for part, whole in duplicates.CHECKED_PARTS.items():
        assert part.split(":")[0] == whole.split(":")[0]


def test_a_checked_link_wins_over_an_automatic_one_to_another_whole(caplog):
    automatic = [("met:45697", "gallery:1"), ("met:9", "met:8")]
    parts = duplicates.link_parts(automatic, {}, [("met:45697", "met:45696")])
    assert parts == {"met:45697": "met:45696", "met:9": "met:8"}
    assert "linked to the first only" in caplog.text
