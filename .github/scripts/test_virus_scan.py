"""Tests for virus_scan.py (#500). Nothing here contacts VirusTotal."""

import hashlib
import http.client
import io
import json
import subprocess
import urllib.error

import pytest
import virus_scan as vs

KEY = "ab" * 32
APK = b"PK\x03\x04 a fake apk"
SHA = hashlib.sha256(APK).hexdigest()
CLEAN = {"malicious": 0, "suspicious": 0, "undetected": 68, "harmless": 0, "timeout": 1, "type-unsupported": 9}


@pytest.fixture
def files(tmp_path, monkeypatch):
    apk, details = tmp_path / "ArtLens.apk", tmp_path / "android.json"
    apk.write_bytes(APK)
    details.write_text(json.dumps({"version": "1.2.0", "size": len(APK), "sha256": SHA, "date": "2026-12-29"}))
    monkeypatch.setattr(vs, "read_key", lambda: KEY)
    return apk, details


def replies(monkeypatch, *answers):
    """Answer each call in turn; returns the calls that were made."""
    calls, queue = [], list(answers)

    def fake(key, path, body=None, content_type=None):
        calls.append((path, body, content_type))
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(vs, "call", fake)
    return calls


def known(stats):
    return {"attributes": {"last_analysis_stats": stats}}


def run(files):
    return vs.main(*files, sleep=lambda _seconds: None)


def test_a_known_clean_file_is_saved_without_an_upload(files, monkeypatch, capsys):
    calls = replies(monkeypatch, known(CLEAN))
    assert run(files) == 0
    assert [path for path, *_ in calls] == [f"/files/{SHA}"]
    details = json.loads(files[1].read_text())
    assert details["scan"].pop("date")
    assert details == {
        "version": "1.2.0", "size": len(APK), "sha256": SHA, "date": "2026-12-29",
        "scan": {"scanners": 68, "flagged": 0},
    }  # fmt: skip
    assert "68 of 68 scanners found the APK clean" in capsys.readouterr().out


def test_an_unknown_file_is_uploaded_and_waited_for(files, monkeypatch):
    calls = replies(
        monkeypatch,
        None,
        {"id": "abc123=="},
        {"attributes": {"status": "queued", "stats": {}}},
        {"attributes": {"status": "in-progress", "stats": {"undetected": 3}}},
        {"attributes": {"status": "completed", "stats": CLEAN}},
    )
    assert run(files) == 0
    path, body, content_type = calls[1]
    assert path == "/files" and APK in body and b'name="file"; filename="ArtLens.apk"' in body
    assert content_type.split("boundary=")[1].encode() in body
    assert [path for path, *_ in calls[2:]] == ["/analyses/abc123=="] * 3


@pytest.mark.parametrize("kind", ["malicious", "suspicious"])
def test_a_flagged_file_fails_and_saves_nothing(files, monkeypatch, capsys, kind):
    before = files[1].read_text()
    replies(monkeypatch, known(CLEAN | {kind: 1}))
    assert run(files) == 1
    assert files[1].read_text() == before
    assert "1 of 69 scanners flagged the APK" in capsys.readouterr().err


def test_a_flagged_rescan_withdraws_the_earlier_clean_result(files, monkeypatch):
    replies(monkeypatch, known(CLEAN), known(CLEAN | {"malicious": 1}))
    assert run(files) == 0
    assert "scan" in json.loads(files[1].read_text())
    assert run(files) == 1
    details = json.loads(files[1].read_text())
    assert "scan" not in details
    assert details["sha256"] == SHA


def test_a_known_result_with_too_few_scanners_is_scanned_again(files, monkeypatch):
    done = {"attributes": {"status": "completed", "stats": CLEAN}}
    calls = replies(monkeypatch, known({"undetected": vs.MIN_SCANNERS - 1}), {"id": "abc"}, done)
    assert run(files) == 0
    assert len(calls) == 3


@pytest.mark.parametrize(("answered", "code"), [(vs.MIN_SCANNERS - 1, 1), (vs.MIN_SCANNERS, 0)])
def test_too_few_scanners_is_not_a_result(files, monkeypatch, answered, code):
    done = {"attributes": {"status": "completed", "stats": {"undetected": answered}}}
    replies(monkeypatch, None, {"id": "abc"}, done)
    assert run(files) == code
    assert ("scan" in json.loads(files[1].read_text())) is (code == 0)


def test_a_passing_problem_while_waiting_does_not_end_the_scan(files, monkeypatch):
    done = {"attributes": {"status": "completed", "stats": CLEAN}}
    calls = replies(monkeypatch, None, {"id": "abc"}, vs.Busy("limit"), vs.Busy("network"), done)
    assert run(files) == 0
    assert [path for path, *_ in calls].count("/files") == 1


def test_a_refused_key_while_waiting_ends_the_scan(files, monkeypatch):
    replies(monkeypatch, None, {"id": "abc"}, vs.ScanError("refused"))
    assert run(files) == 1


def test_an_apk_rebuilt_during_the_scan_keeps_its_own_details(files, monkeypatch):
    replies(monkeypatch, known(CLEAN))
    rebuilt = json.dumps({"version": "1.3.0", "sha256": "c" * 64})
    monkeypatch.setattr(vs, "read_key", lambda: files[1].write_text(rebuilt) and KEY)
    assert run(files) == 1
    assert files[1].read_text() == rebuilt


def test_details_of_another_file_are_refused_before_any_call(files, monkeypatch):
    calls = replies(monkeypatch)
    files[0].write_bytes(b"another apk")
    assert run(files) == 1
    assert calls == []


def test_a_file_over_the_upload_limit_is_refused(files, monkeypatch):
    calls = replies(monkeypatch)
    monkeypatch.setattr(vs, "MAX_UPLOAD", len(APK) - 1)
    assert run(files) == 1
    assert calls == []


def test_it_stops_waiting_in_the_end(monkeypatch):
    replies(monkeypatch, None, {"id": "abc"}, *[{"attributes": {"status": "queued"}}] * 100)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    with pytest.raises(vs.ScanError, match="still scanning"):
        vs.scan(KEY, APK, SHA, sleep=sleep, clock=lambda: now[0])
    assert now[0] == vs.WAIT_SECONDS


def test_a_file_known_without_a_result_is_uploaded(files, monkeypatch):
    done = {"attributes": {"status": "completed", "stats": CLEAN}}
    calls = replies(monkeypatch, {"attributes": None}, {"id": "abc"}, done)
    assert run(files) == 0
    assert len(calls) == 3


def test_a_finished_scan_with_no_answers_is_an_error(monkeypatch):
    replies(monkeypatch, None, {"id": "abc"}, {"attributes": {"status": "completed", "stats": {}}})
    with pytest.raises(vs.ScanError, match="without a result"):
        vs.scan(KEY, APK, SHA, sleep=lambda _seconds: None)


@pytest.mark.parametrize("answer", [None, {}, {"id": 5}, {"id": "../files"}, {"id": ""}])
def test_a_strange_upload_answer_is_refused(monkeypatch, answer):
    replies(monkeypatch, answer)
    with pytest.raises(vs.ScanError, match="unexpected answer"):
        vs.upload(KEY, APK)


@pytest.mark.parametrize("stats", [{"malicious": "0"}, {"undetected": -1}, {"undetected": True}])
def test_strange_counts_are_refused(stats):
    with pytest.raises(vs.ScanError):
        vs.summary(stats)


class Opener:
    """Stands in for urllib's opener."""

    def __init__(self, reply):
        self.reply, self.request = reply, None

    def open(self, request, timeout):
        self.request = request
        if isinstance(self.reply, Exception):
            raise self.reply
        return io.BytesIO(self.reply)


def use(monkeypatch, reply):
    opener = Opener(reply)
    monkeypatch.setattr(
        vs.urllib.request, "build_opener", lambda *handlers: opener if vs._NoRedirect in handlers else None
    )
    return opener


def http_error(code):
    return urllib.error.HTTPError("https://x.test", code, "no", {}, io.BytesIO(b"{}"))


def test_the_key_goes_in_the_header_and_only_there(monkeypatch):
    opener = use(monkeypatch, b'{"data": {"id": "x"}}')
    assert vs.call(KEY, "/files/abc") == {"id": "x"}
    assert opener.request.full_url == "https://www.virustotal.com/api/v3/files/abc"
    assert opener.request.get_header("X-apikey") == KEY


def test_an_unknown_item_is_none(monkeypatch):
    use(monkeypatch, http_error(404))
    assert vs.call(KEY, "/files/abc") is None


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (http_error(401), "refused the key"),
        (http_error(429), "free limit"),
        (http.client.IncompleteRead(b""), "No usable answer"),
        (b"[]", "unexpected answer"),
        (b"null", "unexpected answer"),
        (http_error(302), "error 302"),
        (http_error(503), "error 503"),
        (TimeoutError(), "No usable answer"),
        (b"not json", "No usable answer"),
        (b'{"data": []}', "unexpected answer"),
    ],
)
def test_failures_are_plain_and_never_show_the_key(monkeypatch, reply, message):
    use(monkeypatch, reply)
    with pytest.raises(vs.ScanError, match=message) as raised:
        vs.call(KEY, "/files/abc")
    assert KEY not in str(raised.value)


def test_redirects_are_not_followed():
    assert vs._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.test") is None


@pytest.mark.parametrize(
    ("code", "output", "message"),
    [
        (44, "", "No VirusTotal key"),
        (0, "\n", "No VirusTotal key"),
        (0, "short", "doesn't look right"),
        (0, KEY + "\n", None),
    ],
)
def test_the_key_comes_from_the_keychain(monkeypatch, code, output, message):
    monkeypatch.setattr(vs.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], code, output, ""))
    if message is None:
        assert vs.read_key() == KEY
        return
    with pytest.raises(vs.ScanError, match=message) as raised:
        vs.read_key()
    assert output.strip() == "" or output.strip() not in str(raised.value)
