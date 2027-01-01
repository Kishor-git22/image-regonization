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
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO api_keys (label, key_hash, gallery_id) VALUES ('x', repeat('a', 64), 1)",
        "UPDATE api_keys SET revoked_at = now()",
        "UPDATE api_keys SET gallery_id = 1",
        "DELETE FROM api_keys",
    ],
)
def test_the_api_role_can_read_keys_but_not_change_them(statement):
    """It may add an install's scan key (label and hash only, #272), never an upload key, and never
    change, revoke or delete one."""
    settings = Settings()
    with connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password) as connection:
        connection.execute("SELECT id FROM api_keys LIMIT 1")
        with pytest.raises(Exception, match="permission denied"):
            connection.execute(statement)


def test_a_gallery_id_below_1_is_refused_before_anything_is_stored():
    class NoDatabase:
        def execute(self, *_):
            pytest.fail("stored")

    with pytest.raises(ValueError, match="no gallery 0"):
        api_keys.create(NoDatabase(), "Gallery iPad", 0)


@integration
def test_an_upload_key_belongs_to_its_gallery_and_is_listed_with_it():
    with connect(Settings()) as connection:
        gallery = connection.execute("SELECT id FROM galleries ORDER BY id LIMIT 1").fetchone()[0]
        key_id, _ = api_keys.create(connection, "Gallery iPad", gallery)
        scan_id, _ = api_keys.create(connection, "Visitor phone")
        try:
            listed = {row["id"]: row for row in api_keys.list_keys(connection)}
            assert listed[key_id]["gallery_id"] == gallery
            assert listed[scan_id]["gallery_id"] is None
        finally:
            connection.execute("DELETE FROM api_keys WHERE id = ANY(%s)", ([key_id, scan_id],))
            connection.commit()


@integration
def test_an_unknown_gallery_is_refused_and_no_key_is_made():
    with connect(Settings()) as connection:
        before = connection.execute("SELECT count(*) FROM api_keys").fetchone()[0]
        with pytest.raises(ValueError, match="no gallery 999999"):
            api_keys.create(connection, "Gallery iPad", 999999)
        assert connection.execute("SELECT count(*) FROM api_keys").fetchone()[0] == before


class _Connection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def cli(monkeypatch):
    """Run the CLI with these arguments against a stand-in connection."""
    import sys

    monkeypatch.setattr(api_keys, "connect", lambda _settings: _Connection())
    monkeypatch.setattr(api_keys, "Settings", lambda: None)

    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["api_keys", *arguments])
        api_keys.main()

    return run


def test_the_cli_makes_an_upload_key_for_a_gallery(cli, monkeypatch, capsys):
    made = []
    monkeypatch.setattr(api_keys, "create", lambda _c, label, gallery: made.append((label, gallery)) or (5, "secret"))
    cli("create", "--label", "Gallery iPad", "--gallery", "3")
    assert made == [("Gallery iPad", 3)]
    assert "Key 5 (Gallery iPad, upload key for gallery 3)" in capsys.readouterr().out


def test_the_cli_makes_a_scan_key_without_a_gallery(cli, monkeypatch, capsys):
    monkeypatch.setattr(api_keys, "create", lambda _c, label, gallery: (6, "secret"))
    cli("create", "--label", "My iPhone")
    assert "Key 6 (My iPhone, scan key)" in capsys.readouterr().out


def test_the_cli_says_why_no_key_was_made_for_an_unknown_gallery(cli, monkeypatch):
    def refuse(*_):
        raise ValueError("there is no gallery 9")

    monkeypatch.setattr(api_keys, "create", refuse)
    with pytest.raises(SystemExit, match=r"Not created: there is no gallery 9\."):
        cli("create", "--label", "Gallery iPad", "--gallery", "9")


def test_the_cli_lists_each_keys_gallery(cli, monkeypatch, capsys):
    from datetime import datetime

    made = datetime(2026, 11, 27)
    rows = [
        {"id": 1, "label": "Gallery iPad", "gallery_id": 3, "created_at": made, "revoked_at": None},
        {"id": 2, "label": "My iPhone", "gallery_id": None, "created_at": made, "revoked_at": None},
    ]
    monkeypatch.setattr(api_keys, "list_keys", lambda _c: rows)
    cli("list")
    lines = capsys.readouterr().out.splitlines()
    assert "gallery 3" in lines[0] and "scan only" in lines[1]


# ---------- team keys (#304) ----------


@pytest.mark.parametrize("label", ["", "x" * 101, "Priya\nforged"])
def test_a_bad_team_label_is_refused_before_anything_is_stored(label):
    class NoDatabase:
        def execute(self, *_):
            pytest.fail("stored")

    with pytest.raises(ValueError):
        api_keys.create_team_key(NoDatabase(), label)


@integration
def test_create_list_and_revoke_a_team_key():
    with connect(Settings()) as connection:
        key_id, key = api_keys.create_team_key(connection, "  Priya  ")
        try:
            stored = connection.execute("SELECT label, key_hash FROM team_keys WHERE id = %s", (key_id,)).fetchone()
            assert stored == ("Priya", api_keys.hash_key(key))  # the key itself is never stored
            # A team key is not an install key: it is in its own table only.
            assert connection.execute("SELECT 1 FROM api_keys WHERE key_hash = %s", (stored[1],)).fetchone() is None
            listed = {row["id"]: row for row in api_keys.list_team_keys(connection)}
            assert listed[key_id]["revoked_at"] is None and "key_hash" not in listed[key_id]
            assert listed[key_id]["reviews_photos"] is False  # only when asked for (#494)
            assert api_keys.revoke_team_key(connection, key_id) is True
            assert api_keys.revoke_team_key(connection, key_id) is False
        finally:
            connection.execute("DELETE FROM team_keys WHERE id = %s", (key_id,))
            connection.commit()


@integration
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO team_keys (label, key_hash) VALUES ('x', repeat('a', 64))",
        "UPDATE team_keys SET revoked_at = NULL",
        "UPDATE team_keys SET reviews_photos = true",
        "DELETE FROM team_keys",
    ],
)
def test_the_api_role_can_read_team_keys_but_never_make_or_change_them(statement):
    settings = Settings()
    with connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password) as connection:
        connection.execute("SELECT id FROM team_keys LIMIT 1")
        with pytest.raises(Exception, match="permission denied"):
            connection.execute(statement)


def test_the_cli_makes_lists_and_revokes_team_keys(cli, monkeypatch, capsys):
    from datetime import datetime

    asked = []
    monkeypatch.setattr(api_keys, "create_team_key", lambda _c, label, photos: asked.append(photos) or (4, "secret"))
    cli("team", "create", "--label", "Priya")
    assert "Team key 4 (Priya). Copy it now" in capsys.readouterr().out
    cli("team", "create", "--label", "Owner", "--reviews-photos")
    capsys.readouterr()
    assert asked == [False, True]
    made = datetime(2026, 12, 10)
    rows = [
        {"id": 4, "label": "Priya", "reviews_photos": True, "created_at": made, "revoked_at": None},
        {
            "id": 5,
            "label": "Arun",
            "reviews_photos": False,
            "created_at": made,
            "revoked_at": datetime(2026, 12, 11, 9, 30),
        },
    ]
    monkeypatch.setattr(api_keys, "list_team_keys", lambda _c: rows)
    cli("team", "list")
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].split() == ["4", "Priya", "created", "2026-12-10", "active", "reviews", "photos"]
    assert lines[1].split() == ["5", "Arun", "created", "2026-12-10", "revoked", "2026-12-11", "09:30"]
    assert "secret" not in out and "key_hash" not in out and api_keys.hash_key("secret") not in out
    monkeypatch.setattr(api_keys, "revoke_team_key", lambda _c, key_id: key_id == 4)
    cli("team", "revoke", "4")
    assert capsys.readouterr().out.strip() == "Revoked."
    cli("team", "revoke", "5")
    assert capsys.readouterr().out.strip() == "No active team key with that id."


def test_the_cli_says_why_no_team_key_was_made(cli, monkeypatch):
    def refuse(*_):
        raise ValueError("the label is 1 to 100 characters")

    monkeypatch.setattr(api_keys, "create_team_key", refuse)
    with pytest.raises(SystemExit, match=r"Not created: the label is 1 to 100 characters\."):
        cli("team", "create", "--label", "x")


# ---------- results keys (#434) ----------


def test_a_bad_results_label_is_refused_before_anything_is_stored():
    class NoDatabase:
        def execute(self, *_):
            pytest.fail("stored")

    with pytest.raises(ValueError):
        api_keys.create_result_key(NoDatabase(), "Mac\nforged")


def test_a_results_key_is_stored_only_as_a_hash_in_its_own_table():
    class Recorder:
        def execute(self, statement, params):
            self.asked = (statement, params)
            return self

        def fetchone(self):
            return (7,)

        def commit(self):
            self.committed = True

    connection = Recorder()
    key_id, key = api_keys.create_result_key(connection, " Test Mac ")
    statement, params = connection.asked
    assert (key_id, connection.committed) == (7, True)
    assert statement.startswith("INSERT INTO result_keys ")
    assert params == ("Test Mac", api_keys.hash_key(key))


def test_the_cli_makes_lists_and_revokes_results_keys(cli, monkeypatch, capsys):
    from datetime import datetime

    monkeypatch.setattr(api_keys, "create_result_key", lambda _c, label: (3, "secret"))
    cli("results", "create", "--label", "Test Mac")
    assert "Results key 3 (Test Mac). Copy it now" in capsys.readouterr().out
    made = datetime(2026, 12, 31)
    rows = [{"id": 3, "label": "Test Mac", "created_at": made, "revoked_at": None}]
    rows.append({"id": 4, "label": "Old", "created_at": made, "revoked_at": made})
    monkeypatch.setattr(api_keys, "list_result_keys", lambda _c: rows)
    cli("results", "list")
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["3", "Test", "Mac", "created", "2026-12-31", "active"]
    assert lines[1].split() == ["4", "Old", "created", "2026-12-31", "revoked", "2026-12-31", "00:00"]
    monkeypatch.setattr(api_keys, "revoke_result_key", lambda _c, key_id: key_id == 3)
    cli("results", "revoke", "3")
    assert capsys.readouterr().out.strip() == "Revoked."
    cli("results", "revoke", "9")
    assert capsys.readouterr().out.strip() == "No active results key with that id."


def test_the_cli_says_why_no_results_key_was_made(cli):
    with pytest.raises(SystemExit, match=r"Not created: the label is 1 to 100 characters\."):
        cli("results", "create", "--label", " ")
