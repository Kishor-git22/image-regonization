"""The galleries map and each gallery's events."""

from datetime import date

import pytest
from artlens_api import main


class FakeConnection:
    """Answers each query with the next queued result."""

    def __init__(self, *results):
        self.results = list(results)
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append((query, params))
        self._result = self.results.pop(0)
        return self

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def database(monkeypatch):
    def arrange(*results):
        connection = FakeConnection(*results)
        monkeypatch.setattr(main, "catalog_connection", lambda settings: connection)
        return connection

    return arrange


ABC = (1, "Gallery ABC", "Chennai", 13.0827, 80.2707)


def test_lists_every_gallery_and_marks_those_with_events(client, auth, database):
    database([(*ABC, True), (2, "Gallery Z", "Guwahati", 26.1445, 91.7362, False)])
    response = client.get("/v1/galleries", headers=auth)
    assert response.status_code == 200
    assert response.json() == {
        "galleries": [
            {
                "id": 1,
                "name": "Gallery ABC",
                "city": "Chennai",
                "latitude": 13.0827,
                "longitude": 80.2707,
                "has_events": True,
            },
            {
                "id": 2,
                "name": "Gallery Z",
                "city": "Guwahati",
                "latitude": 26.1445,
                "longitude": 91.7362,
                "has_events": False,
            },
        ]
    }


def test_no_galleries_is_an_empty_list(client, auth, database):
    database([])
    assert client.get("/v1/galleries", headers=auth).json() == {"galleries": []}


def test_a_gallery_lists_its_events_with_iso_dates(client, auth, database):
    connection = database(ABC, [(7, "Temple Lines", "Ink drawings.", date(2026, 11, 13), date(2026, 11, 15), 4)])
    response = client.get("/v1/galleries/1/events", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["gallery"]["name"] == "Gallery ABC"
    assert body["events"] == [
        {
            "id": 7,
            "name": "Temple Lines",
            "description": "Ink drawings.",
            "starts_on": "2026-11-13",
            "ends_on": "2026-11-15",
            "artwork_count": 4,
        }
    ]
    # The id is bound as a parameter, never written into the SQL.
    assert all(params in (None, (1,)) for _, params in connection.queries)


def test_an_unknown_gallery_is_404(client, auth, database):
    database(None)
    response = client.get("/v1/galleries/999/events", headers=auth)
    assert response.status_code == 404
    assert response.json() == {"detail": "Gallery not found"}


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc", "1;DROP TABLE galleries", str(2**63)])
def test_a_bad_gallery_id_is_refused_before_the_database(client, auth, database, bad_id):
    connection = database()
    response = client.get(f"/v1/galleries/{bad_id}/events", headers=auth)
    assert response.status_code in (404, 422)
    assert connection.queries == []


@pytest.mark.parametrize("path", ["/v1/galleries", "/v1/galleries/1/events"])
@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key-" + "x" * 22}])
def test_galleries_need_the_api_key(client, database, path, headers):
    connection = database()
    assert client.get(path, headers=headers).status_code == 401
    assert connection.queries == []
