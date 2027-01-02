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


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<p>One.</p>\n<p>Two <em>words</em>.</p>\n", "One.\n\nTwo words."),
        ("<p>One.</p><p>Two.</p>", "One.\n\nTwo."),
        ('<p>See <a href="https://www.artic.edu/a?b=1&artist_ids=2">these works</a>.</p>', "See these works."),
        ("<p>Line one,<br />\n   line two</br>line three.<br>Four.</p>", "Line one,\nline two\nline three.\nFour."),
        ("<p>&quot;Tea &amp; milk&quot;&nbsp;&eacute;t&#233;</p>", '"Tea & milk" été'),
        ("<p>U. S. A.&lt;BR&gt;<br>West, 3 &lt; 4</p>", "U. S. A.\n\nWest, 3 < 4"),
        ("<table><tr><td>umi</td><td>sea</td></tr><tr><td>yama</td></tr></table>", "umi sea\n\nyama"),
        ("<p>land\xadscape\nby the sea</p>", "landscape by the sea"),
        ("Plain text. \nSecond line, 5 < 6 & more.", "Plain text.\nSecond line, 5 < 6 & more."),
        ("<p> </p>", None),
        ("", None),
        (None, None),
    ],
)
def test_aic_description_becomes_plain_text(html, text):
    artwork = aic.parse(AIC_RECORD | {"short_description": None, "description": html})
    assert artwork.description == text
    assert artwork.description_licence == ("CC BY 4.0" if text else None)


def test_aic_empty_short_description_falls_back_to_the_long_one():
    artwork = aic.parse(AIC_RECORD | {"short_description": "<p></p>", "description": "<p>Long.</p>"})
    assert artwork.description == "Long."


# Real `artist_title` and `artist_display` values from the museum's file, unless marked.
@pytest.mark.parametrize(
    ("title", "display", "years"),
    [
        # One artist, in both shapes.
        ("Charles Nègre", "Charles Nègre\nFrench, 1820–1880", (1820, 1880)),
        ("David Dalhoff Neal", "David Dalhoff Neal (American, 1838–1915)", (1838, 1915)),
        ("Nadar", "Nadar (Gaspard Félix Tournachon)\nFrench, 1820–1910", (1820, 1910)),
        ("Charles Bierstadt", "Charles Bierstadt\nAmerican, born Germany, 1819-1903", (1819, 1903)),
        # Several people: the years of the last one used to be taken.
        ("Lucas Emil Vorsterman", "Lucas Emil Vorsterman (Flemish, 1595-1675)\nafter Jan Lievens (Dutch, 1607-1674)",
         (1595, 1675)),
        ("Kitao Shigemasa", "Katsukawa Shunsho\nJapanese, 1726-1792\nKitao Shigemasa\nJapanese, 1739-1820",
         (1739, 1820)),
        ("Abraham Bloemaert", "Orazio Brunetti (Italian, c. 1609–c. 1640)\nafter Abraham Bloemaert (Dutch, 1566–1651)",
         (1566, 1651)),
        ("Angelo Bertini", "Pietro Bonato (Italian, 1765-1820) and Angelo Bertini (Italian, born 1783)", (1783, None)),
        ("E. Parker", "E. Parker (English)\nafter Thomas Barker (English, 1769-1847)", (None, None)),
        ("Gillis van Breen", "Gillis van Breen (Dutch, active 1588-1622)\nafter Karel van Mander (Dutch, 1548 - 1606)",
         (None, None)),
        ("Unknown artist", "Unknown Artist (Strassburg, 15th century)\ntext by Wilhelm Schreiber (German, 1855–1932)",
         (None, None)),
        # Two people who share one line of years (made up).
        ("Jan Smit", "Jan Smit and Piet Smit\nDutch, 1600-1650", (None, None)),
        # Only one year known.
        ("Gerrit Lucasz van Schagen",
         "Gerrit Lucasz van Schagen (Dutch, born 1642)\nafter Jacques Callot (French, 1592-1635)",
         (1642, None)),
        ("Ferdinand J. Mulnier", "Ferdinand J. Mulnier\nFrench, born 1825, active 1860–1890", (1825, None)),
        ("Utagawa Kuninaga", "Utagawa Kuninaga \nJapanese, died 1827", (None, 1827)),
        # About: kept. A range, a doubt, "before" or "after": not a year.
        ("Claes Jansz. Visscher", "Claes Jansz. Visscher (Netherlandish, c. 1550–c. 1612)", (1550, 1612)),
        ("Marco Dente da Ravenna", "Marco Dente da Ravenna (Italian, about 1486–1527)", (1486, 1527)),
        ("Martin Schongauer", "Martin Schongauer\nGerman, c. 1430/50-1491", (None, None)),
        ("Johann Liss", "Johann Liss\nGerman, c.1597-1629/31", (None, None)),
        ("Nicolas Beatrizet", "Nicolas Beatrizet\nFrench, 1515-after 1565", (None, None)),
        ("Yashima Gakutei", "Yashima Gakutei\nJapanese, 1786 (?)-1868", (None, None)),
        # Working years and business years are not a life.
        ("Gabriel Salmon", "Gabriel Salmon\nFrench, active 1504-1542", (None, None)),
        ("Torii Kiyonobu II", "Torii Kiyonobu II\nJapanese, active c. 1725-61", (None, None)),
        ("Nicolò della Casa", "Nicolò della Casa (French, active in Rome, 1543–1548)", (None, None)),
        ("Alfred Sisley", "Alfred Sisley (British, active in France, 1839–1899)", (1839, 1899)),
        ("Tiffany and Company", "Tiffany and Company\nAmerican, founded 1837", (None, None)),
        ("Currier & Ives", "Currier & Ives\nAmerican, 1857-1907", (None, None)),
        ("Mortimer Luddington Menpes", "Mortimer Luddington Menpes\nAustralian, worked in England, 1855-1938",
         (1855, 1938)),
        ("Bartolomé Bermejo", "Bartolomé Bermejo (Bartolomé de Cárdenas; Spanish, documented 1468–c. 1501)",
         (None, None)),
        # "before" makes the first year a limit, not a birth.
        ("Isaac Oliver, the elder", "Attributed to Oliver Isaac, the elder (French, before 1568-1617)", (None, None)),
        ("Jean Pierre Simon", "Jean Pierre Simon (British, born before 1750-c. 1810)", (None, None)),
        # A place may follow "from"; a year may not (the second is made up).
        ("Wang Shimin", "Wang Shimin\nChinese, from Taicang, Jiangsu province, 1592-1680", (1592, 1680)),
        ("A. Painter", "A. Painter\nItalian, from 1600-1650", (None, None)),
        ("A. Painter", "A. Painter\nItalian, recorded 1600-1650", (None, None)),
        ("A. Painter", "A. Painter\nItalian, working 1600-1650", (None, None)),
        ("A. Painter", "A. Painter\nItalian, mentioned 1600-1650", (None, None)),
        # A group named after a person does not have that person's years.
        ("Workshop of Taddeo Zuccaro", "Workshop of Taddeo Zuccaro\nItalian, 1529-1566", (None, None)),
        ("Hendrick Goltzius", "Workshop of Hendrick Goltzius \nDutch, 1558–1617", (1558, 1617)),
        # No years at all.
        ("M. Chevers", "M. Chevers\nBritish, n.d.", (None, None)),
        ("Mughal", "India", (None, None)),
        ("Mughal", None, (None, None)),
        # The museum spells one name in two ways.
        ("Honoré-Victorin Daumier", "Honoré Victorin Daumier\nFrench, 1808-1879", (1808, 1879)),
        ("Benjamin West Kilburn", "B. W. Kilburn\nAmerican, 1827–1909", (1827, 1909)),
        ("Utagawa Kunisada I (Toyokuni III)", "Utagawa Kunisada (Japanese, 1786-1864)", (1786, 1864)),
        ("Frederick Nash", "Nash, Frederick (English, 1782-1856)", (1782, 1856)),
        ("Tamechika Reizei", "Reizei Tamechika\nJapanese, 1823-1864", (1823, 1864)),
        # A first name that is another artist's last name (aic:90292).
        ("Gillian James", "James Gillray (English, 1757-1815)", (None, None)),
        # Relatives are other people (made up).
        ("Jan Sadeler, I", "Aegidius Sadeler (Flemish, 1570–1629)", (None, None)),
        ("Jan Sadeler, I", "Jan Sadeler II (Flemish, 1588–1665)", (None, None)),
        # Impossible as one life (made up).
        ("A. Painter", "A. Painter\nItalian, 1500-1700", (None, None)),
    ],
)  # fmt: skip
def test_aic_years_are_taken_only_when_they_are_the_artists_own(title, display, years):
    artist = aic.parse(AIC_RECORD | {"artist_title": title, "artist_display": display}).artist
    assert artist.name == title
    assert (artist.birth_year, artist.death_year) == years


@pytest.mark.parametrize(
    ("title", "display", "bio"),
    [
        ("Charles Meryon", "Charles Meryon (French, 1821-1868)\nprinted by Pierron (French, 19th century)",
         "French, 1821-1868"),
        ("Yashima Gakutei", "Yashima Gakutei\nJapanese, 1786 (?)-1868", "Japanese, 1786 (?)-1868"),
        ("Unknown artist", "Artist unknown\n19th century", "19th century"),
        ("Hannah Humphrey", "Unkown French Artist\npublished by someone else (English, died 1818)", None),
    ],
)  # fmt: skip
def test_aic_bio_is_the_artists_own_line(title, display, bio):
    assert aic.parse(AIC_RECORD | {"artist_title": title, "artist_display": display}).artist.bio == bio


def aic_bios(tmp_path, title: str, displays: list[str]) -> list[str | None]:
    records = [
        AIC_RECORD | {"id": n, "artist_title": title, "artist_display": display} for n, display in enumerate(displays)
    ]
    write_dump(tmp_path, records)
    found = aic.read_dump(tmp_path / "sources" / "artic-api-data.tar.bz2")
    return [artwork.artist.bio for _, artwork in found]


@pytest.mark.parametrize(
    ("title", "lines", "bio"),
    [
        ("Ann Lee", ["British, 1800-1850", "English, 1800-1850", "English, 1800-1850"], "English, 1800-1850"),
        ("Ann Lee", ["English, 1800-1850", "British, 1800-1850"], "British, 1800-1850"),  # a tie: first by alphabet
        ("Unknown artist", ["French, 17th century", "French, 17th century", "Italian, n.d."], None),
        ("Utagawa School", ["Japanese, 19th century", "Japanese, 19th century"], "Japanese, 19th century"),
    ],
)
def test_aic_works_of_one_artist_all_get_the_same_bio(tmp_path, title, lines, bio):
    assert aic_bios(tmp_path, title, [f"{title}\n{line}" for line in lines]) == [bio] * len(lines)


def test_aic_a_work_without_the_artists_line_gets_the_bio_of_the_others(tmp_path):
    displays = ["Ann Lee\nEnglish, active 1850s", "Ann Lee", "Someone Else\nFrench, n.d."]
    assert aic_bios(tmp_path, "Ann Lee", displays) == ["English, active 1850s"] * 3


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


def no_waiting(monkeypatch) -> list[float]:
    """Record every sleep instead of waiting."""
    slept: list[float] = []
    monkeypatch.setattr(met.time, "sleep", slept.append)
    return slept


def test_met_load_logs_the_status_code_of_a_skipped_object(tmp_path, monkeypatch, caplog):
    no_waiting(monkeypatch)
    # The highlight painting is requested first: it fails, and the print after it still loads.
    write_met_csv(tmp_path, [("1", "True", "True", "Paintings"), ("2", "True", "False", "Prints")])
    answers = {"1": httpx.Response(503), "2": httpx.Response(200, json=MET_RECORD)}
    with httpx.Client(transport=httpx.MockTransport(lambda r: answers[r.url.path.rsplit("/", 1)[-1]])) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:2"]
    assert "met object 1 skipped: HTTP 503" in caplog.text


def test_a_refusal_pauses_then_retries_the_same_object(tmp_path, monkeypatch, caplog):
    slept = no_waiting(monkeypatch)
    write_met_csv(tmp_path, [("2", "True", "True", "Paintings")])
    answers = iter([httpx.Response(403), httpx.Response(200, json=MET_RECORD)])
    with httpx.Client(transport=httpx.MockTransport(lambda r: next(answers))) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:2"]
    assert met.REFUSAL_PAUSE_SECONDS in slept
    assert "pausing" in caplog.text and "HTTP 403" in caplog.text


def test_the_run_stops_when_the_met_keeps_refusing_after_three_pauses(tmp_path, monkeypatch, caplog):
    slept = no_waiting(monkeypatch)
    write_met_csv(tmp_path, [(str(n), "True", "False", "Prints") for n in range(1, 6)])
    requested = []

    def refusing(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(refusing)) as client:
        assert list(met.load(client, make_settings(tmp_path), 10, set())) == []
    assert slept.count(met.REFUSAL_PAUSE_SECONDS) == met.MAX_PAUSES_IN_A_ROW
    assert len(requested) == met.MAX_PAUSES_IN_A_ROW + 1  # the same object, asked again after each pause
    assert "still refusing" in caplog.text


def test_missing_objects_are_skipped_and_never_stop_the_run(tmp_path, monkeypatch):
    slept = no_waiting(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        object_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=MET_RECORD | {"objectID": 99}) if object_id == "99" else httpx.Response(404)

    # 25 missing prints, then a 26th that exists (ids sort as text, so "99" comes last).
    write_met_csv(tmp_path, [(str(n), "True", "False", "Prints") for n in [*range(1, 26), 99]])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:99"]
    assert met.REFUSAL_PAUSE_SECONDS not in slept


def test_met_load_stops_after_too_many_other_failures_in_a_row(tmp_path, monkeypatch, caplog):
    no_waiting(monkeypatch)
    write_met_csv(tmp_path, [(str(n), "True", "False", "Prints") for n in range(1, 41)])
    requested = []

    def failing(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(failing)) as client:
        assert list(met.load(client, make_settings(tmp_path), 10, set())) == []
    assert len(requested) == met.MAX_FAILURES_IN_A_ROW  # not all 40
    assert "failed 20 requests in a row" in caplog.text


def test_a_success_resets_the_count_of_failures_in_a_row(tmp_path, monkeypatch):
    no_waiting(monkeypatch)
    monkeypatch.setattr(met, "MAX_FAILURES_IN_A_ROW", 3)
    # Ids 1-5 are all non-highlight prints, so they are asked in order; 3 succeeds between failures.
    write_met_csv(tmp_path, [(str(n), "True", "False", "Prints") for n in range(1, 6)])

    def handler(request: httpx.Request) -> httpx.Response:
        object_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=MET_RECORD | {"objectID": 3}) if object_id == "3" else httpx.Response(503)

    requested = []
    with httpx.Client(transport=httpx.MockTransport(lambda r: requested.append(r) or handler(r))) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:3"]
    assert len(requested) == 5


def test_a_refusal_page_instead_of_json_is_treated_as_a_refusal_not_a_crash(tmp_path, monkeypatch, caplog):
    slept = no_waiting(monkeypatch)
    write_met_csv(tmp_path, [("2", "True", "True", "Paintings")])
    page = httpx.Response(200, text="<html>Request blocked</html>", headers={"content-type": "text/html"})
    answers = iter([page, httpx.Response(200, json=MET_RECORD)])
    with httpx.Client(transport=httpx.MockTransport(lambda r: next(answers))) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:2"]
    assert met.REFUSAL_PAUSE_SECONDS in slept
    assert "an answer that is not JSON" in caplog.text


def test_a_broken_record_that_is_not_a_web_page_is_skipped_not_paused_for(tmp_path, monkeypatch):
    slept = no_waiting(monkeypatch)
    write_met_csv(tmp_path, [("1", "True", "True", "Paintings"), ("2", "True", "False", "Prints")])
    answers = {
        "1": httpx.Response(200, text="{truncated", headers={"content-type": "application/json"}),
        "2": httpx.Response(200, json=MET_RECORD),
    }
    with httpx.Client(transport=httpx.MockTransport(lambda r: answers[r.url.path.rsplit("/", 1)[-1]])) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:2"]
    assert met.REFUSAL_PAUSE_SECONDS not in slept


def test_an_answer_between_refusals_gives_the_run_its_pauses_back(tmp_path, monkeypatch):
    slept = no_waiting(monkeypatch)
    write_met_csv(tmp_path, [("2", "True", "True", "Paintings"), ("5", "True", "False", "Prints")])
    # Object 2: refused, then found. Object 5: refused three times, then found. Without the reset
    # after object 2 the run would stop on object 5's third refusal.
    answers = iter([httpx.Response(403), httpx.Response(200, json=MET_RECORD)] + [httpx.Response(403)] * 3
                   + [httpx.Response(200, json=MET_RECORD | {"objectID": 5})])  # fmt: skip
    with httpx.Client(transport=httpx.MockTransport(lambda r: next(answers))) as client:
        assert [a.id for a in met.load(client, make_settings(tmp_path), 10, set())] == ["met:2", "met:5"]
    assert slept.count(met.REFUSAL_PAUSE_SECONDS) == 4


def test_a_missing_object_ends_a_run_of_failures(tmp_path, monkeypatch):
    no_waiting(monkeypatch)
    monkeypatch.setattr(met, "MAX_FAILURES_IN_A_ROW", 3)
    write_met_csv(tmp_path, [(str(n), "True", "False", "Prints") for n in range(1, 6)])
    statuses = {"1": 503, "2": 503, "3": 404, "4": 503, "5": 503}
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        return httpx.Response(statuses[request.url.path.rsplit("/", 1)[-1]])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert list(met.load(client, make_settings(tmp_path), 10, set())) == []
    assert len(requested) == 5  # the 404 answered, so the two failures either side never reach 3
