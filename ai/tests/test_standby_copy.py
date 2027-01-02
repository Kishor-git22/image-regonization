"""InstaBox's copy (#711): the index follows the restored catalogue, and the note comes last."""

import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from artlens_ai import build_index, index, standby_copy, vocabulary
from artlens_ai.settings import Settings
from helpers_ai import artwork
from qdrant_client import QdrantClient
from test_refill_cache import Cache

COLLECTIONS = (index.COLLECTION, index.WORDS_COLLECTION, index.LOWRES_WORDS_COLLECTION)
TAKEN = "2027-01-02T08:00:05.123456+05:30"


class FullCache(Cache):
    """Also what removing an artwork needs."""

    def hget(self, key, field):
        return self.values.get(field)

    def srem(self, key, member):
        self.sets[key].discard(member.encode())

    def hdel(self, key, field):
        self.values.pop(field, None)

    def hkeys(self, key):
        return [field.encode() for field in self.values]


class Catalogue:
    """The artworks table of the restored database, and the pictures that came with it."""

    def __init__(self, folder):
        self.folder, self.rows = folder, {}

    def add(self, number: int, readable: bool = True) -> None:
        name = f"images/gallery/{number}.jpg"
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if readable:
            cv2.imwrite(str(path), artwork(number, (600, 500)))
        else:
            path.write_bytes(b"not an image")
        self.rows[f"gallery:{number}"] = name

    def execute(self, sql):
        rows = [(key, name, "A title") for key, name in sorted(self.rows.items())]
        width = 3 if "title" in sql else 2 if "id, image_path" in sql else 1
        answer = [row[:width] for row in rows]
        return SimpleNamespace(fetchall=lambda: answer) if width > 1 else iter(answer)


@pytest.fixture
def copy(tmp_path, monkeypatch):
    """A server with artworks 1, 2 and 3 indexed, whose database is then replaced."""
    settings = Settings(
        _env_file=None,
        postgres_db="d",
        api_postgres_password="p",
        valkey_password="v",
        qdrant_api_key="q",
        data_dir=tmp_path,
    )
    client, cache, catalogue = QdrantClient(":memory:"), FullCache(), Catalogue(tmp_path)
    monkeypatch.setattr(index, "qdrant", lambda _: client)
    monkeypatch.setattr(index, "valkey", lambda _: cache)
    monkeypatch.setattr(build_index, "connect", lambda _: nullcontext(catalogue))
    monkeypatch.setattr(standby_copy, "connect", lambda _: nullcontext(catalogue))
    monkeypatch.setattr(standby_copy, "Settings", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["standby", "abc123", TAKEN])
    monkeypatch.setattr(build_index, "save_duplicates", lambda *_: pytest.fail("wrote to the restored catalogue"))
    for number in (1, 2, 3):
        catalogue.add(number)
    build_index.run(settings, words=64, group=False)
    return SimpleNamespace(
        settings=settings, client=client, cache=cache, catalogue=catalogue, note=tmp_path / "standby.json"
    )


def everywhere(copy) -> list[set[str]]:
    return [index.indexed_ids(copy.client, name) for name in COLLECTIONS]


def test_new_artworks_are_indexed_removed_ones_go_and_the_note_says_how_old_the_copy_is(copy):
    del copy.catalogue.rows["gallery:1"]
    copy.catalogue.add(4)
    standby_copy.main()
    assert everywhere(copy) == [{"gallery:2", "gallery:3", "gallery:4"}] * 3
    assert "gallery:1" not in copy.cache.values and "gallery:4" in copy.cache.values
    assert index.load_keypoints(copy.settings, "gallery:1") is None
    # In UTC, whatever the other server's clock says.
    assert json.loads(copy.note.read_text()) == {
        "snapshot": "abc123",
        "taken_at": "2027-01-02T02:30:05.123456+00:00",
        "failed": 0,
    }


def test_a_run_that_was_cut_off_notes_nothing_and_the_next_one_completes_it(copy, monkeypatch):
    copy.note.write_text("the note before")
    copy.catalogue.add(4)
    real = build_index.index_lowres
    monkeypatch.setattr(build_index, "index_lowres", lambda *_, **__: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        standby_copy.main()
    assert copy.note.read_text() == "the note before"
    assert "gallery:4" in everywhere(copy)[0] and "gallery:4" not in everywhere(copy)[2]  # half done
    monkeypatch.setattr(build_index, "index_lowres", real)
    standby_copy.main()
    assert everywhere(copy) == [{f"gallery:{n}" for n in (1, 2, 3, 4)}] * 3
    assert "abc123" in copy.note.read_text()


@pytest.mark.parametrize("step", ["save_keypoints", "_store_phashes"])
@pytest.mark.parametrize("error", [KeyboardInterrupt, OSError])
def test_an_artwork_cut_off_between_its_stores_is_done_again(copy, monkeypatch, step, error):
    """A power cut, or a full disk: Qdrant has the artwork, and a later store doesn't."""
    copy.catalogue.add(4)
    with monkeypatch.context() as broken, pytest.raises((KeyboardInterrupt, SystemExit)):
        broken.setattr(index, step, lambda *_: (_ for _ in ()).throw(error("cut off")))
        standby_copy.main()
    assert "gallery:4" in everywhere(copy)[0] and index.load_keypoints(copy.settings, "gallery:4") is None
    standby_copy.main()
    assert everywhere(copy) == [{f"gallery:{n}" for n in (1, 2, 3, 4)}] * 3
    assert len(index.load_keypoints(copy.settings, "gallery:4").points) > 0
    assert "gallery:4" in copy.cache.values
    assert json.loads(copy.note.read_text())["failed"] == 0


def test_a_cache_that_lost_everything_is_filled_again_without_indexing_anew(copy, monkeypatch):
    before = dict(copy.cache.values)
    copy.cache.values.clear()
    copy.cache.sets.clear()
    monkeypatch.setattr(index, "store", lambda *_: pytest.fail("indexed again"))
    standby_copy.main()
    assert copy.cache.values == before and copy.cache.sets


def test_crops_left_by_a_removal_that_was_cut_off_go_too(copy):
    del copy.catalogue.rows["gallery:1"]
    index.ensure_crops_collection(copy.client)
    vector = np.ones(index.EMBEDDING_DIM, np.float32)
    index.store_crops(copy.client, [("gallery:1", [vector]), ("gallery:2", [vector])])
    for name in COLLECTIONS:
        copy.client.delete(name, points_selector=[index.point_id("gallery:1")])
    standby_copy.main()
    assert index.indexed_ids(copy.client, index.CROPS_COLLECTION) == {"gallery:2"}


def test_a_removal_that_was_cut_off_is_completed(copy):
    del copy.catalogue.rows["gallery:1"]
    copy.client.delete(index.COLLECTION, points_selector=[index.point_id("gallery:1")])
    standby_copy.main()
    assert everywhere(copy) == [{"gallery:2", "gallery:3"}] * 3


def test_a_picture_that_cant_be_read_is_reported_but_does_not_hold_back_the_copy(copy):
    copy.catalogue.add(4, readable=False)
    with pytest.raises(SystemExit, match="1 pictures could not be indexed"):
        standby_copy.main()
    assert json.loads(copy.note.read_text())["failed"] >= 1  # backup.sh keeps reporting it


def test_without_a_vocabulary_or_with_an_empty_catalogue_nothing_is_touched(copy):
    copy.catalogue.rows.clear()
    with pytest.raises(SystemExit, match="catalogue is empty"):
        standby_copy.main()
    copy.catalogue.add(1)
    vocabulary.path(copy.settings.data_dir).unlink()
    with pytest.raises(SystemExit, match="no vocabulary"):
        standby_copy.main()
    assert len(everywhere(copy)[0]) == 3 and not copy.note.exists()
