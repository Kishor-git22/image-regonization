import csv
import io
import json
import tarfile

import httpx
import pytest
from artlens_ai.catalog import Artwork
from artlens_ai.loaders import aic, met
from artlens_ai.settings import Settings

AIC_RECORD = {
    "id": 4,
    "title": "Priest and Boy",
    "artist_title": "Lawrence Carmichael Earle",
    "artist_display": "Lawrence Carmichael Earle\nAmerican, 1845-1921",
    "is_public_domain": True,
    "copyright_notice": None,
    "artwork_type_title": "Painting",
    "image_id": "1753b638-d4fb",
    "date_display": "n.d.",
    "medium_display": "Watercolor",
    "credit_line": "The Charles Deering Collection",
    "short_description": "A priest and a boy.",
    "is_boosted": False,
}
MET_RECORD = {
    "objectID": 2,
    "isPublicDomain": True,
    "primaryImageSmall": "https://images.metmuseum.org/CRDImages/ep/web-large/DP-1.jpg",
    "title": "Wheat Field with Cypresses",
    "artistDisplayName": "Vincent van Gogh",
    "artistDisplayBio": "Dutch, Zundert 1853–1890 Auvers-sur-Oise",
    "artistNationality": "Dutch",
    "artistBeginDate": "1853",
    "artistEndDate": "1890",
    "objectDate": "1889",
    "medium": "Oil on canvas",
    "classification": "Paintings",
    "creditLine": "Purchase, 1993",
    "objectURL": "https://www.metmuseum.org/art/collection/search/2",
}
# The shape the Met returns for a work still under copyright.
MET_COPYRIGHTED = MET_RECORD | {"objectID": 5, "isPublicDomain": False, "primaryImageSmall": ""}


def make_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        api_postgres_password="a",
        valkey_password="v",
        qdrant_api_key="q",
        data_dir=tmp_path,
    )


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected request: {request.url}")


def write_dump(tmp_path, records: list[dict]) -> None:
    path = tmp_path / "sources" / "artic-api-data.tar.bz2"
    path.parent.mkdir(parents=True)
    with tarfile.open(path, "w:bz2") as archive:
        for record in records:
            data = json.dumps(record).encode()
            member = tarfile.TarInfo(f"artic-api-data/json/artworks/{record['id']}.json")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


def write_met_csv(tmp_path, rows: list[tuple[str, str, str, str]]) -> None:
    path = tmp_path / "sources" / "MetObjects.csv"
    path.parent.mkdir(parents=True)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Object ID", "Is Public Domain", "Is Highlight", "Classification"])
        writer.writerows(rows)


def test_aic_public_domain_painting_is_mapped():
    artwork = aic.parse(AIC_RECORD)
    assert artwork.id == "aic:4"
    assert artwork.licence == "CC0"
    assert artwork.image_url == "https://www.artic.edu/iiif/2/1753b638-d4fb/full/1686,/0/default.jpg"
    assert artwork.source_url == "https://www.artic.edu/artworks/4"
    assert artwork.artist.name == "Lawrence Carmichael Earle"
    assert (artwork.artist.birth_year, artwork.artist.death_year) == (1845, 1921)
    assert artwork.artist.bio == "American, 1845-1921"
    assert artwork.description_licence == "CC BY 4.0"
    assert artwork.image_path == "images/aic/4.jpg"


@pytest.mark.parametrize(
    ("thumbnail", "width"),
    [({"width": 791, "height": 2725}, 791), ({"width": 3000}, 1686), (None, 1686), ({"width": None}, 1686)],
)
def test_aic_image_is_never_requested_wider_than_the_original(thumbnail, width):
    artwork = aic.parse(AIC_RECORD | {"thumbnail": thumbnail})
    assert artwork.image_url == f"https://www.artic.edu/iiif/2/1753b638-d4fb/full/{width},/0/default.jpg"


@pytest.mark.parametrize(
    "change",
    [
        {"is_public_domain": False},
        {"is_public_domain": None},
        {"is_public_domain": "True"},
        {"copyright_notice": "© 2020 The Artist"},
        {"artwork_type_title": "Sculpture"},
        {"image_id": None},
    ],
)
def test_aic_copyrighted_non_flat_or_imageless_work_is_dropped(change):
    assert aic.parse(AIC_RECORD | change) is None


def test_aic_load_ranks_highlights_first_and_honours_limit_and_skips(tmp_path):
    highlight = AIC_RECORD | {"id": 9, "artwork_type_title": "Print", "is_boosted": True}
    copyrighted = AIC_RECORD | {"id": 7, "is_public_domain": False}
    write_dump(tmp_path, [AIC_RECORD, copyrighted, highlight])
    settings = make_settings(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(no_network)) as client:
        assert [a.id for a in aic.load(client, settings, 10, set())] == ["aic:9", "aic:4"]
        assert [a.id for a in aic.load(client, settings, 1, set())] == ["aic:9"]
        assert [a.id for a in aic.load(client, settings, 10, {"aic:9"})] == ["aic:4"]


def test_met_candidates_are_flat_public_domain_and_ranked(tmp_path):
    write_met_csv(
        tmp_path,
        [
            ("1", "True", "False", "Prints"),
            ("2", "True", "True", "Paintings"),
            ("3", "False", "True", "Paintings"),
            ("4", "True", "False", "Vases"),
            ("5", "True", "False", "Prints|Ephemera"),
            ("6", "True", "False", "Books|Prints|Ornament & Architecture"),
        ],
    )
    assert met.candidate_ids(tmp_path / "sources" / "MetObjects.csv") == ["2", "1", "5"]


def test_met_public_domain_painting_is_mapped():
    artwork = met.parse(MET_RECORD)
    assert artwork.id == "met:2"
    assert artwork.licence == "CC0"
    # No full image in this record, so the small one is used.
    assert artwork.image_url == MET_RECORD["primaryImageSmall"]
    assert artwork.artist.name == "Vincent van Gogh"
    assert (artwork.artist.birth_year, artwork.artist.death_year) == (1853, 1890)
    assert artwork.artist.nationality == "Dutch"


@pytest.mark.parametrize(
    "record",
    [MET_COPYRIGHTED, MET_RECORD | {"primaryImageSmall": ""}, MET_RECORD | {"isPublicDomain": None}],
)
def test_met_copyrighted_or_imageless_work_is_dropped(record):
    assert met.parse(record) is None


def test_met_load_rechecks_public_domain_and_skips_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(met, "REQUEST_DELAY_SECONDS", 0)
    write_met_csv(
        tmp_path,
        [("1", "True", "False", "Prints"), ("2", "True", "True", "Paintings"), ("3", "False", "True", "Paintings"),
         ("5", "True", "False", "Prints")],
    )  # fmt: skip
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        object_id = request.url.path.rsplit("/", 1)[-1]
        requested.append(object_id)
        if object_id == "1":
            return httpx.Response(404)
        return httpx.Response(200, json=MET_RECORD if object_id == "2" else MET_COPYRIGHTED)

    settings = make_settings(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert [a.id for a in met.load(client, settings, 10, set())] == ["met:2"]
        # The CSV said work 5 was public domain; the API said it was not, so it was dropped.
        assert requested == ["2", "1", "5"]
        requested.clear()
        assert list(met.load(client, settings, 10, {"met:2"})) == []
        assert "2" not in requested


@pytest.mark.parametrize("source_id", ["../../etc/passwd", "a/b", "", "4.jpg"])
def test_source_id_that_could_leave_the_image_folder_is_refused(source_id):
    with pytest.raises(ValueError):
        Artwork(source="aic", source_id=source_id, title="t", source_url="u", image_url="u", licence="CC0")


def test_the_met_full_image_is_preferred_when_there_is_one():
    from artlens_ai.loaders import met

    full = "https://images.metmuseum.org/CRDImages/ep/original/DP-1.jpg"
    assert met.parse(MET_RECORD | {"primaryImage": full}).image_url == full
