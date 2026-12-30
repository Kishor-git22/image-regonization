"""Packing the catalogue for Kaggle training (#270)."""

import csv
import json
import os

import cv2
import pytest
from artlens_ai import kaggle_pack, train
from helpers_ai import artwork


@pytest.fixture(autouse=True)
def _allow_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(tmp_path), os.path.realpath(tmp_path)))


def test_artwork_ids_become_safe_file_names():
    assert kaggle_pack.file_name("met:40424") == "met_40424.jpg"
    for bad in ["../x", "met:../../x", "met:a/b", "MET:1", "met:", "met:.."]:
        with pytest.raises(ValueError):
            kaggle_pack.file_name(bad)


def test_images_are_shrunk_but_never_enlarged():
    assert kaggle_pack.shrink(artwork(1, (2000, 1000)), 1024).shape[:2] == (1024, 512)
    small = artwork(1, (300, 200))
    assert kaggle_pack.shrink(small, 1024) is small


def test_pack_writes_a_manifest_train_can_read_and_skips_what_it_cannot(tmp_path, caplog):
    good = tmp_path / "src" / "a.jpg"
    good.parent.mkdir()
    cv2.imwrite(str(good), artwork(2, (1600, 1200)))
    broken = tmp_path / "src" / "b.jpg"
    broken.write_bytes(b"not an image")
    out = tmp_path / "pack"

    items = [("met:1", good), ("aic:1", good), ("met:2", broken), ("met:../3", good)]
    counts = kaggle_pack.pack(items, out, side=800, groups={"met:1": "g", "aic:1": "g"})

    assert counts == {"packed": 2, "unreadable": 1, "bad_id": 1}
    with (out / "manifest.csv").open(newline="") as handle:
        assert list(csv.reader(handle)) == [
            ["id", "path", "group"],
            ["met:1", "images/met_1.jpg", "g"],
            ["aic:1", "images/aic_1.jpg", "g"],
        ]
    assert max(cv2.imread(str(out / "images" / "met_1.jpg")).shape[:2]) == 800
    read, groups = train.read_manifest(out / "manifest.csv")
    assert [artwork_id for artwork_id, _ in read] == ["met:1", "aic:1"] and groups == {"met:1": "g", "aic:1": "g"}
    assert "could not read" in caplog.text and "not a plain artwork id" in caplog.text


def test_metadata_needs_a_kaggle_dataset_id(tmp_path):
    kaggle_pack.write_metadata(tmp_path, "someone/artlens-train")
    metadata = json.loads((tmp_path / "dataset-metadata.json").read_text())
    assert metadata["id"] == "someone/artlens-train" and metadata["licenses"] == [{"name": "CC0-1.0"}]
    for bad in ["artlens-train", "a/b", "someone/../x", "someone/Artlens Train"]:
        with pytest.raises(ValueError):
            kaggle_pack.write_metadata(tmp_path, bad)


def test_main_leaves_out_the_eval_artworks_and_their_duplicates(monkeypatch, tmp_path):
    images = tmp_path / "src"
    images.mkdir()
    items = []
    for n in range(4):
        cv2.imwrite(str(images / f"{n}.jpg"), artwork(n, (400, 300)))
        items.append((f"met:{n}", images / f"{n}.jpg"))
    monkeypatch.setattr(kaggle_pack, "Settings", lambda: None)
    monkeypatch.setattr(kaggle_pack.train, "catalogue", lambda settings: items)
    monkeypatch.setattr(kaggle_pack.train, "eval_artworks", lambda settings, seed, count: ["met:0"])
    monkeypatch.setattr(
        kaggle_pack.duplicates, "load_links", lambda settings: ({"met:0": "met:0", "met:3": "met:0"}, {})
    )
    out = tmp_path / "pack"
    monkeypatch.setattr("sys.argv", ["kaggle_pack", "--out", str(out)])
    kaggle_pack.main()
    items, groups = train.read_manifest(out / "manifest.csv")
    assert [artwork_id for artwork_id, _ in items] == ["met:1", "met:2"] and groups == {}
    record = train.check_holdout(out / "manifest.csv", items, 41)
    assert record["held_out"] == ["met:0", "met:3"]


def test_main_refuses_a_folder_that_is_not_empty(monkeypatch, tmp_path):
    (tmp_path / "old.txt").write_text("x")
    monkeypatch.setattr("sys.argv", ["kaggle_pack", "--out", str(tmp_path)])
    with pytest.raises(SystemExit):
        kaggle_pack.main()


def _main_with(monkeypatch, tmp_path, items, *flags):
    monkeypatch.setattr(kaggle_pack, "Settings", lambda: None)
    monkeypatch.setattr(kaggle_pack.train, "catalogue", lambda settings: items)
    monkeypatch.setattr(kaggle_pack.train, "eval_artworks", lambda settings, seed, count: [])
    monkeypatch.setattr(kaggle_pack.duplicates, "load_links", lambda settings: ({}, {}))
    out = tmp_path / "pack"
    monkeypatch.setattr("sys.argv", ["kaggle_pack", "--out", str(out), *flags])
    return out


def test_an_unreadable_image_stops_the_pack_unless_skips_are_allowed(monkeypatch, tmp_path):
    good = tmp_path / "a.jpg"
    cv2.imwrite(str(good), artwork(1, (400, 300)))
    broken = tmp_path / "b.jpg"
    broken.write_bytes(b"not an image")
    items = [("met:1", good), ("met:2", broken)]
    out = _main_with(monkeypatch, tmp_path, items)
    with pytest.raises(SystemExit):
        kaggle_pack.main()
    assert not (out / train.HOLDOUT_FILE).exists()  # so training refuses this pack
    import shutil

    shutil.rmtree(out)
    out = _main_with(monkeypatch, tmp_path, items, "--allow-skips")
    kaggle_pack.main()
    assert (out / train.HOLDOUT_FILE).exists()


def test_an_empty_pack_always_stops(monkeypatch, tmp_path):
    _main_with(monkeypatch, tmp_path, [], "--allow-skips")
    with pytest.raises(SystemExit):
        kaggle_pack.main()
