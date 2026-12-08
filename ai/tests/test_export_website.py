"""The website's data files (#273): only public museum fields, safe links, release notes."""

import json
import os

import pytest
from artlens_ai import export_website as ew

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

AIC_IMAGE = "https://www.artic.edu/iiif/2/d763c113-194b-62a5-3e39-e2b479c5df47/full/1686,/0/default.jpg"
MET_IMAGE = "https://images.metmuseum.org/CRDImages/ep/original/DP-1.jpg"


def row(**changes):
    base = {
        "id": "met:1",
        "source": "met",
        "title": "Wheat Field with Cypresses",
        "date_display": "1889",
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
        "museum": "The Met",
        "page": "https://www.metmuseum.org/art/collection/search/1",
        "image": "https://images.metmuseum.org/CRDImages/ep/web-large/DP-1.jpg",
    }


def test_only_museums_whose_server_allows_other_sites_are_exported():
    """The Art Institute's image server refuses to be shown on other websites (#273): left out."""
    assert ew.MUSEUMS == {"met": "The Met"}
    assert ew.thumbnail(AIC_IMAGE) is None
    assert ew.artwork_entry(row(id="aic:1", source="aic", image_url=AIC_IMAGE)) is None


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
        ("https://www.artic.edu/artworks/1", None),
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
    entry = ew.artwork_entry(row(title="A\nB\tC\x00 <b>D</b>", artist="x" * 400))
    assert entry["title"] == "A B C <b>D</b>"  # kept as text; the page never reads it as HTML
    assert len(entry["artist"]) == ew.MAX_TEXT


def test_the_query_takes_only_scannable_open_licence_museum_works_never_gallery_uploads():
    assert "a.licence = %s" in ew.QUERY
    assert "a.event_id IS NULL" in ew.QUERY
    assert "a.image_path IS NOT NULL" in ew.QUERY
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


def test_the_real_changelog_parses():
    releases = ew.updates((ew.ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    assert 1 <= len(releases) <= ew.MAX_UPDATES
    assert all("](" not in change["text"] for release in releases for change in release["changes"])


def test_run_writes_both_files_from_the_database(tmp_path, monkeypatch):
    class Cursor:
        description = tuple(type("C", (), {"name": name}) for name in row())

        def fetchall(self):
            return [tuple(row().values()), tuple(row(id="met:2", image_url="https://evil.example/x.jpg").values())]

    class Connection:
        def execute(self, query, params):
            assert params == (["met"], "CC0")
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(ew, "connect", lambda _settings: Connection())
    assert ew.run(object(), tmp_path) == (1, len(json.loads((tmp_path / "updates.json").read_text())))
    catalogue = json.loads((tmp_path / "catalogue.json").read_text())
    assert [entry["id"] for entry in catalogue] == ["met:1"]


@integration
def test_the_export_query_runs_on_the_real_database(tmp_path):
    from artlens_ai.settings import Settings

    artworks, _ = ew.run(Settings(), tmp_path)
    catalogue = json.loads((tmp_path / "catalogue.json").read_text())
    assert len(catalogue) == artworks
    assert all(entry["image"].startswith("https://") for entry in catalogue)


def test_the_committed_website_data_is_safe_and_complete():
    """website/data is committed (Vercel has no database): every entry must still pass the checks."""
    out = ew.ROOT / "website" / "data"
    catalogue = json.loads((out / "catalogue.json").read_text(encoding="utf-8"))
    assert len(catalogue) > 1000
    assert len({entry["id"] for entry in catalogue}) == len(catalogue)
    for entry in catalogue:
        assert set(entry) == {"id", "title", "artist", "date", "museum", "page", "image"}
        assert entry["museum"] in ew.MUSEUMS.values()
        assert ew.thumbnail(entry["image"]) == entry["image"]
        assert entry["page"] is None or ew.museum_page(entry["page"]) == entry["page"]
        assert ew.clean(entry["title"]) == entry["title"]
    releases = json.loads((out / "updates.json").read_text(encoding="utf-8"))
    assert releases and all({"version", "date", "changes"} == set(release) for release in releases)
