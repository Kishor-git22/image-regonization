"""Photos visitors choose to send after a no-match (#494)."""

import json
import logging
import os
import stat
import threading
import time
from datetime import date, timedelta

import pytest
import redis
from artlens_api import activity, contributions, errors, main
from artlens_api.config import Settings, get_settings
from artlens_api.main import app
from conftest import test_settings as api_settings
from helpers_api import GALLERY_API_KEY, make_image
from test_gallery_uploads import gps_photo

DAY = date(2026, 12, 31)


@pytest.fixture(autouse=True)
def on_new_years_eve(monkeypatch):
    monkeypatch.setattr(contributions, "today", lambda: DAY)


@pytest.fixture
def switched_on(client):
    app.dependency_overrides[get_settings] = lambda: api_settings().model_copy(
        update={"photo_contributions_enabled": True}
    )


@pytest.fixture
def folder(clients):
    return clients["ai"].data_dir / "contributions"


def send(client, auth, photo=None, **fields):
    files = {"image": ("photo.jpg", photo or make_image(), "image/jpeg")}
    return client.post("/v1/contributions", headers=auth, files=files, data={"consent": "true"} | fields)


# ---------- the switch and the consent ----------


def test_it_is_off_unless_switched_on(client, auth, folder):
    assert Settings.model_fields["photo_contributions_enabled"].default is False
    assert client.get("/v1/contributions", headers=auth).json() == {"open": False, "keep_days": 90}
    assert send(client, auth).status_code == 404
    assert not folder.exists()


def test_switched_on_it_says_so(client, auth, switched_on):
    assert client.get("/v1/contributions", headers=auth).json() == {"open": True, "keep_days": 90}


@pytest.mark.parametrize("fields", [{"consent": "false"}, {"consent": ""}, {"consent": None}])
def test_nothing_is_kept_without_a_yes(client, auth, switched_on, folder, monkeypatch, fields):
    monkeypatch.setattr(main, "read_image", lambda _: pytest.fail("decoded"))
    data = {name: value for name, value in fields.items() if value is not None}
    files = {"image": ("photo.jpg", make_image(), "image/jpeg")}
    assert client.post("/v1/contributions", headers=auth, files=files, data=data).status_code == 422
    assert not folder.exists()


def test_a_scan_still_stores_nothing(client, auth, switched_on, no_match, folder):
    files = {"image": ("photo.jpg", make_image(), "image/jpeg")}
    assert client.post("/v1/scan", headers=auth, files=files).json()["status"] == "no_match"
    assert not folder.exists()


# ---------- what is kept ----------


def test_the_photo_is_kept_alone_without_its_hidden_data(client, auth, switched_on, folder):
    response = send(client, auth, gps_photo(), title="  Sunflowers ")
    assert response.status_code == 201
    assert response.json()["delete_on"] == (DAY + timedelta(days=90)).isoformat() == "2027-03-31"
    [stored] = folder.iterdir()
    assert sorted(path.name for path in stored.iterdir()) == ["details.json", "photo.jpg"]
    photo = (stored / "photo.jpg").read_bytes()
    assert photo.startswith(b"\xff\xd8\xff") and b"Secret Phone" not in photo and b"Exif" not in photo
    assert json.loads((stored / "details.json").read_text("utf-8")) == {"received": "2026-12-31", "title": "Sunflowers"}


@pytest.mark.parametrize("fields", [{}, {"title": ""}, {"title": "   "}])
def test_the_name_may_be_unknown(client, auth, switched_on, folder, fields):
    assert send(client, auth, **fields).status_code == 201
    [stored] = folder.iterdir()
    assert json.loads((stored / "details.json").read_text("utf-8"))["title"] is None


def test_only_the_servers_own_user_can_open_the_folders(client, auth, switched_on, folder):
    folder.mkdir(mode=0o755)
    send(client, auth)
    [stored] = folder.iterdir()
    assert [stat.S_IMODE(path.stat().st_mode) for path in (folder, stored)] == [0o700, 0o700]


def test_neither_the_code_nor_the_title_is_stored_or_logged(client, auth, switched_on, folder, caplog):
    with caplog.at_level(logging.DEBUG):
        code = send(client, auth, title="My secret find").json()["code"]
        client.post("/v1/contributions/delete", headers=auth, data={"code": "WRONG" + code})
        [stored] = folder.iterdir()
        kept = stored.name + (stored / "details.json").read_text("utf-8")
        client.post("/v1/contributions/delete", headers=auth, data={"code": code})
    for text in (code, code.replace("-", "")):
        assert text not in caplog.text and text.lower() not in kept.lower()
    assert "My secret find" not in caplog.text


# ---------- refusals ----------


@pytest.mark.parametrize(
    ("photo", "status"), [(b"not an image", 415), (make_image()[:100], 422), (make_image(size=(20, 20)), 422)]
)
def test_a_bad_photo_is_refused_and_not_kept(client, auth, switched_on, folder, photo, status):
    assert send(client, auth, photo).status_code == status
    assert not folder.exists()


def test_a_photo_over_8_mb_is_refused(client, auth, switched_on):
    headers = auth | {"Content-Length": str(9 * 1024 * 1024)}
    assert client.post("/v1/contributions", headers=headers, content=b"").status_code == 413


def test_a_long_title_is_refused(client, auth, switched_on, folder):
    assert send(client, auth, title="x" * 201).status_code == 422
    assert not folder.exists()


def test_every_call_needs_a_key(client, switched_on):
    assert client.get("/v1/contributions").status_code == 401
    assert send(client, {}).status_code == 401
    assert client.post("/v1/contributions/delete", data={"code": "x"}).status_code == 401


def test_a_key_can_send_ten_a_day_and_another_key_still_can(client, auth, switched_on, monkeypatch):
    windows, closed = {}, {}
    real_allow = main.allow

    def recording(cache, bucket, limit, fail_closed=False, window=60):
        windows[bucket.split(":")[0]], closed[bucket.split(":")[0]] = window, fail_closed
        return real_allow(cache, bucket, limit, fail_closed, window)

    monkeypatch.setattr(main, "allow", recording)
    assert [send(client, auth).status_code for _ in range(11)] == [201] * 10 + [429]
    assert windows["contribute-key"] == windows["contribute-ip"] == 24 * 3600
    assert closed["contribute-key"] and closed["contribute-ip"]  # both fail closed
    assert send(client, {"X-API-Key": GALLERY_API_KEY}).status_code == 201


def test_a_network_has_its_own_limit(client, auth, switched_on, monkeypatch):
    monkeypatch.setattr(main, "CONTRIBUTIONS_PER_CLIENT_PER_DAY", 1)
    assert send(client, auth).status_code == 201
    assert send(client, {"X-API-Key": GALLERY_API_KEY}).status_code == 429


def test_without_the_limit_store_no_photo_is_kept(client, clients, auth, switched_on, folder, monkeypatch):
    def down():
        raise redis.ConnectionError("down")

    monkeypatch.setattr(clients["valkey"], "pipeline", down)
    assert send(client, auth).status_code == 503
    assert not folder.exists()


def test_a_full_folder_takes_no_more_and_says_it_is_closed(client, auth, switched_on, folder, monkeypatch):
    monkeypatch.setattr(contributions, "MAX_STORED", 1)
    assert send(client, auth).status_code == 201
    assert client.get("/v1/contributions", headers=auth).json()["open"] is False
    monkeypatch.setattr(main, "read_image", lambda _: pytest.fail("decoded"))
    response = send(client, auth)
    assert (response.status_code, response.json()["detail"]) == (503, main.NOT_TAKING_PHOTOS)
    assert len(list(folder.iterdir())) == 1


def test_the_last_place_filled_meanwhile_is_a_503_too(client, auth, switched_on, monkeypatch):
    answers = iter([False, True])  # free when asked first, taken by the time the photo is ready
    monkeypatch.setattr(contributions, "is_full", lambda _: next(answers))
    assert send(client, auth).status_code == 503


def test_a_failed_save_leaves_nothing_behind(client, auth, switched_on, folder, monkeypatch):
    monkeypatch.setattr(contributions.json, "dumps", lambda *_, **__: (_ for _ in ()).throw(OSError("disk full")))
    response = send(client, auth)
    assert response.status_code == 500 and "disk full" not in response.text
    assert list(folder.iterdir()) == []


# ---------- deleting ----------


def test_the_code_deletes_only_its_own_photo_once(client, auth, switched_on, folder):
    first, second = (send(client, auth).json()["code"] for _ in range(2))
    assert first != second
    gone = client.post("/v1/contributions/delete", headers=auth, data={"code": first})
    assert (gone.status_code, gone.json()) == (200, {"deleted": True})
    assert len(list(folder.iterdir())) == 1
    assert client.post("/v1/contributions/delete", headers=auth, data={"code": first}).status_code == 404
    # Typed by hand: small letters, spaces instead of dashes. And from another phone.
    typed = f" {second.lower().replace('-', ' ')} "
    other = {"X-API-Key": GALLERY_API_KEY}
    assert client.post("/v1/contributions/delete", headers=other, data={"code": typed}).status_code == 200
    assert list(folder.iterdir()) == []


def test_a_photo_can_be_deleted_while_sending_is_switched_off(client, clients, auth, folder):
    code, _ = contributions.save(clients["ai"].data_dir, make_image(), None)
    assert send(client, auth).status_code == 404
    assert client.post("/v1/contributions/delete", headers=auth, data={"code": code}).status_code == 200
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("code", ["nope", "../../images", "*", "-"])
def test_a_wrong_code_deletes_nothing(client, clients, auth, folder, code):
    contributions.save(clients["ai"].data_dir, make_image(), None)
    assert client.post("/v1/contributions/delete", headers=auth, data={"code": code}).status_code == 404
    assert len(list(folder.iterdir())) == 1


def test_guessing_codes_is_rate_limited(client, auth):
    codes = [client.post("/v1/contributions/delete", headers=auth, data={"code": "x"}).status_code for _ in range(21)]
    assert codes == [404] * 20 + [429]


def test_photos_go_after_90_days_and_not_before(tmp_path, monkeypatch):
    contributions.save(tmp_path, make_image(), None)
    monkeypatch.setattr(contributions, "today", lambda: DAY + timedelta(days=1))
    contributions.save(tmp_path, make_image(), None)
    monkeypatch.setattr(contributions, "today", lambda: DAY + timedelta(days=89))
    assert contributions.delete_expired(tmp_path) == 0
    monkeypatch.setattr(contributions, "today", lambda: DAY + timedelta(days=90))
    assert contributions.delete_expired(tmp_path) == 1
    [left] = (tmp_path / "contributions").iterdir()
    assert left.name.startswith("2027-01-01-")


def test_old_leftovers_go_and_other_files_stay(tmp_path):
    root = tmp_path / "contributions"
    for name in (".new-old", ".new-now"):  # the new one may be another worker's photo, still being written
        (root / name).mkdir(parents=True)
    os.utime(root / ".new-old", (time.time() - 7200, time.time() - 7200))
    (root / "notes.txt").write_text("the owner's own file")
    assert contributions.delete_expired(tmp_path) == 1
    assert sorted(path.name for path in root.iterdir()) == [".new-now", "notes.txt"]


def test_one_stuck_photo_does_not_keep_the_others(tmp_path, monkeypatch, caplog):
    for _ in range(2):
        contributions.save(tmp_path, make_image(), None)
    monkeypatch.setattr(contributions, "today", lambda: DAY + timedelta(days=90))
    real, calls = contributions.shutil.rmtree, []

    def stuck_once(path):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError(str(path))
        real(path)

    monkeypatch.setattr(contributions.shutil, "rmtree", stuck_once)
    with pytest.raises(OSError, match="1 photos could not be deleted"):
        contributions.delete_expired(tmp_path)
    assert "PermissionError" in caplog.text and str(tmp_path) not in caplog.text
    assert contributions.delete_expired(tmp_path) == 1  # the next round gets it


def test_a_photo_another_worker_just_deleted_is_no_failure(tmp_path, monkeypatch):
    contributions.save(tmp_path, make_image(), None)
    monkeypatch.setattr(contributions, "today", lambda: DAY + timedelta(days=90))
    monkeypatch.setattr(contributions.shutil, "rmtree", lambda _: (_ for _ in ()).throw(FileNotFoundError()))
    assert contributions.delete_expired(tmp_path) == 0


def test_the_server_keeps_deleting_after_a_failure_and_reports_it_once_a_day(tmp_path, monkeypatch):
    rounds, reports, enough = [], [], threading.Event()

    def deleting(data_dir):
        rounds.append(data_dir)
        if len(rounds) >= 3:
            enough.set()
        raise OSError("disk gone")

    monkeypatch.setattr(contributions, "delete_expired", deleting)
    monkeypatch.setattr(contributions, "SWEEP_SECONDS", 0.01)
    monkeypatch.setattr(contributions.sentry_sdk, "capture_message", lambda text, level: reports.append((text, level)))
    stop = contributions.keep_deleting(tmp_path)
    assert enough.wait(5)
    stop()
    assert set(rounds) == {tmp_path}
    assert reports == [(contributions.OVERDUE, "error")]
    assert errors.redact(contributions.OVERDUE) == contributions.OVERDUE  # arrives readable


def test_the_deletion_runs_with_the_server(monkeypatch, clients):
    import asyncio

    events = []
    monkeypatch.setattr(main, "get_settings", api_settings)
    monkeypatch.setattr(main, "get_clients", lambda: clients)
    monkeypatch.setattr(main.activity, "configure", lambda _: None)
    monkeypatch.setattr(main.errors, "init_error_tracking", lambda _: None)
    monkeypatch.setattr(
        contributions, "keep_deleting", lambda folder: events.append(folder) or (lambda: events.append("stopped"))
    )

    async def start_and_stop():
        async with main.lifespan(app):
            assert events == [clients["ai"].data_dir]

    asyncio.run(start_and_stop())
    assert events[-1] == "stopped"


# ---------- nothing says who sent it ----------


def test_the_logs_do_not_say_who_sent_or_deleted_a_photo(client, auth, switched_on, caplog):
    phone = auth | {"X-Install-Id": "3f2a9c1e-secret-install", "X-Device-Model": "Secret Phone"}
    monitored = logging.getLogger("artlens.activity")
    before = monitored.propagate
    monitored.propagate = True
    try:
        with caplog.at_level(logging.INFO):
            code = send(client, phone).json()["code"]
            client.post("/v1/contributions/delete", headers=phone, data={"code": code})
            send(client, phone, consent="false")
            client.get("/v1/contributions", headers=phone)
    finally:
        monitored.propagate = before
    lines = [record.getMessage() for record in caplog.records if record.name == "artlens.activity"]
    assert len(lines) == 4 and "status=201" in lines[0]
    for private in ("3f2a9c1e", "Secret Phone", "testclient", "ip=", "install="):
        assert private not in "\n".join(lines)


@pytest.mark.parametrize(
    ("path", "kept"), [("/v1/contributions", False), ("/v1/contributions/delete", False), ("/v1/scan", True)]
)
def test_the_web_servers_own_log_leaves_these_requests_out(path, kept):
    args = ("203.0.113.7:5000", "POST", path, "1.1", 201)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert activity.HideUnnamed().filter(record) is kept
