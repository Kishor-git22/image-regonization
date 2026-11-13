"""Serving stored artwork images, and the rate limit on scanning."""

import pytest
from artlens_api import main
from artlens_api.ratelimit import MAX_SCANS_PER_WINDOW, allow
from helpers_api import make_image


class FakeConnection:
    def __init__(self, row):
        self.row = row
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append((query, params))
        return self

    def fetchone(self):
        return self.row

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def catalog_row(monkeypatch):
    def arrange(row):
        connection = FakeConnection(row)
        monkeypatch.setattr(main, "catalog_connection", lambda settings: connection)
        return connection

    return arrange


def test_a_stored_image_is_served(client, auth, clients, catalog_row):
    path = clients["ai"].data_dir / "images" / "met" / "1.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(make_image())
    catalog_row(("images/met/1.jpg",))
    response = client.get("/v1/artworks/met:1/image", headers=auth)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == make_image()


def test_an_unknown_artwork_is_404(client, auth, catalog_row):
    catalog_row(None)
    assert client.get("/v1/artworks/met:nothing/image", headers=auth).status_code == 404


def test_a_row_whose_file_is_missing_is_404(client, auth, catalog_row):
    catalog_row(("images/met/gone.jpg",))
    assert client.get("/v1/artworks/met:1/image", headers=auth).status_code == 404


@pytest.mark.parametrize("artwork_id", ["met:1' OR '1'='1", "met:1; DROP TABLE artworks", "met:1--"])
def test_the_artwork_id_travels_as_a_bound_parameter(client, auth, catalog_row, artwork_id):
    connection = catalog_row(None)
    client.get(f"/v1/artworks/{artwork_id}/image", headers=auth)
    assert connection.queries, "the request never reached the handler"
    query, params = connection.queries[0]
    # The id is never spliced into the SQL text.
    assert artwork_id not in query
    assert params == (artwork_id,)


def test_an_id_containing_an_encoded_slash_does_not_reach_the_handler(client, auth, catalog_row):
    connection = catalog_row(None)
    assert client.get("/v1/artworks/..%2F..%2Fetc%2Fpasswd/image", headers=auth).status_code == 404
    assert connection.queries == []


def test_a_path_outside_the_image_folder_is_refused(client, auth, clients, catalog_row):
    # A tampered database row must not be able to hand out an arbitrary file.
    secret = clients["ai"].data_dir / "secret.txt"
    secret.write_text("private")
    catalog_row(("../secret.txt",))
    assert client.get("/v1/artworks/met:1/image", headers=auth).status_code == 404


def test_the_image_endpoint_needs_an_api_key(client):
    assert client.get("/v1/artworks/met:1/image").status_code == 401


def test_scans_are_refused_once_the_limit_is_reached(client, auth, no_match):
    files = {"image": ("photo.jpg", make_image())}
    for _ in range(MAX_SCANS_PER_WINDOW):
        assert client.post("/v1/scan", headers=auth, files=files).status_code == 200
    response = client.post("/v1/scan", headers=auth, files=files)
    assert response.status_code == 429
    assert response.json() == {"detail": "Too many scans. Try again shortly."}


def test_the_rate_limit_key_is_hashed_so_the_secret_is_not_stored():
    class Recorder(dict):
        def pipeline(self):
            return self

        def incr(self, key):
            self["key"] = key
            return self

        def expire(self, *_, **__):
            return self

        def execute(self):
            return [1, True]

    recorder = Recorder()
    assert allow(recorder, "super-secret-key") is True
    assert "super-secret-key" not in recorder["key"]


def test_scanning_continues_when_the_cache_is_unreachable():
    import redis

    class Broken:
        def pipeline(self):
            return self

        def incr(self, _):
            return self

        def expire(self, *_, **__):
            return self

        def execute(self):
            raise redis.ConnectionError("cache down")

    # Losing the rate limit is less harmful than refusing every scan.
    assert allow(Broken(), "key") is True


def test_a_skeleton_drawing_is_served_as_png(client, auth, clients, catalog_row):
    path = clients["ai"].data_dir / "images" / "gallery" / "abc-skeleton.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(make_image("PNG"))
    connection = catalog_row(("images/gallery/abc-skeleton.png",))
    response = client.get("/v1/artworks/gallery:abc/skeleton", headers=auth)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert connection.queries[0][1] == ("gallery:abc",)
    assert "skeleton_path" in connection.queries[0][0]


def test_a_missing_skeleton_is_404(client, auth, catalog_row):
    catalog_row(None)
    assert client.get("/v1/artworks/met:1/skeleton", headers=auth).status_code == 404


def test_a_skeleton_outside_the_image_folder_is_404(client, auth, catalog_row):
    catalog_row(("../../etc/passwd",))
    assert client.get("/v1/artworks/gallery:abc/skeleton", headers=auth).status_code == 404


def test_skeletons_need_the_api_key(client, catalog_row):
    connection = catalog_row(("images/gallery/abc-skeleton.png",))
    assert client.get("/v1/artworks/gallery:abc/skeleton").status_code == 401
    assert connection.queries == []
