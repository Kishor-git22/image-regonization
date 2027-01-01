import io
import os

import httpx
import psycopg
import pytest
from artlens_ai import ingest
from artlens_ai.catalog import Artist, Artwork, upsert
from artlens_ai.db import connect, migrate
from artlens_ai.settings import Settings
from PIL import Image

pytestmark = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

TEST_DB = "artlens_test"
VAN_GOGH = Artist(name="Vincent van Gogh", birth_year=1853, death_year=1890)


def artwork(source_id: str = "1", **changes) -> Artwork:
    fields = {
        "source": "met",
        "source_id": source_id,
        "title": "Wheat Field",
        "source_url": "https://www.metmuseum.org/art/collection/search/1",
        "image_url": "https://images.metmuseum.org/a.jpg",
        "licence": "CC0",
        "artist": VAN_GOGH,
    }
    return Artwork(**(fields | changes))


@pytest.fixture
def settings(tmp_path):
    """A throwaway database, so these tests never touch the real catalog."""
    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    yield Settings(postgres_db=TEST_DB, data_dir=tmp_path)
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@pytest.fixture
def connection(settings):
    with connect(settings) as connection:
        migrate(connection)
        yield connection


def count(connection, table: str) -> int:
    return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_migrations_apply_once(settings):
    with connect(settings) as connection:
        assert migrate(connection) == [
            "001_catalog.sql",
            "002_duplicate_groups.sql",
            "003_galleries.sql",
            "004_gallery_uploads.sql",
            "005_artwork_appearance.sql",
            "006_api_keys.sql",
            "007_gallery_keys.sql",
            "008_one_install_key.sql",
            "009_team_keys.sql",
            "010_part_of.sql",
            "011_photo_reviewer.sql",
            "012_result_keys.sql",
        ]
        assert migrate(connection) == []


def test_upsert_twice_stores_one_row_and_refreshes_it(connection):
    upsert(connection, artwork())
    upsert(connection, artwork(title="Wheat Field with Cypresses"))
    assert count(connection, "artworks") == 1
    assert count(connection, "artists") == 1
    assert connection.execute("SELECT title FROM artworks").fetchone()[0] == "Wheat Field with Cypresses"


def test_two_works_by_one_artist_share_the_artist_row(connection):
    upsert(connection, artwork("1"))
    upsert(connection, artwork("2"))
    assert count(connection, "artworks") == 2
    assert count(connection, "artists") == 1


def test_database_refuses_a_work_that_is_not_cc0(connection):
    with pytest.raises(psycopg.errors.CheckViolation):
        upsert(connection, artwork(licence="In copyright"))


def test_ingest_run_stores_image_and_skips_it_next_time(settings, monkeypatch):
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), "teal").save(buffer, "JPEG")
    seen_skip_ids = []

    def fake_loader(client, settings, limit, skip_ids):
        seen_skip_ids.append(set(skip_ids))
        return [a for a in [artwork("1"), artwork("2", image_url="https://images.metmuseum.org/missing.jpg")]
                if a.id not in skip_ids]  # fmt: skip

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404) if "missing" in request.url.path else httpx.Response(200, content=buffer.getvalue())

    monkeypatch.setattr(ingest, "LOADERS", {"met": fake_loader})
    monkeypatch.setattr(ingest, "IMAGE_DELAY_SECONDS", 0)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert ingest.run("met", 10, settings, client) == {"stored": 1, "failed": 1}
        assert ingest.run("met", 10, settings, client) == {"stored": 0, "failed": 1}
    # The stored work is skipped on the second run; the failed one is offered again.
    assert seen_skip_ids == [set(), {"met:1"}]
    assert (settings.data_dir / "images/met/1.jpg").exists()
    with connect(settings) as connection:
        rows = connection.execute("SELECT id, image_path FROM artworks ORDER BY id").fetchall()
    assert rows == [("met:1", "images/met/1.jpg"), ("met:2", None)]


def test_the_api_role_can_read_but_not_write(settings, connection):
    """The API's role must not be able to change the catalog."""
    from artlens_ai import setup_api_user

    upsert(connection, artwork())
    connection.commit()
    setup_api_user.run(settings)

    read_only = connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password)
    with read_only:
        assert read_only.execute("SELECT count(*) FROM artworks").fetchone()[0] == 1
        assert read_only.execute("SELECT count(*) FROM artists").fetchone()[0] == 1
        for statement in (
            (
                "INSERT INTO artworks (id, source, source_id, title, source_url, image_url, licence)"
                " VALUES ('x','met','x','t','u','u','CC0')"
            ),
            "UPDATE artworks SET title = 'changed'",
            "DELETE FROM artworks",
            "DROP TABLE artworks",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                read_only.execute(statement)
            read_only.rollback()


def test_the_api_role_can_read_galleries_and_events_but_not_change_them(settings):
    from artlens_ai import setup_api_user

    setup_api_user.run(settings)
    read_only = connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password)
    with read_only:
        assert read_only.execute("SELECT count(*) FROM galleries").fetchone()[0] > 0
        assert read_only.execute("SELECT count(*) FROM events").fetchone()[0] > 0
        for statement in (
            "INSERT INTO galleries (name, city, latitude, longitude) VALUES ('x', 'y', 0, 0)",
            "UPDATE events SET name = 'changed'",
            "DELETE FROM galleries",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                read_only.execute(statement)
            read_only.rollback()


def test_events_cannot_end_before_they_start(settings, connection):
    gallery = connection.execute("SELECT id FROM galleries LIMIT 1").fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO events (gallery_id, name, starts_on, ends_on) VALUES (%s, 'x', '2026-11-15', '2026-11-13')",
            (gallery,),
        )


def test_the_api_role_can_be_set_up_on_a_brand_new_database(settings):
    """A fresh install creates the role before any ingest has created the tables."""
    from artlens_ai import setup_api_user

    setup_api_user.run(settings)
    setup_api_user.run(settings)  # and again, as a re-run would

    read_only = connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password)
    with read_only:
        assert read_only.execute("SELECT count(*) FROM artworks").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            read_only.execute("DELETE FROM artworks")
