"""The folder of files the phone downloads (#271): that they belong together, and what is refused."""

import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from artlens_ai import embedding, phone_catalogue, phone_release, train

SHA = "a" * 64
TINY = Path(__file__).parent / "fixtures/tiny-phone.mlpackage.zip"  # made from SHA; see test_phone_finder.py
IDS = ["aic:7", "met:1", "met:2"]


def entry(artwork_id, **changes):
    artwork = {"id": artwork_id, "title": "Café", "source": "The Met", "image_url": f"/v1/artworks/{artwork_id}/image"}
    return {"artwork": artwork | changes, "artist": None, "duplicates": []}


def write_details(path, artworks, form=1):
    path.write_text(json.dumps({"format": form, "artworks": artworks}), encoding="utf-8")


@pytest.fixture
def parts(tmp_path, monkeypatch):
    """A model, an artwork file and a details file that belong together, in the data folder."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (str(data.resolve()), str(data.resolve())))
    shutil.unpack_archive(TINY, data / "phone.mlpackage")
    vectors = np.eye(len(IDS), embedding.DIM, dtype=np.float32)
    (data / "catalogue.bin").write_bytes(phone_catalogue.to_bytes(phone_catalogue.pack(IDS, vectors, SHA)))
    write_details(data / "artworks.json", {artwork_id: entry(artwork_id) for artwork_id in IDS})
    return data


def run(monkeypatch, data, out="out"):
    given = {"model": "phone.mlpackage", "catalogue": "catalogue.bin", "artworks": "artworks.json", "out": out}
    arguments = [text for name, value in given.items() for text in (f"--{name}", str(data / value))]
    monkeypatch.setattr(sys, "argv", ["phone_release", *arguments])
    phone_release.main()


def test_the_folder_holds_every_file_the_licence_and_a_list_that_matches(parts, monkeypatch):
    run(monkeypatch, parts)
    out = parts / "out"
    files = json.loads((out / "files.json").read_text())
    assert {file["place"]: file["name"] for file in files} == {
        "artworks.json": "artworks.json",
        "catalogue.bin": "catalogue.bin",
        "model.mlpackage/Manifest.json": "Manifest.json",
        "model.mlpackage/Data/com.apple.CoreML/model.mlmodel": "model.mlmodel",
    }
    for file in files:
        assert file["bytes"] == (out / file["name"]).stat().st_size
        assert file["sha256"] == embedding.sha256(out / file["name"])
    assert (out / "catalogue.bin").read_bytes() == (parts / "catalogue.bin").read_bytes()
    assert (out / "DINOV3_LICENSE.md").read_text(encoding="utf-8").startswith("# DINOv3 License")
    assert {path.name for path in out.iterdir()} == {file["name"] for file in files} | {
        "files.json",
        "DINOV3_LICENSE.md",
    }
    assert not list(parts.glob(".phone-release-*"))


def test_hidden_files_are_not_published(parts, monkeypatch):
    for folder in ("phone.mlpackage", "phone.mlpackage/Data"):
        (parts / folder / ".DS_Store").write_bytes(b"finder")
    run(monkeypatch, parts)
    assert ".DS_Store" not in (parts / "out/files.json").read_text()
    assert not (parts / "out/.DS_Store").exists()


def test_only_artworks_the_phone_can_recognise_are_published(parts, monkeypatch):
    more = {artwork_id: entry(artwork_id) for artwork_id in [*IDS, "met:99", "gallery:1"]}
    write_details(parts / "artworks.json", more)
    run(monkeypatch, parts)
    body = json.loads((parts / "out/artworks.json").read_text(encoding="utf-8"))
    assert body["format"] == 1
    assert list(body["artworks"]) == IDS
    assert body["artworks"]["met:1"] == entry("met:1")


BAD_ENTRIES = [
    None,
    "text",
    {"artwork": None},
    entry("met:2"),
    entry("met:1", title=""),
    entry("met:1", title=5),
    entry("met:1", source=None),
    entry("met:1", image_url="https://elsewhere.example/x.jpg"),
]


@pytest.mark.parametrize("bad", BAD_ENTRIES)
def test_an_artwork_the_app_could_not_show_stops_it(parts, monkeypatch, bad):
    write_details(parts / "artworks.json", {artwork_id: entry(artwork_id) for artwork_id in IDS} | {"met:1": bad})
    with pytest.raises(SystemExit, match="not written: 1 artworks have no usable details, such as met:1"):
        run(monkeypatch, parts)
    assert not (parts / "out").exists()
    assert not list(parts.glob(".phone-release-*"))


@pytest.mark.parametrize("data", [b"", b"[]", b"{}", b'{"format":2,"artworks":{}}', b'{"format":1,"artworks":[]}'])
def test_a_broken_details_file_stops_it(parts, monkeypatch, data):
    (parts / "artworks.json").write_bytes(data)
    with pytest.raises(SystemExit, match="details file"):
        run(monkeypatch, parts)


def test_a_model_of_another_training_run_stops_it(parts, monkeypatch):
    (spec,) = (parts / "phone.mlpackage").rglob("*.mlmodel")
    spec.write_bytes(spec.read_bytes().replace(b"a" * 64, b"b" * 64))
    with pytest.raises(SystemExit, match="different training runs"):
        run(monkeypatch, parts)


def test_a_folder_that_is_no_exported_model_stops_it(parts, monkeypatch):
    (spec,) = (parts / "phone.mlpackage").rglob("*.mlmodel")
    spec.write_bytes(b"something else")
    with pytest.raises(SystemExit, match="not a model made by"):
        run(monkeypatch, parts)
    spec.unlink()
    with pytest.raises(SystemExit, match="not a model made by"):
        run(monkeypatch, parts)


def test_a_link_inside_the_model_stops_it(parts, monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    (parts / "phone.mlpackage/Data/extra.bin").symlink_to(secret)
    with pytest.raises(SystemExit, match="has links in it"):
        run(monkeypatch, parts)
    assert not (parts / "out").exists()


def test_two_model_files_with_one_name_stop_it(parts, monkeypatch):
    (parts / "phone.mlpackage/Data/Manifest.json").write_text("{}")
    with pytest.raises(SystemExit, match="same name"):
        run(monkeypatch, parts)


def test_an_existing_folder_is_kept(parts, monkeypatch, capsys):
    (parts / "out").mkdir()
    (parts / "out/mine.txt").write_text("mine")
    with pytest.raises(SystemExit):
        run(monkeypatch, parts)
    assert "exists already" in capsys.readouterr().err
    assert (parts / "out/mine.txt").read_text() == "mine"


def test_it_writes_only_in_the_data_folder(parts, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run(monkeypatch, parts, out="../elsewhere")
    assert "outside the allowed folders" in capsys.readouterr().err
