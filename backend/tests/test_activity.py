"""The activity log: one line per /v1/ request, naming the phone and what happened."""

import asyncio
import logging
import re
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from artlens_ai import demo, speed
from artlens_ai.search import Result
from artlens_api import activity, live, main, team
from helpers_api import ARTWORK_ROW, TEST_API_KEY, make_image
from starlette.formparsers import MultiPartParser

PHONE = {"X-Install-Id": "3f2a9c1e-1111", "X-Device-Model": "iPhone 13", "X-App-Version": "1.0.0"}


@pytest.fixture(autouse=True)
def fresh_devices():
    activity._seen.clear()
    yield
    activity._seen.clear()


@pytest.fixture
def lines(caplog):
    caplog.set_level(logging.INFO, logger="artlens.activity")
    return lambda: [r.getMessage() for r in caplog.records if r.name == "artlens.activity"]


class _NoConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def scan(client, headers, image=None):
    return client.post("/v1/scan", headers=headers, files={"image": ("p.jpg", image or make_image())})


def test_a_new_phone_is_announced_once_then_each_scan_is_logged(client, auth, lines, no_match):
    scan(client, auth | PHONE)
    scan(client, auth | PHONE)
    logged = lines()
    assert len([line for line in logged if line.startswith("device=new")]) == 1
    assert 'model="iPhone 13"' in logged[0] and "install=3f2a9c1e-1111" in logged[0] and "app=1.0.0" in logged[0]
    scans = [line for line in logged if line.startswith("event=scan")]
    assert len(scans) == 2
    assert "result=no_match artwork=- status=200" in scans[0]


def test_a_match_logs_the_artwork(client, auth, lines, monkeypatch):
    monkeypatch.setattr(main.search, "search", lambda *_: Result(status="match", confidence=0.9, artwork_id="met:1"))
    monkeypatch.setattr(main.catalog, "fetch", lambda connection, ids: {"met:1": ARTWORK_ROW})
    monkeypatch.setattr(main.catalog, "related", lambda connection, row: [])
    monkeypatch.setattr(main, "catalog_connection", lambda settings: _NoConnection())
    scan(client, auth | PHONE)
    assert any("event=scan result=match artwork=met:1 status=200" in line for line in lines())


def test_a_scan_line_carries_the_stage_times(client, auth, lines, monkeypatch):
    def timed_search(*_):
        with main.timing.stage("decode"):
            pass
        with main.timing.stage("words"):
            pass
        return Result(status="no_match", confidence=0.0)

    monkeypatch.setattr(main.search, "search", timed_search)
    scan(client, auth | PHONE)
    line = next(line for line in lines() if line.startswith("event=scan"))
    assert "status=200 ms=" in line
    stages = next(part for part in line.split() if part.startswith("stages="))
    assert [field.split(":")[0] for field in stages.removeprefix("stages=").split(",")] == ["decode", "words"]
    assert all(field.split(":")[1].isdigit() for field in stages.removeprefix("stages=").split(","))


def test_a_scan_line_says_what_the_photo_was_like(client, auth, lines, monkeypatch):
    """#493: numbers only, on a line every reader of the log still understands."""

    def measured_search(*_):
        main.photo.note(w=1024, h=768, kb=143, sharp=212, light=187, points=812, closest=9)
        return Result(status="no_match", confidence=0.0)

    monkeypatch.setattr(main.search, "search", measured_search)
    scan(client, auth | PHONE)
    line = next(line for line in lines() if line.startswith("event=scan"))
    assert " photo=w:1024,h:768,kb:143,sharp:212,light:187,points:812,closest:9 route=" in line
    entry = team.parse(f"2026-12-29 12:00:00 {line}")
    assert (entry["result"], entry["app"], entry["model"]) == ("no_match", "1.0.0", "iPhone 13")
    assert live.SCAN.search(f"2026-12-29 12:00:00 {line}")[1] == "no_match"


def test_a_scan_without_measurements_logs_a_dash(client, auth, lines, no_match):
    scan(client, auth | PHONE)
    assert any(" photo=- " in line for line in lines() if line.startswith("event=scan"))


PARTS = ["body", "unpack", "key", "wait", "read", "match", "catalog", "reply"]


def scan_parts(line):
    field = next(part for part in line.split() if part.startswith("parts="))
    return {name: int(ms) for name, ms in (part.split(":") for part in field.removeprefix("parts=").split(","))}


def test_a_scan_line_says_where_the_whole_request_went(client, auth, lines, no_match):
    """#349: the time outside matching has names too, in the order it was spent."""
    scan(client, auth | PHONE)
    line = next(line for line in lines() if line.startswith("event=scan"))
    parts = scan_parts(line)
    assert list(parts) == PARTS
    total = int(re.search(r" ms=(\d+) ", line)[1])
    assert abs(sum(parts.values()) - total) <= len(PARTS)  # each part is rounded on its own


@pytest.mark.parametrize(
    ("part", "slow"),
    [("key", "find_key"), ("read", "read_image"), ("match", "search"), ("catalog", "build_response")],
)
def test_a_slow_step_shows_in_its_own_part(client, auth, lines, monkeypatch, no_match, part, slow):
    owner = main.search if slow == "search" else main
    real = getattr(owner, slow)

    def slowed(*args, **kwargs):
        time.sleep(0.15)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, slow, slowed)
    scan(client, auth | PHONE)
    parts = scan_parts(next(line for line in lines() if line.startswith("event=scan")))
    assert parts[part] >= 150
    assert max(parts, key=parts.get) == part


def test_a_slow_upload_shows_in_the_body_part(client, auth, lines, no_match):
    """The photo arrives in two pieces, the second one late, as it does through a slow network."""
    sent = client.build_request("POST", "/v1/scan", headers=auth | PHONE, files={"image": ("p.jpg", make_image())})
    content = sent.read()
    half = len(content) // 2
    messages = [
        {"type": "http.request", "body": content[:half], "more_body": True},
        {"type": "http.request", "body": content[half:], "more_body": False},
    ]
    answers = []

    async def receive():
        if not messages:
            await asyncio.sleep(3600)  # still connected, nothing more to send
        if len(messages) == 1:
            await asyncio.sleep(0.15)
        return messages.pop(0)

    async def send(message):
        answers.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/scan",
        "raw_path": b"/v1/scan",
        "query_string": b"",
        "headers": [(name.lower(), value) for name, value in sent.headers.raw],
        "client": ("10.0.0.9", 1234),
        "server": ("testserver", 80),
    }
    asyncio.run(main.app(scope, receive, send))
    assert answers[0]["status"] == 200
    parts = scan_parts(next(line for line in lines() if line.startswith("event=scan")))
    assert parts["body"] >= 150
    assert max(parts, key=parts.get) == "body"


def test_slow_unpacking_is_not_blamed_on_the_key_check(client, auth, lines, monkeypatch, no_match):
    real = MultiPartParser.parse

    async def slowed(self):
        form = await real(self)
        await asyncio.sleep(0.15)
        return form

    monkeypatch.setattr(MultiPartParser, "parse", slowed)
    scan(client, auth | PHONE)
    parts = scan_parts(next(line for line in lines() if line.startswith("event=scan")))
    assert parts["unpack"] >= 150
    assert max(parts, key=parts.get) == "unpack"


def test_a_scan_with_the_parts_still_reads_as_a_scan_everywhere(client, auth, lines, no_match):
    """The speed report, live figures, demo and team page read this line; the new field must break none."""
    scan(client, auth | PHONE)
    line = "2026-12-28 10:00:00 " + next(line for line in lines() if line.startswith("event=scan"))
    assert speed.parse_scan(line)["matched"] is False
    assert live.SCAN.search(line)[1] == "no_match"
    assert demo.SCAN_LINE.search(line)
    entry = team.parse(line)
    assert entry["result"] == "no_match" and entry["model"] == "iPhone 13" and entry["parts"].startswith("body:")


def test_a_mark_without_a_clock_does_nothing():
    request = SimpleNamespace(state=SimpleNamespace())
    activity.mark(request, "body")
    assert vars(request.state) == {}


def test_a_scan_with_no_timed_stage_logs_a_dash(client, auth, lines, no_match):
    scan(client, auth | PHONE)
    assert any(" stages=- " in line for line in lines() if line.startswith("event=scan"))


@pytest.mark.parametrize(
    ("headers", "image", "reason", "status"),
    [
        ({"X-API-Key": "wrong-key"}, None, "wrong API key", 401),
        ({}, None, "wrong API key", 401),
        ({"X-API-Key": TEST_API_KEY}, b"GIF89a not an image", "not a JPEG or PNG", 415),
        ({"X-API-Key": TEST_API_KEY}, b"\xff\xd8\xff truncated", "photo unreadable", 422),
    ],
)
def test_a_failed_scan_is_logged_with_a_plain_reason(client, lines, headers, image, reason, status):
    scan(client, headers | PHONE, image)
    errors = [line for line in lines() if line.startswith("event=error")]
    assert errors == [errors[0]]
    assert f'reason="{reason}"' in errors[0] and f"status={status}" in errors[0] and "path=scan" in errors[0]
    assert f" key={'none' if status == 401 else 'ok'} " in errors[0]


def test_too_many_scans_is_logged(client, auth, lines, no_match, monkeypatch):
    monkeypatch.setattr(main, "allow", lambda *_: False)
    scan(client, auth | PHONE)
    assert any('reason="too many scans" path=scan status=429' in line for line in lines())


def test_a_server_failure_is_logged(client, auth, lines, monkeypatch):
    def boom(*_):
        raise RuntimeError("index offline")

    monkeypatch.setattr(main.search, "search", boom)
    assert scan(client, auth | PHONE).status_code == 500
    assert any('reason="server error"' in line and "status=500" in line for line in lines())


def test_the_key_and_the_photo_never_reach_the_log(client, lines, no_match):
    scan(client, {"X-API-Key": TEST_API_KEY} | PHONE)
    scan(client, {"X-API-Key": "a-wrong-but-secret-looking-key"} | PHONE)
    text = "\n".join(lines())
    assert TEST_API_KEY not in text
    assert "a-wrong-but-secret-looking-key" not in text
    assert "JFIF" not in text


def test_a_hostile_header_cannot_forge_or_split_a_line(client, auth, lines, no_match):
    forged = {"X-Device-Model": "Pixel\tevent=scan result=match", "X-Install-Id": "x" * 500}
    scan(client, auth | forged)
    first = lines()[0]
    assert "\t" not in first and "=match" not in first.split("model=")[1].split(" install")[0]
    assert "install=" + "x" * activity.MAX_VALUE in first and "x" * (activity.MAX_VALUE + 1) not in first


def test_a_phone_without_app_headers_is_still_identified_by_address(client, auth, lines, no_match):
    scan(client, auth)
    assert lines()[0].startswith("device=new install=unknown model=unknown app=unknown ip=")


def test_only_requests_under_v1_are_logged(client, auth, lines, monkeypatch):
    client.get("/openapi.json")
    assert lines() == []

    class Missing(_NoConnection):
        def execute(self, *_):
            return self

        def fetchone(self):
            return None

    monkeypatch.setattr(main, "catalog_connection", lambda settings: Missing())
    client.get("/v1/artworks/met:404/image", headers=auth | PHONE)
    assert any('reason="artwork not found" path=image status=404' in line for line in lines())


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "unknown"),
        ("", "unknown"),
        ("\n\r\t", "unknown"),
        ("iPhone 13 Pro", "iPhone 13 Pro"),
        ('Pixel "8"\nevent=x', "Pixel 8eventx"),
        ("ü" * 10, "unknown"),
    ],
)
def test_clean(value, expected):
    assert activity.clean(value) == expected


def test_memory_for_devices_is_bounded(monkeypatch):
    monkeypatch.setattr(activity, "MAX_DEVICES_REMEMBERED", 2)
    assert activity._first_time({"install": "a", "ip": "1", "model": "m"})
    assert activity._first_time({"install": "b", "ip": "1", "model": "m"})
    assert activity._first_time({"install": "c", "ip": "1", "model": "m"})
    assert len(activity._seen) == 1


def test_the_log_file_is_written_only_where_a_data_folder_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(activity.configure, "done", False, raising=False)
    monkeypatch.setattr(activity.logger, "handlers", [])
    activity.configure(tmp_path / "missing")
    assert [type(h).__name__ for h in activity.logger.handlers] == ["StreamHandler"]
    monkeypatch.setattr(activity.configure, "done", False)
    monkeypatch.setattr(activity.logger, "handlers", [])
    activity.configure(tmp_path)
    activity.logger.info("device=new install=test")
    for handler in activity.logger.handlers:
        handler.flush()
    assert "device=new install=test" in (tmp_path / "logs" / "api.log").read_text()
    activity.configure(tmp_path)  # a second call adds nothing
    assert len(activity.logger.handlers) == 2
    for handler in activity.logger.handlers:
        handler.close()


def _handler(path, max_bytes=0, backups=3):
    handler = activity.SharedLogHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    return handler


def _write(handler, text):
    handler.emit(logging.LogRecord("t", logging.INFO, "", 0, text, None, None))


def test_a_copy_of_the_api_follows_a_log_that_another_copy_rotated(tmp_path):
    path = tmp_path / "api.log"
    first, second = _handler(path), _handler(path)
    _write(first, "one")
    first.doRollover()
    _write(second, "two")
    path.unlink()  # gone altogether: the next line makes it again
    _write(second, "three")
    first.close(), second.close()
    _write(second, "four")  # a closed log opens again, as Python's own does
    second.close()
    assert (tmp_path / "api.log.1").read_text() == "one\n"
    assert path.read_text() == "three\nfour\n"


WRITER = """
import logging, sys
from artlens_api import activity
handler = activity.SharedLogHandler(sys.argv[1], maxBytes=2000, backupCount=500, encoding="utf-8")
handler.setFormatter(logging.Formatter("%(message)s"))
for n in range(400):
    handler.emit(logging.LogRecord("t", logging.INFO, "", 0, f"{sys.argv[2]}-{n:04d} " + "x" * 30, None, None))
"""


def test_no_line_is_lost_when_several_copies_rotate_one_log(tmp_path):
    path = tmp_path / "api.log"
    command = [sys.executable, "-c", WRITER, str(path)]
    copies = [subprocess.Popen([*command, str(n)]) for n in range(4)]  # noqa: S603  # this test's own code
    assert [copy.wait(timeout=60) for copy in copies] == [0, 0, 0, 0]
    files = [file for file in tmp_path.iterdir() if file.suffix != ".lock"]
    found = sorted(line.split()[0] for file in files for line in file.read_text().splitlines())
    assert found == sorted(f"{copy}-{n:04d}" for copy in range(4) for n in range(400))
    assert max(file.stat().st_size for file in files) < 2000


def test_a_log_that_could_not_be_opened_again_recovers(tmp_path, monkeypatch):
    path = tmp_path / "api.log"
    handler, failed, really_open = _handler(path), [], activity.SharedLogHandler._open
    monkeypatch.setattr(handler, "handleError", failed.append)
    _write(handler, "one")
    path.rename(tmp_path / "api.log.1")  # another copy rotated it, and now no more files can be opened
    monkeypatch.setattr(handler, "_open", lambda: (_ for _ in ()).throw(OSError("too many open files")))
    _write(handler, "lost")
    _write(handler, "lost too")
    monkeypatch.setattr(handler, "_open", lambda: really_open(handler))
    _write(handler, "two")
    handler.close()
    assert len(failed) == 2
    assert path.read_text() == "two\n"


def test_a_log_that_cannot_be_written_does_not_stop_a_scan(tmp_path, monkeypatch):
    handler, failed = _handler(tmp_path / "api.log"), []
    monkeypatch.setattr(handler, "handleError", failed.append)
    monkeypatch.setattr(activity.fcntl, "flock", lambda *_: (_ for _ in ()).throw(OSError("no locks here")))
    _write(handler, "one")
    handler.close()
    assert len(failed) == 1


@pytest.mark.parametrize(
    ("route", "logged"),
    [
        ("artlens_fast", " route=artlens_fast "),
        ("vector, nearest from vector+light", ' route="vector, nearest from vector+light" '),
    ],
)
def test_a_scan_line_records_which_path_answered(client, auth, lines, monkeypatch, route, logged):
    monkeypatch.setattr(main.search, "search", lambda *_: Result(status="no_match", confidence=0.0, route=route))
    scan(client, auth | PHONE)
    assert any(logged in line for line in lines() if line.startswith("event=scan"))
