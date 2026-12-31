"""Uploading artworks to a gallery event."""

import io
import json
import os

import pytest
from artlens_api import main, uploads
from artlens_api.main import app, get_clients
from fastapi.testclient import TestClient
from helpers_api import GALLERY_API_KEY, GALLERY_KEY_ID, TEST_API_KEY, make_image
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from pydantic import ValidationError

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

GOOD = {"title": "Temple at dusk", "artist": "R. Kumar", "medium": "Oil on canvas"}
KEY = {"X-API-Key": GALLERY_API_KEY}  # gallery 1's upload key
REAL_FIND_KEY_GALLERY = main.find_key_gallery


def gps_photo() -> bytes:
    """A JPEG carrying a GPS position and a camera model in its EXIF data."""
    image = Image.new("RGB", (300, 200), "teal")
    exif = Image.Exif()
    exif[0x0110] = "Secret Phone"  # camera model
    exif[0x8825] = {1: "N", 2: (13.0, 4.0, 57.0), 3: "E", 4: (80.0, 16.0, 14.0)}  # GPS
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def upload(client, event_id, photos, details, rights="true", headers=None):
    files = [("images", (f"{i}.jpg", photo, "image/jpeg")) for i, photo in enumerate(photos)]
    return client.post(
        f"/v1/events/{event_id}/artworks",
        headers=KEY if headers is None else headers,
        files=files,
        data={"details": json.dumps(details), "rights_confirmed": rights},
    )


# ---------- what an upload may contain ----------


def test_saved_photos_lose_their_gps_and_camera_details():
    original = gps_photo()
    assert b"Secret Phone" in original
    cleaned = uploads.clean_jpeg(original)
    assert b"Secret Phone" not in cleaned
    with Image.open(io.BytesIO(cleaned)) as image:
        assert image.format == "JPEG"
        assert not image.getexif()


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_saved_photos_lose_a_hidden_comment(fmt):
    buffer, text = io.BytesIO(), PngInfo()
    text.add_text("comment", "Secret place")
    options = {"comment": b"Secret place"} if fmt == "JPEG" else {"pnginfo": text}
    Image.new("RGB", (300, 200), "teal").save(buffer, fmt, **options)
    assert b"Secret place" in buffer.getvalue()
    assert b"Secret place" not in uploads.clean_jpeg(buffer.getvalue())


def test_big_photos_are_stored_at_most_2048_pixels():
    with Image.open(io.BytesIO(uploads.clean_jpeg(make_image(size=(4000, 3000))))) as image:
        assert max(image.size) == 2048


@pytest.mark.parametrize(
    ("size", "decoded"),
    [
        ((8000, 6000), (4000, 3000)),  # halved: still at least 2,048 px on the short side
        ((1000, 800), (1000, 800)),  # small photo: decoded as it is, never upscaled
    ],
)
def test_a_jpeg_is_decoded_no_smaller_than_needed_for_2048(monkeypatch, size, decoded):
    from PIL import JpegImagePlugin

    sizes = []
    original_draft = JpegImagePlugin.JpegImageFile.draft

    def recording(self, mode, target):
        result = original_draft(self, mode, target)
        sizes.append(self.size)
        return result

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "draft", recording)
    stored = uploads.clean_jpeg(make_image(size=size))
    assert sizes == [decoded]
    with Image.open(io.BytesIO(stored)) as image:
        assert max(image.size) == min(max(size), 2048)
        assert not image.getexif()


def test_an_upload_photo_with_too_many_pixels_is_refused_and_nothing_is_stored(client, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(main, "gallery_connection", lambda settings: nullcontext(object()))
    monkeypatch.setattr(uploads, "event_gallery", lambda connection, event_id: (1, "Gallery"))
    monkeypatch.setattr(uploads, "store_artworks", lambda *args: pytest.fail("a photo was stored"))
    monkeypatch.setattr(main, "MAX_PIXELS", 10_000)  # small cap, small image: same check, light in CI
    response = upload(client, 1, [make_image("PNG", (200, 200))], [GOOD])
    assert response.status_code == 422
    assert response.json()["detail"] == "Image has too many pixels"


@pytest.mark.parametrize(
    "change",
    [{"title": ""}, {"artist": "  "}, {"medium": "x" * 201}, {"price": "x" * 61}, {"extra": "no"}],
)
def test_artwork_details_are_checked(change):
    with pytest.raises(ValidationError):
        uploads.ArtworkIn(**(GOOD | change))


def test_artwork_details_are_trimmed():
    assert uploads.ArtworkIn(**(GOOD | {"title": "  Dusk  "})).title == "Dusk"


# ---------- refusals that need no database ----------


@pytest.fixture
def no_database(monkeypatch):
    monkeypatch.setattr(main, "gallery_connection", lambda settings: pytest.fail("database touched"))


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key-" + "x" * 22}])
def test_uploads_need_the_api_key(client, no_database, headers):
    assert upload(client, 1, [make_image()], [GOOD], headers=headers).status_code == 401


def test_a_scan_only_key_cannot_upload_and_nothing_is_decoded(client, no_database, monkeypatch):
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    response = upload(client, 1, [make_image()], [GOOD], headers={"X-API-Key": TEST_API_KEY})
    assert response.status_code == 403
    assert response.json() == {"detail": "This key can't add artworks. Ask the gallery for an upload key."}


def test_a_key_whose_gallery_access_is_revoked_cannot_upload(client, no_database, key_galleries):
    del key_galleries[GALLERY_KEY_ID]  # the key still scans, but its gallery lookup finds nothing
    assert upload(client, 1, [make_image()], [GOOD]).status_code == 403


def test_an_unreachable_key_store_refuses_the_upload_with_503(client, no_database, monkeypatch):
    import psycopg

    def down(*_):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(main, "find_key_gallery", down)
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 503
    assert response.json() == {"detail": "Service unavailable. Try again shortly."}


@pytest.mark.parametrize(
    ("photos", "details", "rights", "message"),
    [
        (1, [GOOD], "false", "Confirm that you own the rights to these images"),
        (1, [GOOD | {"title": ""}], "true", "Every photo needs a title, an artist and a medium"),
        (1, "not json", "true", "Every photo needs a title, an artist and a medium"),
        (2, [GOOD], "true", "Each photo needs its own details"),
        (11, [GOOD] * 11, "true", "Send between 1 and 10 photos"),
    ],
)
def test_bad_batches_are_refused_before_the_database(client, no_database, photos, details, rights, message):
    response = upload(client, 1, [make_image()] * photos, details, rights)
    assert response.status_code == 422
    assert response.json() == {"detail": message}


@pytest.mark.parametrize("event_id", ["0", "-1", "abc", str(2**63)])
def test_a_bad_event_id_is_refused(client, no_database, event_id):
    assert upload(client, event_id, [make_image()], [GOOD]).status_code == 422


def test_uploads_are_off_without_the_gallery_role(client, clients):
    clients["ai"] = clients["ai"].model_copy(update={"gallery_postgres_password": None})
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 503
    assert response.json() == {"detail": "Gallery uploads are switched off"}


def test_uploads_are_rate_limited(client, no_database):
    for _ in range(main.UPLOADS_PER_MINUTE):
        upload(client, 1, [make_image()], [GOOD], rights="false")
    response = upload(client, 1, [make_image()], [GOOD], rights="false")
    assert response.status_code == 429


def test_an_oversized_batch_is_refused_before_it_is_read(client):
    headers = KEY | {"Content-Length": str(main.MAX_BATCH_BYTES + 1)}
    response = client.post("/v1/events/1/artworks", headers=headers, content=b"")
    assert response.status_code == 413
    assert response.json() == {"detail": "The photos are larger than 80 MB in total"}


def test_a_batch_may_be_bigger_than_one_scan(client):
    headers = KEY | {"Content-Length": str(20 * 1024 * 1024)}
    assert client.post("/v1/scan", headers=headers, content=b"").status_code == 413
    assert client.post("/v1/events/1/artworks", headers=headers, content=b"").status_code != 413


# ---------- against the real database and roles ----------

TEST_DB = "artlens_uploads_test"


@pytest.fixture
def database(tmp_path):
    """A throwaway database with the real migrations, roles and grants."""
    from artlens_ai import setup_api_user
    from artlens_ai.db import connect
    from artlens_ai.settings import Settings as AiSettings

    real = AiSettings()
    if real.gallery_postgres_password is None:
        pytest.skip("GALLERY_POSTGRES_PASSWORD is not set")
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    settings = AiSettings(postgres_db=TEST_DB, data_dir=tmp_path)
    setup_api_user.run(settings)
    yield settings
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@pytest.fixture
def live(database, clients):
    from conftest import test_settings

    app.dependency_overrides[main.get_settings] = test_settings
    app.dependency_overrides[get_clients] = lambda: clients | {"ai": database}
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _event(settings) -> int:
    from artlens_ai.db import connect

    with connect(settings) as connection:
        return connection.execute(
            "SELECT e.id FROM events e JOIN galleries g ON g.id = e.gallery_id WHERE g.name = 'Gallery ABC' LIMIT 1"
        ).fetchone()[0]


def _count(settings) -> int:
    from artlens_ai.db import connect

    with connect(settings) as connection:
        return connection.execute("SELECT count(*) FROM artworks").fetchone()[0]


@integration
def test_artworks_are_uploaded_to_the_event_without_their_gps(live, database):
    from artlens_ai.db import connect

    event_id = _event(database)
    details = [GOOD, GOOD | {"title": "Second", "year": "2024", "price": "₹40,000"}]
    response = upload(live, event_id, [gps_photo(), make_image()], details)
    assert response.status_code == 201
    # The test clients have no real Qdrant, so indexing fails and the upload still succeeds.
    assert [(a["title"], a["scannable"]) for a in response.json()["artworks"]] == [
        ("Temple at dusk", False),
        ("Second", False),
    ]
    with connect(database) as connection:
        rows = connection.execute(
            "SELECT licence, source, event_id, rights_confirmed_at IS NOT NULL, credit_line, image_path, price"
            " FROM artworks ORDER BY title DESC"
        ).fetchall()
    assert [r[:5] for r in rows] == [("gallery", "gallery", event_id, True, "Gallery ABC")] * 2
    assert rows[1][6] == "₹40,000"
    assert b"Secret Phone" not in (database.data_dir / rows[0][5]).read_bytes()
    with connect(database) as connection:
        palette, skeleton = connection.execute("SELECT palette, skeleton_path FROM artworks LIMIT 1").fetchone()
    assert palette[0]["hex"].startswith("#") and 0 < palette[0]["share"] <= 1
    assert (database.data_dir / skeleton).read_bytes().startswith(b"\x89PNG")
    events = live.get("/v1/galleries/1/events", headers=KEY).json()["events"]
    assert next(e for e in events if e["id"] == event_id)["artwork_count"] == 2


@integration
def test_another_gallerys_key_cannot_upload_to_this_event(live, database, key_galleries):
    key_galleries[GALLERY_KEY_ID] = 2  # the key now belongs to Gallery EFG
    response = upload(live, _event(database), [make_image()], [GOOD])
    assert response.status_code == 403
    assert response.json() == {"detail": "This key can't add artworks to this event."}
    assert _count(database) == 0


@integration
def test_the_real_key_lookup_finds_a_keys_gallery_and_forgets_it_once_revoked(database):
    from artlens_ai import api_keys
    from artlens_ai.db import connect

    with connect(database) as connection:
        gallery = connection.execute("SELECT id FROM galleries ORDER BY id LIMIT 1").fetchone()[0]
        upload_key, _ = api_keys.create(connection, "Gallery iPad", gallery)
        scan_key, _ = api_keys.create(connection, "Visitor phone")
    try:
        assert REAL_FIND_KEY_GALLERY(database, upload_key) == gallery
        assert REAL_FIND_KEY_GALLERY(database, scan_key) is None
        with connect(database) as connection:
            api_keys.revoke(connection, upload_key)
        assert REAL_FIND_KEY_GALLERY(database, upload_key) is None
    finally:
        with connect(database) as connection:
            connection.execute("DELETE FROM api_keys WHERE id = ANY(%s)", ([upload_key, scan_key],))
            connection.commit()


@integration
def test_an_unknown_event_is_404(live, database):
    assert upload(live, 999999, [make_image()], [GOOD]).status_code == 404
    assert _count(database) == 0


@integration
def test_a_batch_with_one_bad_file_stores_nothing(live, database):
    response = upload(live, _event(database), [make_image(), b"not an image at all"], [GOOD, GOOD])
    assert response.status_code == 415
    assert _count(database) == 0
    assert not list((database.data_dir / "images" / "gallery").glob("*.jpg"))


@integration
def test_the_gallery_role_can_only_add(database):
    import psycopg
    from artlens_ai.db import connect

    role = connect(database, user=database.gallery_postgres_user, password=database.gallery_postgres_password)
    with role:
        for statement in (
            "UPDATE artworks SET title = 'x'",
            "DELETE FROM artworks",
            "INSERT INTO events (gallery_id, name, starts_on, ends_on) VALUES (1, 'x', '2026-11-13', '2026-11-13')",
            "DELETE FROM events",
            "UPDATE galleries SET name = 'x'",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                role.execute(statement)
            role.rollback()


@integration
def test_the_database_refuses_a_gallery_artwork_without_rights(database):
    import psycopg
    from artlens_ai.db import connect

    with connect(database) as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO artworks (id, source, source_id, title, licence, event_id)"
            " VALUES ('gallery:x', 'gallery', 'x', 't', 'gallery', (SELECT min(id) FROM events))"
        )


@integration
def test_a_museum_artwork_must_still_be_cc0(database):
    import psycopg
    from artlens_ai.db import connect

    with connect(database) as connection, pytest.raises(psycopg.errors.CheckViolation):
        connection.execute(
            "INSERT INTO artworks (id, source, source_id, title, source_url, image_url, licence)"
            " VALUES ('met:x', 'met', 'x', 't', 'u', 'u', 'gallery')"
        )


@integration
def test_a_new_artwork_is_indexed_straight_away(live, database, monkeypatch):
    indexed = []
    monkeypatch.setattr(
        main.build_index,
        "index_one",
        lambda settings, client, cache, artwork_id, path: indexed.append((artwork_id, path.is_file())),
    )
    response = upload(live, _event(database), [make_image()], [GOOD])
    saved = response.json()["artworks"]
    assert saved[0]["scannable"] is True
    assert indexed == [(saved[0]["id"], True)]


@integration
def test_a_failed_upload_leaves_no_skeleton_behind(live, database):
    upload(live, _event(database), [make_image(), b"not an image"], [GOOD, GOOD])
    assert not list((database.data_dir / "images" / "gallery").glob("*"))


@pytest.fixture
def fake_event(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(main, "gallery_connection", lambda settings: nullcontext(object()))
    monkeypatch.setattr(uploads, "event_gallery", lambda connection, event_id: (1, "Gallery"))


def test_a_key_from_another_gallery_is_refused_before_any_photo_is_decoded(
    client, fake_event, key_galleries, monkeypatch
):
    key_galleries[GALLERY_KEY_ID] = 2  # the event (fake_event) belongs to gallery 1
    monkeypatch.setattr(main.uploads, "clean_jpeg", lambda *_: pytest.fail("decoded"))
    monkeypatch.setattr(main.uploads, "store_artworks", lambda *_: pytest.fail("stored"))
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 403
    assert response.json() == {"detail": "This key can't add artworks to this event."}


def test_a_busy_upload_is_told_to_retry_with_no_database_connection_open(client, fake_event, monkeypatch):
    from contextlib import contextmanager

    open_now = []

    @contextmanager
    def tracked(settings):
        open_now.append(1)
        try:
            yield object()
        finally:
            open_now.pop()

    monkeypatch.setattr(main, "gallery_connection", tracked)
    waited_with = []

    def busy(timeout=None):
        waited_with.append(len(open_now))
        return False

    monkeypatch.setattr(main._upload_slots, "acquire", busy)
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 503
    assert response.headers["Retry-After"] == str(main.UPLOAD_WAIT_SECONDS)
    assert waited_with == [0]  # no connection was open while waiting for the slot


def test_an_unknown_event_is_404_before_any_photo_is_decoded(client, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(main, "gallery_connection", lambda settings: nullcontext(object()))
    monkeypatch.setattr(uploads, "event_gallery", lambda connection, event_id: None)
    monkeypatch.setattr(main, "read_image", lambda image: pytest.fail("a photo was decoded"))
    assert upload(client, 999, [make_image()], [GOOD]).status_code == 404


def test_uploads_shrink_photos_in_their_own_slot_and_save_outside_it(client, fake_event, monkeypatch):
    during_shrink, during_save = [], []
    real_clean = uploads.clean_jpeg

    def scan_slots_free() -> bool:
        taken = [main._decode_slots.acquire(blocking=False) for _ in range(main.MAX_CONCURRENT_DECODES)]
        for ok in taken:
            if ok:
                main._decode_slots.release()
        return all(taken)

    def shrinking(data):
        free = main._upload_slots.acquire(blocking=False)
        if free:
            main._upload_slots.release()
        during_shrink.append((scan_slots_free(), free))
        return real_clean(data)

    def store(connection, data_dir, event_id, gallery, items, cleaned=False):
        free = main._upload_slots.acquire(blocking=False)
        if free:
            main._upload_slots.release()
        during_save.append((cleaned, free))
        raise RuntimeError("stop here")

    monkeypatch.setattr(uploads, "clean_jpeg", shrinking)
    monkeypatch.setattr(uploads, "store_artworks", store)
    assert upload(client, 1, [make_image()], [GOOD]).status_code == 500
    assert during_shrink == [(True, False)]  # scans' slots free; the upload slot held while shrinking
    assert during_save == [(True, True)]  # saved already shrunk, with the upload slot released


@pytest.mark.parametrize("failure", ["store", "photo"])
def test_the_upload_slot_is_given_back_after_a_failure(client, fake_event, monkeypatch, failure):
    held_while_reading = []
    real_read = main.read_image

    def reading(image):
        free = main._upload_slots.acquire(blocking=False)
        if free:
            main._upload_slots.release()  # never keep a slot the test took itself
        held_while_reading.append(not free)
        return real_read(image)

    monkeypatch.setattr(main, "read_image", reading)
    if failure == "store":
        monkeypatch.setattr(uploads, "store_artworks", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
        photo, expected = make_image(), 500
    else:
        photo, expected = make_image()[:100], 422  # a broken photo, refused inside the slot
    response = upload(client, 1, [photo], [GOOD])
    assert response.status_code == expected and "disk full" not in response.text
    assert held_while_reading == [True]  # the slot really was held during the failure
    assert main._upload_slots.acquire(blocking=False)  # and is free again
    main._upload_slots.release()


def test_an_event_removed_before_saving_is_a_404_not_a_500(client, fake_event, monkeypatch):
    import psycopg

    class EventKey(psycopg.errors.ForeignKeyViolation):
        @property
        def diag(self):
            return type("Diag", (), {"constraint_name": main.EVENT_FOREIGN_KEY})()

    def vanished(*args, **kwargs):
        raise EventKey("event gone")

    monkeypatch.setattr(uploads, "store_artworks", vanished)
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 404 and response.json()["detail"] == "Event not found"


def test_uploads_wait_longer_than_scans_for_a_slot(client, fake_event, monkeypatch):
    waits = []
    monkeypatch.setattr(main._upload_slots, "acquire", lambda timeout=None: waits.append(timeout) or False)
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 503
    assert waits == [main.UPLOAD_WAIT_SECONDS] and main.UPLOAD_WAIT_SECONDS > main.DECODE_WAIT_SECONDS
    assert response.headers["Retry-After"] == str(main.UPLOAD_WAIT_SECONDS)


def test_a_rotated_large_jpeg_keeps_its_orientation_after_the_reduced_decode():
    # 8000 x 6000 landscape pixels, tagged "rotate 90" (EXIF 6): it must be stored portrait.
    exif = Image.Exif()
    exif[0x0112] = 6
    buffer = io.BytesIO()
    Image.new("RGB", (8000, 6000), "teal").save(buffer, "JPEG", exif=exif.tobytes())
    with Image.open(io.BytesIO(uploads.clean_jpeg(buffer.getvalue()))) as image:
        assert image.size == (1536, 2048)


def test_only_a_removed_event_becomes_a_404(client, fake_event, monkeypatch):
    import psycopg

    class OtherKey(psycopg.errors.ForeignKeyViolation):
        @property
        def diag(self):
            return type("Diag", (), {"constraint_name": "artworks_artist_id_fkey"})()

    monkeypatch.setattr(uploads, "store_artworks", lambda *a, **k: (_ for _ in ()).throw(OtherKey("artist gone")))
    response = upload(client, 1, [make_image()], [GOOD])
    assert response.status_code == 500  # a real error, not "Event not found"
    assert "artist gone" not in response.text


class FakeConnection:
    """Answers the artist lookup and records nothing else: enough to run store_artworks."""

    def execute(self, *_args):
        return self

    def fetchone(self):
        return (1,)

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.mark.parametrize(("cleaned", "calls"), [(True, 0), (False, 2)])
def test_store_artworks_cleans_only_photos_not_cleaned_yet(tmp_path, monkeypatch, cleaned, calls):
    photos = [make_image(size=(40, 30)), make_image(size=(30, 40))]
    seen = []
    real_clean = uploads.clean_jpeg
    monkeypatch.setattr(uploads, "clean_jpeg", lambda data: seen.append(data) or real_clean(data))
    items = [(uploads.ArtworkIn(**GOOD), photo) for photo in photos]

    saved = uploads.store_artworks(FakeConnection(), tmp_path, 1, "Gallery", items, cleaned=cleaned)

    assert len(seen) == calls
    stored = [(tmp_path / artwork["image_path"]).read_bytes() for artwork in saved]
    if cleaned:
        assert stored == photos
    else:
        assert seen == photos
