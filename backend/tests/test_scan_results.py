"""What /v1/scan returns once the matcher has decided."""

import pytest
from artlens_ai.search import Candidate, Result
from artlens_api import main
from helpers_api import ARTWORK_ROW, make_image

REGION = [[0.0, 0.0], [100.0, 0.0], [100.0, 80.0], [0.0, 80.0]]
AREA = [[0.0, 0.0], [0.5, 0.0], [0.5, 0.4], [0.0, 0.4]]


@pytest.fixture
def given(monkeypatch):
    """Fix the search result and the catalog rows the endpoint will see."""

    def arrange(result: Result, rows: dict[str, dict] | None = None, related: list[dict] | None = None):
        monkeypatch.setattr(main.search, "search", lambda *_: result)
        monkeypatch.setattr(main.catalog, "fetch", lambda connection, ids: rows or {})
        monkeypatch.setattr(main.catalog, "related", lambda connection, row: related or [])
        monkeypatch.setattr(main, "catalog_connection", lambda settings: _NoConnection())

    return arrange


class _NoConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def post(client, auth):
    return client.post("/v1/scan", headers=auth, files={"image": ("photo.jpg", make_image())})


def test_a_match_returns_the_artwork_artist_and_region(client, auth, given):
    given(
        Result(status="match", confidence=0.94, artwork_id="met:1", region=REGION, area=AREA),
        {"met:1": ARTWORK_ROW},
    )
    body = post(client, auth).json()
    assert body["status"] == "match"
    assert body["confidence"] == 0.94
    assert body["artwork"]["title"] == "Wheat Field with Cypresses"
    assert body["artwork"]["source"] == "The Metropolitan Museum of Art"
    assert body["artwork"]["licence"] == "CC0"
    assert body["artwork"]["image_url"] == "/v1/artworks/met:1/image"
    assert body["artist"] == {
        "name": "Vincent van Gogh",
        "life": "1853–1890",
        "nationality": "Dutch",
        "bio": "Dutch, 1853-1890",
    }
    assert body["match_region"] == REGION
    assert body["match_area"] == AREA


def test_museum_description_text_is_credited(client, auth, given):
    row = ARTWORK_ROW | {
        "source": "aic",
        "description": "A wheat field.",
        "description_licence": "CC BY 4.0",
    }
    given(Result(status="match", confidence=0.9, artwork_id="met:1"), {"met:1": row})
    about = post(client, auth).json()["about"]
    assert about.startswith("A wheat field.")
    assert "Art Institute of Chicago (CC BY 4.0)" in about


def test_no_description_means_no_about_text(client, auth, given):
    given(Result(status="match", confidence=0.9, artwork_id="met:1"), {"met:1": ARTWORK_ROW})
    assert post(client, auth).json()["about"] is None


def test_an_artwork_without_an_artist_still_answers(client, auth, given):
    row = ARTWORK_ROW | {"artist_name": None, "birth_year": None, "death_year": None}
    given(Result(status="match", confidence=0.9, artwork_id="met:1"), {"met:1": row})
    body = post(client, auth).json()
    assert body["status"] == "match"
    assert body["artist"] is None


def test_candidates_are_returned_with_their_artists(client, auth, given):
    second = ARTWORK_ROW | {"id": "aic:2", "title": "Another Work"}
    given(
        Result(
            status="candidates",
            confidence=0.4,
            candidates=[
                Candidate(artwork_id="met:1", inliers=20, score=0.9),
                Candidate(artwork_id="aic:2", inliers=15, score=0.8),
            ],
        ),
        {"met:1": ARTWORK_ROW, "aic:2": second},
    )
    body = post(client, auth).json()
    assert body["status"] == "candidates"
    assert [candidate["id"] for candidate in body["candidates"]] == ["met:1", "aic:2"]
    assert body["candidates"][0]["artist"]["name"] == "Vincent van Gogh"
    assert body["artwork"] is None


def test_no_match_without_a_nearest_returns_nothing_about_any_artwork(client, auth, given):
    given(Result(status="no_match", confidence=0.0))
    body = post(client, auth).json()
    assert body["status"] == "no_match"
    assert body["artwork"] is None and body["candidates"] == [] and body["about"] is None
    assert body["nearest"] is None


def test_no_match_carries_only_a_separate_nearest_artwork(client, auth, given):
    near = Candidate(artwork_id="met:1", inliers=11, score=0.4)
    given(Result(status="no_match", confidence=0.0, nearest=near), {"met:1": ARTWORK_ROW})
    body = post(client, auth).json()
    # Still a no-match: nothing is presented as the answer.
    assert body["status"] == "no_match" and body["confidence"] == 0.0
    assert body["artwork"] is None and body["candidates"] == [] and body["match_area"] is None
    assert body["nearest"]["id"] == "met:1"
    assert body["nearest"]["inliers"] == 11
    assert "artist" in body["nearest"]


def test_a_nearest_missing_from_the_catalog_is_never_sent(client, auth, given):
    near = Candidate(artwork_id="met:gone", inliers=11, score=0.4)
    given(Result(status="no_match", confidence=0.0, nearest=near), {})
    body = post(client, auth).json()
    assert body["status"] == "no_match" and body["nearest"] is None


def test_a_match_missing_from_the_catalog_is_downgraded_rather_than_guessed(client, auth, given):
    # Indexed but no longer in the catalog: answering would invent a result.
    given(Result(status="match", confidence=0.9, artwork_id="met:gone"), {})
    assert post(client, auth).json()["status"] == "no_match"


def test_candidates_missing_from_the_catalog_are_dropped(client, auth, given):
    given(
        Result(
            status="candidates",
            confidence=0.4,
            candidates=[Candidate(artwork_id="met:gone", inliers=20, score=0.9)],
        ),
        {},
    )
    assert post(client, auth).json()["status"] == "no_match"


def test_an_unprocessable_image_is_reported_as_422(client, auth, monkeypatch):
    from artlens_ai.fingerprint import ImageError

    def explode(*_):
        raise ImageError("could not decode the image")

    monkeypatch.setattr(main.search, "search", explode)
    response = post(client, auth)
    assert response.status_code == 422
    assert response.json() == {"detail": "Image could not be processed"}


def test_a_search_failure_does_not_leak_internals(client, auth, monkeypatch):
    def explode(*_):
        raise RuntimeError("qdrant password=hunter2")

    monkeypatch.setattr(main.search, "search", explode)
    response = post(client, auth)
    assert response.status_code == 500
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text


# Duplicate records: the same artwork held under two records, or by two museums.

GREAT_WAVE_AIC = ARTWORK_ROW | {
    "id": "aic:89503",
    "source": "aic",
    "title": "Under the Wave off Kanagawa",
    "duplicate_group": "aic:89503",
}
GREAT_WAVE_MET = ARTWORK_ROW | {
    "id": "met:39799",
    "source": "met",
    "title": "Under the Wave off Kanagawa",
    "duplicate_group": "aic:89503",
}


def test_a_match_lists_the_other_records_of_the_same_artwork(client, auth, given):
    given(
        Result(status="match", confidence=0.9, artwork_id="aic:89503"),
        {"aic:89503": GREAT_WAVE_AIC},
        [GREAT_WAVE_MET],
    )
    body = post(client, auth).json()
    assert body["artwork"]["id"] == "aic:89503"
    assert [d["id"] for d in body["duplicates"]] == ["met:39799"]
    assert body["duplicates"][0]["source"] == "The Metropolitan Museum of Art"


def test_a_part_and_its_whole_stay_two_choices(client, auth, given):
    part, whole = (
        ARTWORK_ROW | {"id": one, "part_of": of} for one, of in (("aic:23481", "aic:198899"), ("aic:198899", None))
    )
    found = [Candidate(artwork_id=one, inliers=30, score=0.9) for one in ("aic:23481", "aic:198899")]
    given(Result(status="candidates", confidence=0.4, candidates=found), {"aic:23481": part, "aic:198899": whole})
    assert [c["id"] for c in post(client, auth).json()["candidates"]] == ["aic:23481", "aic:198899"]


def test_an_ungrouped_match_has_no_duplicates(client, auth, given):
    given(Result(status="match", confidence=0.9, artwork_id="met:1"), {"met:1": ARTWORK_ROW})
    assert post(client, auth).json()["duplicates"] == []


def test_two_records_of_one_artwork_are_offered_as_one_candidate(client, auth, given):
    other = ARTWORK_ROW | {"id": "met:7", "title": "Another Work"}
    given(
        Result(
            status="candidates",
            confidence=0.4,
            candidates=[
                Candidate(artwork_id="aic:89503", inliers=30, score=0.9),
                Candidate(artwork_id="met:39799", inliers=28, score=0.9),
                Candidate(artwork_id="met:7", inliers=20, score=0.8),
            ],
        ),
        {"aic:89503": GREAT_WAVE_AIC, "met:39799": GREAT_WAVE_MET, "met:7": other},
    )
    body = post(client, auth).json()
    assert [c["id"] for c in body["candidates"]] == ["aic:89503", "met:7"]


GALLERY_ROW = ARTWORK_ROW | {
    "id": "gallery:abc",
    "source": "gallery",
    "source_url": None,
    "licence": "gallery",
    "credit_line": "Gallery ABC",
    "price": "₹40,000",
    "palette": [{"hex": "#2850c8", "share": 0.67}, {"hex": "#dcdc1e", "share": 0.33}],
    "skeleton_path": "images/gallery/abc-skeleton.png",
    "event_name": "Temple Lines",
    "event_starts_on": __import__("datetime").date(2026, 11, 13),
    "event_ends_on": __import__("datetime").date(2026, 11, 15),
    "gallery_name": "Gallery ABC",
    "gallery_city": "Chennai",
}


def test_a_gallery_artwork_shows_its_event_palette_and_skeleton(client, auth, given):
    given(Result(status="match", confidence=0.9, artwork_id="gallery:abc", region=REGION), {"gallery:abc": GALLERY_ROW})
    artwork = post(client, auth).json()["artwork"]
    assert artwork["source"] == "Gallery ABC"
    assert artwork["event"] == {
        "name": "Temple Lines",
        "gallery": "Gallery ABC",
        "city": "Chennai",
        "starts_on": "2026-11-13",
        "ends_on": "2026-11-15",
    }
    assert artwork["palette"] == GALLERY_ROW["palette"]
    assert artwork["skeleton_url"] == "/v1/artworks/gallery:abc/skeleton"
    assert artwork["price"] == "₹40,000"


def test_a_museum_artwork_has_no_gallery_fields(client, auth, given):
    given(Result(status="match", confidence=0.9, artwork_id="met:1", region=REGION), {"met:1": ARTWORK_ROW})
    artwork = post(client, auth).json()["artwork"]
    assert not {"event", "palette", "skeleton_url", "price"} & artwork.keys()
