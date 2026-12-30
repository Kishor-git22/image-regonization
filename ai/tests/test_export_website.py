"""The website's data files (#273): only public museum fields, safe links, release notes."""

import hashlib
import json
import os
import re

import pytest
from artlens_ai import export_website as ew
from artlens_ai.release_notes import MAX_TEXT

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

AIC_IMAGE = "https://www.artic.edu/iiif/2/d763c113-194b-62a5-3e39-e2b479c5df47/full/1686,/0/default.jpg"
MET_IMAGE = "https://images.metmuseum.org/CRDImages/ep/original/DP-1.jpg"


def row(**changes):
    base = {
        "id": "met:1",
        "source": "met",
        "title": "Wheat Field with Cypresses",
        "date_display": "1889",
        "medium": "Oil on canvas",
        "source_url": "https://www.metmuseum.org/art/collection/search/1",
        "image_url": MET_IMAGE,
        "artist": "Vincent van Gogh",
    }
    return base | changes


def test_an_artwork_becomes_exactly_its_public_fields():
    assert ew.artwork_entry(row()) == {
        "id": "met:1",
        "title": "Wheat Field with Cypresses",
        "artist": "Vincent van Gogh",
        "date": "1889",
        "medium": "Oil on canvas",
        "kind": "Oil",
        "museum": "The Met",
        "page": "https://www.metmuseum.org/art/collection/search/1",
        "image": "https://images.metmuseum.org/CRDImages/ep/web-large/DP-1.jpg",
    }


@pytest.mark.parametrize(
    ("medium", "expected"),
    [
        ("Oil on canvas", "Oil"),
        ("Tempera on wood, gold ground", "Tempera"),
        ("Tempera and oil on wood", "Tempera"),  # the first one named
        ("Oil and tempera on wood", "Oil"),
        ("Distemper on cloth", "Distemper"),  # not tempera
        ("Hanging scroll; ink and color on silk", "Ink"),
        ("Inks and color on paper", "Ink"),
        ("Ink and opaque watercolor on paper", "Watercolour"),
        ("Album leaf; lacquer on paper", "Lacquer"),
        ("Fresco, transferred to canvas", "Fresco"),
        ("Pastel on paper", "Pastel"),
        ("Conté crayon on laid paper.", "Drawings"),
        ("silverpoint on light buff prepared paper", "Drawings"),
        ("Salted paper print from paper negative", "Photographs"),
        ("Woodblock print; ink and color on paper", "Prints"),
        ("Etching", "Prints"),
        ("Oil on beech, with letterpress-printed paper labels", "Oil"),
        ("Tempera on canvas, gold ground; photographic facsimile (Christ’s face on reverse)", "Tempera"),
        ("Pen and ink, wash, watercolor, lithographic crayon, and gouache on wove paper", "Watercolour"),
        ("Ink, color, and gold on gilt paper, mounted on a lacquered screen", "Ink"),
        ("Handscroll; ink and color on silk, lacquer box", "Ink"),
        ("Folding fan (chūkei); ink, color, and gold leaf on paper; bamboo ribs and lacquer", "Ink"),
        ("Colored lacquers on paper", "Lacquer"),
        ("Hanging scroll; color on silk", "Other"),
        ("Gold foil", "Other"),  # "oil" inside another word
        ("", "Other"),
        (None, "Other"),
    ],
)
def test_each_medium_falls_under_one_filter(medium, expected):
    assert ew.kind(medium) == expected


def test_a_chicago_artwork_shows_our_own_copy_never_the_museums_server():
    """The Art Institute's image server refuses to be shown on other websites (#273, #559)."""
    entry = ew.artwork_entry(
        row(id="aic:27992", source="aic", image_url=AIC_IMAGE, source_url="https://www.artic.edu/artworks/27992")
    )
    assert entry["museum"] == "Art Institute of Chicago"
    assert entry["image"] == "https://kishor-git22.github.io/artlens-pictures/aic/27992.webp"
    assert entry["page"] == "https://www.artic.edu/artworks/27992"
    assert ew.thumbnail(AIC_IMAGE) is None


@pytest.mark.parametrize("artwork_id", ["aic:", "aic:../1", "aic:1/2", "aic:1a", "aic:¹", "aic", "met:1", "gallery:1"])
def test_only_a_numbered_chicago_artwork_has_a_copy(artwork_id):
    assert ew.copy_path(artwork_id) is None
    if artwork_id.startswith("aic"):
        assert ew.artwork_entry(row(id=artwork_id, source="aic", image_url=AIC_IMAGE)) is None


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "http://images.metmuseum.org/CRDImages/ep/original/DP-1.jpg",  # not https
        "https://evil.example/x.jpg",
        "https://images.metmuseum.org.evil.example/x.jpg",
        "javascript:alert(1)",
        AIC_IMAGE,  # blocks being shown on other sites
    ],
)
def test_a_picture_not_on_an_allowed_image_server_is_refused(url):
    assert ew.thumbnail(url) is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.metmuseum.org/art/collection/search/1", "https://www.metmuseum.org/art/collection/search/1"),
        ("http://www.metmuseum.org/art/collection/search/1", None),
        ("https://www.artic.edu/artworks/1", "https://www.artic.edu/artworks/1"),
        ("http://www.artic.edu/artworks/1", None),
        ("https://evil.example/artworks/1", None),
        ("javascript:alert(1)", None),
        (None, None),
    ],
)
def test_only_museum_pages_over_https_are_linked(url, expected):
    assert ew.museum_page(url) == expected


def test_an_artwork_without_a_usable_picture_or_title_or_museum_is_left_out():
    assert ew.artwork_entry(row(image_url="https://evil.example/x.jpg")) is None
    assert ew.artwork_entry(row(title="   ")) is None
    assert ew.artwork_entry(row(source="gallery")) is None


def test_text_is_flattened_to_one_plain_line_and_cut():
    entry = ew.artwork_entry(row(title="A\nB\tC\x00 <b>D</b>", artist="ab" * 200))
    assert entry["title"] == "A B C <b>D</b>"  # kept as text; the page never reads it as HTML
    assert entry["artist"] == ("ab" * 200)[:MAX_TEXT]


@pytest.mark.parametrize(("text", "expected"), [(None, None), ("", None), ("   \n\t", None), (" a  b ", "a b")])
def test_clean_turns_missing_or_blank_text_into_none(text, expected):
    assert ew.clean(text) == expected


def test_a_missing_or_blank_artist_or_date_becomes_none():
    entry = ew.artwork_entry(row(artist=None, date_display="  "))
    assert entry["artist"] is None
    assert entry["date"] is None


def test_an_unsafe_museum_page_is_dropped_but_the_artwork_kept():
    entry = ew.artwork_entry(row(source_url="javascript:alert(1)"))
    assert entry is not None
    assert entry["page"] is None


def test_a_picture_without_an_original_size_part_is_kept_as_it_is():
    url = "https://images.metmuseum.org/CRDImages/ep/web-large/DP-1.jpg"
    assert ew.thumbnail(url) == url


def test_the_query_selects_only_public_columns():
    """What the query keeps is proven on a real database below; this checks nothing private is read."""
    for private in ("image_path,", "price", "rights_confirmed_at", "api_keys", "description"):
        assert private not in ew.QUERY.split("FROM")[0]


CHANGELOG = """# Changelog

## [1.2.0](https://github.com/o/r/compare/v1.1.0...v1.2.0) (2026-12-08)


### Features

* **api:** require a token ([8f3f8f0](https://github.com/o/r/commit/8f3f8f07cc384f0805f3d5fe71e2bf81261dcc2b)), closes [#263](https://github.com/o/r/issues/263)
* **api:** require a token ([77021fd](https://github.com/o/r/commit/77021fd9d17ea8f5304b7ce11e9417ac230abae4))


### Bug Fixes

* fail closed ([7698a0a](https://github.com/o/r/commit/7698a0a8742e93662714e9beed0379f33097cea0))


### Maintenance

* **kpi:** update the KPI report ([2bd920b](https://github.com/o/r/commit/2bd920b941a4d8cd8b972dd8e3f23f6b14fe0d7f))

## [1.1.0](https://github.com/o/r/compare/v1.0.0...v1.1.0) (2026-12-07)


### Maintenance

* only chores

## [1.0.0](https://github.com/o/r/compare/v0.9.0...v1.0.0) (2026-12-06)


### Features

* first
"""


def test_releases_list_features_and_fixes_without_links_or_duplicates():
    assert ew.updates(CHANGELOG) == [
        {
            "version": "1.2.0",
            "date": "2026-12-08",
            "changes": [{"kind": "new", "text": "api: require a token"}, {"kind": "fix", "text": "fail closed"}],
        },
        {"version": "1.1.0", "date": "2026-12-07", "changes": []},
        {"version": "1.0.0", "date": "2026-12-06", "changes": [{"kind": "new", "text": "first"}]},
    ]


def test_only_the_latest_releases_are_kept():
    assert [release["version"] for release in ew.updates(CHANGELOG, limit=2)] == ["1.2.0", "1.1.0"]
    assert ew.updates(CHANGELOG, limit=0) == []


def test_an_empty_changelog_has_no_releases():
    assert ew.updates("") == []


EDGE_CHANGELOG = """* before any release
## [2.0.0](https://github.com/o/r/compare/v1.0.0...v2.0.0) (2026-12-09)

### Performance Improvements

* **matcher:** faster search ([1234567](https://github.com/o/r/commit/1234567))

### Features

* see [the docs](https://example.com/docs) now
* see [the guide](https://example.com/guide) now
* ([abcdef0](https://github.com/o/r/commit/abcdef0))
"""


def test_updates_edge_cases_performance_bold_links_empty_and_pre_release_items():
    """Performance is an improvement; bold and links are removed; empty items, items before any
    release, and the same text with a different link are each left out."""
    assert ew.updates(EDGE_CHANGELOG) == [
        {
            "version": "2.0.0",
            "date": "2026-12-09",
            "changes": [
                {"kind": "improvement", "text": "matcher: faster search"},
                {"kind": "new", "text": "see the docs now"},
                {"kind": "new", "text": "see the guide now"},
            ],
        }
    ]


def test_the_same_change_with_a_different_link_is_listed_once():
    notes = """## [1.0.0](https://x) (2026-12-01)

### Bug Fixes

* fix it ([1111111](https://github.com/o/r/commit/1111111))
* fix another thing ([3333333](https://github.com/o/r/commit/3333333))
* fix it ([2222222](https://github.com/o/r/commit/2222222))
"""
    assert ew.updates(notes)[0]["changes"] == [
        {"kind": "fix", "text": "fix it"},
        {"kind": "fix", "text": "fix another thing"},
    ]


def test_run_writes_both_files_from_the_database(tmp_path, monkeypatch):
    class Cursor:
        description = tuple(type("C", (), {"name": name}) for name in row())

        def fetchall(self):
            return [tuple(row().values()), tuple(row(id="met:2", image_url="https://evil.example/x.jpg").values())]

    class Connection:
        def execute(self, query, params):
            assert params == (["met", "aic"], "CC0")
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    root = tmp_path / "repo"
    root.mkdir()
    (root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    monkeypatch.setattr(ew, "ROOT", root)
    monkeypatch.setattr(ew, "connect", lambda _settings: Connection())
    out = tmp_path / "out"
    assert ew.run(object(), out) == (1, 3)
    assert json.loads((out / "catalogue.json").read_text()) == [ew.artwork_entry(row())]
    assert json.loads((out / "updates.json").read_text()) == ew.updates(CHANGELOG)


TEST_DB = "artlens_test_website"


@pytest.fixture
def test_settings(tmp_path):
    """A throwaway database, so this never touches the real catalog."""
    from artlens_ai.db import connect, migrate
    from artlens_ai.settings import Settings

    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    settings = Settings(postgres_db=TEST_DB, data_dir=tmp_path)
    with connect(settings) as connection:
        migrate(connection)
        connection.commit()
    yield settings
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@integration
def test_the_export_keeps_only_scannable_museum_works_never_gallery_uploads(test_settings, tmp_path):
    """A non-CC0 museum row can't be stored at all (the database refuses it), so it isn't tried here."""
    from artlens_ai.db import connect

    page = "https://www.metmuseum.org/art/collection/search/{}"
    with connect(test_settings) as connection:
        insert = (
            "INSERT INTO artworks (id, source, source_id, title, source_url, image_url, image_path, licence)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, 'CC0')"
        )
        connection.execute(insert, ("met:1", "met", "1", "Kept", page.format(1), MET_IMAGE, "met/1.jpg"))
        connection.execute(insert, ("met:2", "met", "2", "No image stored", page.format(2), MET_IMAGE, None))
        connection.execute(
            insert, ("aic:1", "aic", "1", "Art Institute", "https://www.artic.edu/artworks/1", AIC_IMAGE, "aic/1.jpg")
        )
        event = connection.execute(
            "INSERT INTO events (gallery_id, name, starts_on, ends_on)"
            " SELECT id, 'Show', '2026-12-01', '2026-12-02' FROM galleries LIMIT 1 RETURNING id"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO artworks (id, source, source_id, title, image_path, licence, event_id, rights_confirmed_at)"
            " VALUES ('gallery:1', 'gallery', '1', 'Upload', 'gallery/1.jpg', 'gallery', %s, now())",
            (event,),
        )
        connection.commit()

    assert ew.run(test_settings, tmp_path)[0] == 2
    catalogue = json.loads((tmp_path / "catalogue.json").read_text())
    assert {entry["id"] for entry in catalogue} == {"aic:1", "met:1"}


def test_the_committed_website_data_is_safe_and_complete():
    """website/data is committed (Vercel has no database): every entry must still pass the checks."""
    out = ew.ROOT / "website" / "data"
    catalogue = json.loads((out / "catalogue.json").read_text(encoding="utf-8"))
    assert catalogue
    assert len({entry["id"] for entry in catalogue}) == len(catalogue)
    assert {entry["museum"] for entry in catalogue} == set(ew.MUSEUMS.values())
    ids = [entry["id"] for entry in catalogue]
    assert ids == sorted(ids, key=lambda id_: hashlib.md5(id_.encode(), usedforsecurity=False).digest())  # mixed
    for entry in catalogue:
        assert set(entry) == {"id", "title", "artist", "date", "medium", "kind", "museum", "page", "image"}
        assert entry["museum"] in ew.MUSEUMS.values()
        copy = ew.copy_path(entry["id"])
        assert entry["image"] == (ew.COPIES_URL + copy if copy else ew.thumbnail(entry["image"]))
        assert entry["page"] is None or ew.museum_page(entry["page"]) == entry["page"]
        assert ew.clean(entry["title"]) == entry["title"]
        assert ew.kind(entry["medium"]) == entry["kind"]
    releases = json.loads((out / "updates.json").read_text(encoding="utf-8"))
    assert releases
    for release in releases:
        assert set(release) == {"version", "date", "changes"}
        assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", release["version"])
        assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", release["date"])
        for change in release["changes"]:
            assert change["kind"] in {"new", "fix", "improvement"}
            assert change["text"]
            assert "](" not in change["text"]
            assert "**" not in change["text"]
