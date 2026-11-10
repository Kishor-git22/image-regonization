"""What /v1/scan returns once the matcher has decided."""

import pytest
from artlens_ai.search import Candidate, Result
from artlens_api import main
from helpers_api import ARTWORK_ROW, make_image

REGION = [[0.0, 0.0], [100.0, 0.0], [100.0, 80.0], [0.0, 80.0]]


@pytest.fixture
def given(monkeypatch):
    """Fix the search result and the catalog rows the endpoint will see."""

    def arrange(result: Result, rows: dict[str, dict] | None = None):
        monkeypatch.setattr(main.search, "search", lambda *_: result)
        monkeypatch.setattr(main.catalog, "fetch", lambda connection, ids: rows or {})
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
        Result(status="match", confidence=0.94, artwork_id="met:1", region=REGION),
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


def test_no_match_returns_nothing_about_any_artwork(client, auth, given):
    given(Result(status="no_match", confidence=0.0))
    body = post(client, auth).json()
    assert body["status"] == "no_match"
    assert body["artwork"] is None and body["candidates"] == [] and body["about"] is None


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
