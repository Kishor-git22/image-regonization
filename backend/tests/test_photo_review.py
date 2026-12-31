"""The owner's review of the photos visitors sent (#494): one marked team key, nobody else."""

import json
from datetime import UTC, date, datetime

import psycopg
import pytest
from artlens_ai.api_keys import hash_key
from artlens_api import contributions, keys, main
from helpers_api import GALLERY_API_KEY, TEST_API_KEY, make_image

OWNER = {"X-Team-Key": "o" * 43}
MEMBER = {"X-Team-Key": "m" * 43}
DAY = date(2026, 12, 31)
GONE = "0" * 32


@pytest.fixture(autouse=True)
def team_keys(monkeypatch):
    """Two team keys: 7 is an ordinary member's, 8 the owner's. Tests may take the owner's mark away."""
    store = {hash_key(MEMBER["X-Team-Key"]): 7, hash_key(OWNER["X-Team-Key"]): 8}
    reviewers = {8}
    monkeypatch.setattr(main, "find_team_key", lambda _settings, digest: store.get(digest))
    monkeypatch.setattr(main, "may_review_photos", lambda _settings, key_id: key_id in reviewers)
    monkeypatch.setattr(contributions, "today", lambda: DAY)
    keys.clear_cache()
    yield reviewers
    keys.clear_cache()


@pytest.fixture
def data_dir(clients):
    return clients["ai"].data_dir


@pytest.fixture
def photo(data_dir):
    contributions.save(data_dir, make_image(), "Sunflowers")
    return contributions.listing(data_dir)[0]["id"]


def calls(photo_id):
    return [
        ("GET", "/v1/team/photos", None),
        ("GET", f"/v1/team/photos/{photo_id}/image", None),
        ("POST", f"/v1/team/photos/{photo_id}/reason", {"reason": "dark"}),
        ("POST", f"/v1/team/photos/{photo_id}/delete", None),
    ]


# ---------- who may see the photos ----------


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 401),
        ({"X-API-Key": TEST_API_KEY}, 401),
        ({"X-Team-Key": TEST_API_KEY}, 401),
        ({"X-Team-Key": GALLERY_API_KEY}, 401),
        (MEMBER, 403),  # a team key alone is not enough
    ],
)
def test_only_the_owners_key_gets_in(client, data_dir, photo, headers, status):
    for method, path, form in calls(photo):
        assert client.request(method, path, headers=headers, data=form).status_code == status, path
    assert contributions.listing(data_dir)[0]["reason"] is None  # still there, and unchanged


def test_the_owners_key_opens_all_of_it(client, photo):
    assert [client.request(m, path, headers=OWNER, data=form).status_code for m, path, form in calls(photo)] == [
        200
    ] * 4


def test_taking_the_mark_away_works_at_once(client, photo, team_keys):
    assert client.get("/v1/team/photos", headers=OWNER).status_code == 200
    team_keys.clear()
    assert client.get("/v1/team/photos", headers=OWNER).status_code == 403


def test_without_the_database_nobody_gets_in(client, photo, monkeypatch):
    def down(*_):
        raise psycopg.OperationalError("password=secret")

    monkeypatch.setattr(main, "may_review_photos", down)
    response = client.get("/v1/team/photos", headers=OWNER)
    assert response.status_code == 503 and "secret" not in response.text


# ---------- the list ----------


def test_the_list_says_what_is_kept_and_nothing_more(client, photo):
    body = client.get("/v1/team/photos", headers=OWNER).json()
    assert (body["total"], body["to_sort"]) == (1, 1)
    assert body["reasons"] == dict.fromkeys(contributions.REASONS, 0)
    assert body["photos"] == [
        {"id": photo, "received": "2026-12-31", "delete_on": "2027-03-31", "title": "Sunflowers", "reason": None}
    ]


def test_no_photos_yet(client):
    body = client.get("/v1/team/photos", headers=OWNER).json()
    assert (body["total"], body["to_sort"], body["photos"]) == (0, 0, [])


def test_oldest_first_and_only_as_many_as_asked(client, data_dir, monkeypatch):
    for day in (3, 1, 2):
        monkeypatch.setattr(contributions, "today", lambda day=day: date(2027, 1, day))
        contributions.save(data_dir, make_image(), None)
    body = client.get("/v1/team/photos?limit=2", headers=OWNER).json()
    assert [photo["received"] for photo in body["photos"]] == ["2027-01-01", "2027-01-02"]
    assert (body["total"], body["matching"]) == (3, 3)
    rest = client.get("/v1/team/photos?limit=2&skip=2", headers=OWNER).json()
    assert [photo["received"] for photo in rest["photos"]] == ["2027-01-03"]
    assert client.get("/v1/team/photos?skip=-1", headers=OWNER).status_code == 422
    assert client.get("/v1/team/photos?limit=51", headers=OWNER).status_code == 422


@pytest.mark.parametrize("damage", ["not json", "[]", None])
def test_a_photo_with_a_damaged_note_is_still_listed_and_can_be_sorted(client, data_dir, photo, damage):
    [folder] = (data_dir / "contributions").iterdir()
    if damage is None:
        (folder / "details.json").unlink()
    else:
        (folder / "details.json").write_text(damage)
    [shown] = client.get("/v1/team/photos", headers=OWNER).json()["photos"]
    assert (shown["id"], shown["title"], shown["received"]) == (photo, None, "2026-12-31")
    assert client.post(f"/v1/team/photos/{photo}/reason", headers=OWNER, data={"reason": "other"}).status_code == 200


# ---------- one photo ----------


def test_the_photo_is_shown_and_never_cached(client, data_dir, photo):
    response = client.get(f"/v1/team/photos/{photo}/image", headers=OWNER)
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    [folder] = (data_dir / "contributions").iterdir()
    assert response.content == (folder / "photo.jpg").read_bytes()


def test_a_reason_is_kept_and_can_be_changed(client, data_dir, photo):
    for reason in ("blurry", "not_in_catalogue"):
        answer = client.post(f"/v1/team/photos/{photo}/reason", headers=OWNER, data={"reason": reason})
        assert answer.json() == {"reason": reason}
    body = client.get("/v1/team/photos", headers=OWNER).json()
    assert (body["to_sort"], body["photos"], body["reasons"]["not_in_catalogue"], body["reasons"]["blurry"]) == (
        0,
        [],
        1,
        0,
    )
    for show, found in (("all", 1), ("not_in_catalogue", 1), ("blurry", 0)):
        assert len(client.get(f"/v1/team/photos?show={show}", headers=OWNER).json()["photos"]) == found
    [folder] = (data_dir / "contributions").iterdir()
    kept = json.loads((folder / "details.json").read_text("utf-8"))
    assert kept == {"received": "2026-12-31", "title": "Sunflowers", "reason": "not_in_catalogue"}
    assert sorted(path.name for path in folder.iterdir()) == ["details.json", "photo.jpg"]


@pytest.mark.parametrize("reason", ["", "a face", "Blurry"])
def test_only_the_known_reasons_are_taken(client, photo, reason):
    assert client.post(f"/v1/team/photos/{photo}/reason", headers=OWNER, data={"reason": reason}).status_code == 422
    assert client.get("/v1/team/photos?show=faces", headers=OWNER).status_code == 422


def test_deleting_removes_the_photo_and_its_note(client, data_dir, photo):
    contributions.save(data_dir, make_image(), "Another")
    assert client.post(f"/v1/team/photos/{photo}/delete", headers=OWNER).json() == {"deleted": True}
    [left] = contributions.listing(data_dir)
    assert left["title"] == "Another"


def test_a_sorted_photo_still_goes_with_its_code_and_after_90_days(data_dir, monkeypatch):
    first, _ = contributions.save(data_dir, make_image(), None)
    contributions.save(data_dir, make_image(), None)
    for item in contributions.listing(data_dir):
        assert contributions.set_reason(data_dir, item["id"], "glare")
    assert contributions.delete(data_dir, first)
    monkeypatch.setattr(contributions, "today", lambda: date(2027, 3, 31))
    assert contributions.delete_expired(data_dir) == 1
    assert contributions.listing(data_dir) == []


def test_the_files_do_not_show_when_in_the_day_it_came(data_dir, photo):
    midnight = datetime(2026, 12, 31, tzinfo=UTC).timestamp()
    [folder] = (data_dir / "contributions").iterdir()
    for _ in range(2):  # after saving, and after sorting
        assert {path.stat().st_mtime for path in (folder, *folder.iterdir())} == {midnight}
        contributions.set_reason(data_dir, photo, "dark")


def test_a_photo_is_not_kept_when_its_code_cannot_be_given(data_dir, monkeypatch):
    monkeypatch.setattr(contributions.os, "utime", lambda *_: (_ for _ in ()).throw(OSError("read-only")))
    with pytest.raises(OSError, match="read-only"):
        contributions.save(data_dir, make_image(), None)
    assert list((data_dir / "contributions").iterdir()) == []


def test_a_photo_that_is_already_gone(client, photo):
    for method, path, form in calls(GONE)[1:]:
        response = client.request(method, path, headers=OWNER, data=form)
        assert (response.status_code, response.json()["detail"]) == (404, main.NO_SUCH_PHOTO)


def test_a_photo_deleted_by_another_worker_meanwhile(data_dir, monkeypatch, tmp_path):
    monkeypatch.setattr(contributions, "_find", lambda *_: tmp_path / "2026-12-31-gone")
    assert contributions.photo_bytes(data_dir, GONE) is None
    assert contributions.set_reason(data_dir, GONE, "dark") is False


@pytest.mark.parametrize("photo_id", ["..", "%2e%2e%2f%2e%2e", "*", "ABC", "0" * 31, "g" * 32])
def test_an_id_can_never_point_elsewhere(client, photo, photo_id):
    for method, path, form in calls(photo_id)[1:]:
        assert client.request(method, path, headers=OWNER, data=form).status_code in (404, 405, 422)
