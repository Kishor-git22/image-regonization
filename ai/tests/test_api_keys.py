"""Creating, listing and revoking per-install API keys."""

import os

import pytest
from artlens_ai import api_keys
from artlens_ai.db import connect
from artlens_ai.settings import Settings

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")


def test_the_hash_is_sha256_hex():
    assert api_keys.hash_key("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


@pytest.mark.parametrize("label", ["", "   ", "x" * 101, "iPad\n   9  forged line", "tab\there"])
def test_a_bad_label_is_refused_before_anything_is_stored(label):
    class NoDatabase:
        def execute(self, *_):
            pytest.fail("stored")

    with pytest.raises(ValueError):
        api_keys.create(NoDatabase(), label)


@integration
def test_create_list_and_revoke_a_key():
    with connect(Settings()) as connection:
        key_id, key = api_keys.create(connection, "  Test install  ")
        try:
            assert len(key) >= 43
            stored = connection.execute("SELECT label, key_hash FROM api_keys WHERE id = %s", (key_id,)).fetchone()
            assert stored == ("Test install", api_keys.hash_key(key))  # the key itself is never stored
            listed = {row["id"]: row for row in api_keys.list_keys(connection)}
            assert listed[key_id]["revoked_at"] is None
            assert "key" not in listed[key_id] and "key_hash" not in listed[key_id]
            assert api_keys.revoke(connection, key_id) is True
            assert api_keys.revoke(connection, key_id) is False  # already revoked
            assert {row["id"]: row for row in api_keys.list_keys(connection)}[key_id]["revoked_at"] is not None
        finally:
            connection.execute("DELETE FROM api_keys WHERE id = %s", (key_id,))
            connection.commit()


@integration
def test_two_keys_are_never_the_same():
    with connect(Settings()) as connection:
        made = [api_keys.create(connection, "Twin") for _ in range(2)]
        try:
            assert made[0][1] != made[1][1]
        finally:
            connection.execute("DELETE FROM api_keys WHERE id = ANY(%s)", ([i for i, _ in made],))
            connection.commit()


@integration
def test_the_api_role_can_read_keys_but_not_change_them():
    settings = Settings()
    with connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password) as connection:
        connection.execute("SELECT id FROM api_keys LIMIT 1")
        with pytest.raises(Exception, match="permission denied"):
            connection.execute("INSERT INTO api_keys (label, key_hash) VALUES ('x', repeat('a', 64))")
