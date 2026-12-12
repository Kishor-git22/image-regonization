"""build_index --refresh-faint: re-fingerprint only the artworks with too few keypoints (#323)."""

from contextlib import contextmanager

import numpy as np
import pytest
from artlens_ai import build_index, index
from artlens_ai.search import FAINT_KEYPOINTS


def _store(settings, artwork_id: str, count: int) -> None:
    points = np.zeros((count, 2), np.float32)
    descriptors = np.zeros((count, 128), np.uint8)
    index.save_keypoints(index.keypoint_path(settings, artwork_id), points, descriptors, (100, 100))


@pytest.fixture
def catalogue(monkeypatch, tmp_path):
    """A faint artwork, a normal one and a faint one whose image cannot be read."""
    settings = type("S", (), {"data_dir": tmp_path / "data"})()
    _store(settings, "aic:faint", 50)
    _store(settings, "met:normal", 3000)
    _store(settings, "aic:broken", 10)
    rows = [("aic:faint", "images/aic/faint.jpg"), ("met:normal", "images/met/n.jpg"), ("aic:broken", "x.jpg")]

    class Rows:
        def fetchall(self):
            return rows

    class Connection:
        def execute(self, sql):
            return Rows()

    @contextmanager
    def connect(settings):
        yield Connection()

    refreshed = []

    def index_one(settings, client, cache, artwork_id, image_path):
        if artwork_id == "aic:broken":
            raise ValueError("could not read")
        refreshed.append((artwork_id, image_path))
        _store(settings, artwork_id, 900)
        return True

    monkeypatch.setattr(build_index, "connect", connect)
    monkeypatch.setattr(build_index.index, "indexed_ids", lambda client: {row[0] for row in rows})
    monkeypatch.setattr(build_index, "index_one", index_one)
    return settings, refreshed


def test_only_faint_artworks_are_picked(catalogue):
    settings, _ = catalogue
    picked = build_index.faint_ids(settings, ["aic:faint", "met:normal", "aic:missing"])
    assert picked == ["aic:faint"]


def test_faint_artworks_are_refreshed_and_normal_ones_left_alone(catalogue, tmp_path):
    settings, refreshed = catalogue
    counts = build_index.refresh_faint(settings, object(), object(), tmp_path / "backup")
    assert refreshed == [("aic:faint", settings.data_dir / "images/aic/faint.jpg")]
    assert counts == {"faint": 2, "refreshed": 1, "still_faint": 0, "failed": 1}
    assert len(index.load_keypoints(settings, "met:normal")[0]) == 3000


def test_the_old_keypoints_are_backed_up_first(catalogue, tmp_path):
    settings, _ = catalogue
    backup = tmp_path / "backup"
    build_index.refresh_faint(settings, object(), object(), backup)
    saved = backup / index.keypoint_path(settings, "aic:faint").relative_to(settings.data_dir)
    with np.load(saved) as data:
        assert len(data["points"]) == 50
    assert not (backup / index.keypoint_path(settings, "met:normal").relative_to(settings.data_dir)).exists()


def test_a_second_run_picks_nothing_already_lifted(catalogue, tmp_path):
    settings, refreshed = catalogue
    build_index.refresh_faint(settings, object(), object(), tmp_path / "backup")
    refreshed.clear()
    counts = build_index.refresh_faint(settings, object(), object(), tmp_path / "backup")
    assert refreshed == []
    assert counts["refreshed"] == 0


def test_an_artwork_that_stays_faint_is_counted(catalogue, monkeypatch, tmp_path):
    settings, _ = catalogue
    monkeypatch.setattr(build_index, "index_one", lambda *args: None)
    counts = build_index.refresh_faint(settings, object(), object(), tmp_path / "backup")
    assert counts["still_faint"] == 2
    assert counts["refreshed"] == 2
    assert FAINT_KEYPOINTS > 50
