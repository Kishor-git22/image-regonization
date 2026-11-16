"""Withdrawing museum images stamped "Not for publication"."""

import os

import cv2
import pytest
from artlens_ai import index
from artlens_ai import withdraw_stamped as withdraw
from artlens_ai.fingerprint import fingerprint
from artlens_ai.settings import Settings
from helpers_ai import artwork, stamped

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")


def save(tmp_path, relative: str, image) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), image)


def catalog_on_disk(tmp_path) -> None:
    save(tmp_path, "images/aic/1.jpg", stamped(artwork(1, (600, 843))))
    save(tmp_path, "images/aic/2.jpg", artwork(2, (600, 843)))
    save(tmp_path, "images/met/3.jpg", stamped(artwork(3, (600, 843))))
    # A gallery's own upload, stamped or not, is never ours to withdraw.
    save(tmp_path, "images/gallery/4.jpg", stamped(artwork(4, (600, 843))))
    (tmp_path / "images" / "aic" / "broken.jpg").write_bytes(b"not an image")


def test_only_stamped_museum_images_are_found(tmp_path):
    catalog_on_disk(tmp_path)
    found = withdraw.stamped_files(Settings(data_dir=tmp_path))
    assert [artwork_id for artwork_id, _ in found] == ["aic:1", "met:3"]


def test_an_empty_data_folder_has_nothing_stamped(tmp_path):
    assert withdraw.stamped_files(Settings(data_dir=tmp_path)) == []


def test_a_dry_run_reports_and_changes_nothing(tmp_path, monkeypatch):
    catalog_on_disk(tmp_path)

    def no_services(*_):
        raise AssertionError("a dry run must not touch the index or the database")

    monkeypatch.setattr(index, "qdrant", no_services)
    monkeypatch.setattr(withdraw, "connect", no_services)
    before = sorted(path for path in tmp_path.rglob("*.jpg"))
    assert withdraw.run(Settings(data_dir=tmp_path), apply=False) == {"stamped": 2, "withdrawn": 0}
    assert sorted(path for path in tmp_path.rglob("*.jpg")) == before


@integration
def test_applying_withdraws_stamped_museum_works_and_leaves_the_rest(tmp_path, monkeypatch):
    from artlens_ai.catalog import Artwork, upsert
    from artlens_ai.db import connect, migrate

    catalog_on_disk(tmp_path)
    monkeypatch.setattr(index, "COLLECTION", "artworks_withdraw_test")
    monkeypatch.setattr(index, "WORDS_COLLECTION", "artwork_words_withdraw_test")
    monkeypatch.setattr(index, "LOWRES_WORDS_COLLECTION", "artwork_words_lowres_withdraw_test")
    monkeypatch.setattr(index, "PHASH_PREFIX", "phash-withdraw-test")
    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute("DROP DATABASE IF EXISTS artlens_withdraw_test WITH (FORCE)")
        admin.execute("CREATE DATABASE artlens_withdraw_test")
    settings = Settings(postgres_db="artlens_withdraw_test", data_dir=tmp_path)
    client, cache = index.qdrant(settings), index.valkey(settings)

    def clean() -> None:
        for collection in (index.COLLECTION, index.WORDS_COLLECTION, index.LOWRES_WORDS_COLLECTION):
            if client.collection_exists(collection):
                client.delete_collection(collection)
        for key in cache.scan_iter("phash-withdraw-test:*", count=1000):
            cache.delete(key)

    try:
        clean()
        index.ensure_collection(client)
        with connect(settings) as connection:
            migrate(connection)
            for source, number in (("aic", 1), ("aic", 2), ("met", 3)):
                upsert(
                    connection,
                    Artwork(source=source, source_id=str(number), title="t", source_url="https://x",
                            image_url="https://www.artic.edu/x.jpg", licence="CC0"),
                )  # fmt: skip
                relative = f"images/{source}/{number}.jpg"
                connection.execute(
                    "UPDATE artworks SET image_path = %s WHERE id = %s", (relative, f"{source}:{number}")
                )
                print_ = fingerprint(cv2.imread(str(tmp_path / relative)))
                index.store(client, cache, settings, f"{source}:{number}", print_)
            connection.commit()

        assert withdraw.run(settings, apply=True) == {"stamped": 2, "withdrawn": 2}

        with connect(settings) as connection:
            paths = dict(connection.execute("SELECT id, image_path FROM artworks").fetchall())
        assert paths == {"aic:1": None, "aic:2": "images/aic/2.jpg", "met:3": None}
        assert index.indexed_ids(client) == {"aic:2"}
        assert not (tmp_path / "images/aic/1.jpg").exists()
        assert not (tmp_path / "images/met/3.jpg").exists()
        assert (tmp_path / "images/aic/2.jpg").exists()
        assert (tmp_path / "images/gallery/4.jpg").exists()
        # Nothing is left to do on a second run.
        assert withdraw.run(settings, apply=True) == {"stamped": 0, "withdrawn": 0}
    finally:
        clean()
        with connect(real) as admin:
            admin.autocommit = True
            admin.execute("DROP DATABASE IF EXISTS artlens_withdraw_test WITH (FORCE)")
