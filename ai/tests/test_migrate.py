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
        "011_photo_reviewer.sql",
        "012_result_keys.sql",
    ]
    with connect(fresh_database) as connection:
        tables = {row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert {
        "artworks",
        "artists",
        "galleries",
        "events",
        "api_keys",
        "team_keys",
        "result_keys",
        "schema_migrations",
    } <= tables
    with connect(fresh_database) as connection:
        galleries = connection.execute("SELECT count(*) FROM galleries").fetchone()[0]
        orphans = connection.execute(
            "SELECT count(*) FROM events e LEFT JOIN galleries g ON g.id = e.gallery_id WHERE g.id IS NULL"
        ).fetchone()[0]
    assert galleries == 9
    assert orphans == 0


def test_the_api_looks_up_results_keys_as_its_own_role_and_can_never_make_one(fresh_database):
    """#434: only an active key of this kind passes, and the API can't add or change one."""
    from artlens_ai import api_keys, setup_api_user
    from artlens_api.main import find_results_key

    setup_api_user.run(fresh_database)
    with connect(fresh_database) as connection:
        key_id, key = api_keys.create_result_key(connection, "Test Mac")
        _, team_key = api_keys.create_team_key(connection, "Member")
        assert find_results_key(fresh_database, api_keys.hash_key(key)) == key_id
        assert find_results_key(fresh_database, api_keys.hash_key(team_key)) is None
        assert [row["label"] for row in api_keys.list_result_keys(connection)] == ["Test Mac"]
        assert api_keys.revoke_result_key(connection, key_id) is True
        assert api_keys.revoke_result_key(connection, key_id) is False
    assert find_results_key(fresh_database, api_keys.hash_key(key)) is None
    role = {"user": fresh_database.api_postgres_user, "password": fresh_database.api_postgres_password}
    for statement in (
        "INSERT INTO result_keys (label, key_hash) VALUES ('x', repeat('a', 64))",
        "UPDATE result_keys SET revoked_at = NULL",
    ):
        with connect(fresh_database, **role) as connection, pytest.raises(Exception, match="permission denied"):
            connection.execute(statement)


def test_only_a_marked_team_key_may_review_photos(fresh_database):
    """The API's own lookup (#494), run as its read-only role."""
    from artlens_ai import api_keys, setup_api_user
    from artlens_api.main import may_review_photos

    setup_api_user.run(fresh_database)
    with connect(fresh_database) as connection:
        member, _ = api_keys.create_team_key(connection, "Member")
        owner, _ = api_keys.create_team_key(connection, "Owner", reviews_photos=True)
        assert [row["reviews_photos"] for row in api_keys.list_team_keys(connection)] == [False, True]
        assert not may_review_photos(fresh_database, member)
        assert may_review_photos(fresh_database, owner)
        api_keys.revoke_team_key(connection, owner)
        assert not may_review_photos(fresh_database, owner)


def test_running_migrate_again_changes_nothing(fresh_database, caplog):
    migrate.main()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="artlens_ai.migrate"):
        migrate.main()
    assert applied_message(caplog) == "applied: nothing new"
