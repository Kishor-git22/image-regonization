"""The artwork details the phone shows without signal (#271)."""

import json
import os
import sys

import pytest
from artlens_ai import db, phone_release, train
from artlens_ai.settings import Settings
from artlens_api import catalog, phone_artworks
from helpers_api import ARTWORK_ROW

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

SHOWN = {
    "id": "met:1",
    "title": "Wheat Field with Cypresses",
    "date": "1889",
    "medium": "Oil on canvas",
    "image_url": "/v1/artworks/met:1/image",
    "source": "The Metropolitan Museum of Art",
    "source_url": "https://www.metmuseum.org/art/collection/search/1",
    "credit_line": "Purchase, 1993",
}


def row(artwork_id="met:1", **changes):
    return ARTWORK_ROW | {"id": artwork_id, "duplicate_group": None} | changes


class Connection:
    """Answers the id query with the given rows' ids; `catalog.fetch` is replaced."""

    def __init__(self, ids):
        self.ids = ids
        self.asked = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def execute(self, query, parameters):
        self.asked = (query, parameters)
        return self

    def fetchall(self):
        return [(artwork_id,) for artwork_id in self.ids]


@pytest.fixture
def stored(monkeypatch):
    def store(*rows):
        monkeypatch.setattr(catalog, "fetch", lambda _connection, ids: {r["id"]: r for r in rows if r["id"] in ids})
        return Connection([r["id"] for r in rows])

    return store


def test_an_entry_is_what_the_app_shows_and_nothing_more(stored):
    found = phone_artworks.collect(stored(row()))
    artist = {"name": "Vincent van Gogh", "life": "1853–1890"}
    assert found == {"met:1": {"artwork": SHOWN, "artist": artist, "duplicates": []}}


def test_empty_details_are_left_out(stored):
    found = phone_artworks.collect(stored(row(date_display=None, credit_line="", artist_name=None)))["met:1"]
    assert found["artist"] is None
    assert found["artwork"] == {name: value for name, value in SHOWN.items() if name not in ("date", "credit_line")}


def test_other_records_of_the_same_artwork_are_listed(stored):
    rows = [row("met:1", duplicate_group="g"), row("aic:2", source="aic", duplicate_group="g"), row("met:3")]
    found = phone_artworks.collect(stored(*rows))
    assert list(found) == ["aic:2", "met:1", "met:3"]
    assert [other["id"] for other in found["met:1"]["duplicates"]] == ["aic:2"]
    assert [other["id"] for other in found["aic:2"]["duplicates"]] == ["met:1"]
    assert found["met:3"]["duplicates"] == []


def test_duplicates_are_in_id_order_whatever_order_the_database_gives(stored):
    rows = [row(artwork_id, duplicate_group="g") for artwork_id in ("met:3", "met:1", "met:2")]
    found = phone_artworks.collect(stored(*rows))
    assert {name: [other["id"] for other in entry["duplicates"]] for name, entry in found.items()} == {
        "met:1": ["met:2", "met:3"],
        "met:2": ["met:1", "met:3"],
        "met:3": ["met:1", "met:2"],
    }


def test_the_release_accepts_what_this_writes(stored):
    """Both commands agree on the shape of the file."""
    artworks = phone_artworks.collect(stored(row(), row("aic:2", source="aic", artist_name=None)))
    data = json.dumps({"format": phone_artworks.FORMAT, "artworks": artworks}).encode()
    assert json.loads(phone_release.details(data, ["aic:2", "met:1"]))["artworks"] == artworks


def test_only_the_museums_are_asked_for(stored):
    connection = stored(row())
    phone_artworks.collect(connection)
    query, parameters = connection.asked
    assert parameters == (["met", "aic"],)
    assert "event_id IS NULL" in query


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (str(folder.resolve()), str(folder.resolve())))
    settings = Settings(
        _env_file=None, postgres_db="db", api_postgres_password="p", valkey_password="v", qdrant_api_key="q"
    )
    monkeypatch.setattr(phone_artworks, "Settings", lambda: settings)
    return folder


def run(monkeypatch, out):
    monkeypatch.setattr(sys, "argv", ["phone_artworks", "--out", str(out)])
    phone_artworks.main()


def test_the_file_is_written_with_the_read_only_role(data, monkeypatch, stored):
    asked = {}
    connection = stored(row(title="Café"))
    monkeypatch.setattr(db, "connect", lambda _settings, **role: asked.update(role) or connection)
    run(monkeypatch, data / "models/artworks.json")
    body = json.loads((data / "models/artworks.json").read_text(encoding="utf-8"))
    assert body["format"] == 1
    assert body["artworks"]["met:1"]["artwork"]["title"] == "Café"
    assert asked["user"] == "artlens_api"
    assert [path.name for path in (data / "models").iterdir()] == ["artworks.json"]


def test_an_empty_catalogue_writes_nothing(data, monkeypatch, stored):
    monkeypatch.setattr(db, "connect", lambda *_args, **_role: stored())
    with pytest.raises(SystemExit, match="no museum artworks"):
        run(monkeypatch, data / "artworks.json")
    assert not data.exists()


@pytest.mark.parametrize("out, message", [("artworks.json", "exists already"), ("../x.json", "outside the allowed")])
def test_other_files_are_never_touched(data, monkeypatch, capsys, out, message):
    data.mkdir()
    (data / "artworks.json").write_text("mine")
    with pytest.raises(SystemExit):
        run(monkeypatch, data / out)
    assert message in capsys.readouterr().err
    assert (data / "artworks.json").read_text() == "mine"


@integration
def test_the_read_only_role_can_read_everything_it_needs():
    settings = Settings()
    with db.connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password) as connection:
        found = phone_artworks.collect(connection)
        # CI's catalogue is empty, and then collect stops before this query: a missing grant would fail here.
        assert catalog.fetch(connection, ["met:none"]) == {}
    assert all(artwork_id == entry["artwork"]["id"] for artwork_id, entry in found.items())
