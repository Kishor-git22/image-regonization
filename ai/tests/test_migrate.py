"""The migrate command run by deploys, against a throwaway database."""

import logging
import os

import pytest
from artlens_ai import migrate
from artlens_ai.db import connect
from artlens_ai.settings import Settings

pytestmark = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

TEST_DB = "artlens_migrate_test"


@pytest.fixture
def fresh_database(monkeypatch, tmp_path):
    """An empty database, so the command never touches the real catalog."""
    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    settings = Settings(postgres_db=TEST_DB, data_dir=tmp_path)
    monkeypatch.setattr(migrate, "Settings", lambda: settings)
    yield settings
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


def applied_message(caplog) -> str:
    return next(record.getMessage() for record in caplog.records if record.getMessage().startswith("applied:"))


def test_migrate_applies_every_pending_migration_to_a_fresh_database(fresh_database, caplog):
    with caplog.at_level(logging.INFO, logger="artlens_ai.migrate"):
        migrate.main()
    applied = [name.strip() for name in applied_message(caplog).removeprefix("applied:").split(",")]
    assert applied == [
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
    ]
    with connect(fresh_database) as connection:
        tables = {row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert {"artworks", "artists", "galleries", "events", "api_keys", "team_keys", "schema_migrations"} <= tables
    with connect(fresh_database) as connection:
        galleries = connection.execute("SELECT count(*) FROM galleries").fetchone()[0]
        orphans = connection.execute(
            "SELECT count(*) FROM events e LEFT JOIN galleries g ON g.id = e.gallery_id WHERE g.id IS NULL"
        ).fetchone()[0]
    assert galleries == 9
    assert orphans == 0


def test_running_migrate_again_changes_nothing(fresh_database, caplog):
    migrate.main()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="artlens_ai.migrate"):
        migrate.main()
    assert applied_message(caplog) == "applied: nothing new"
