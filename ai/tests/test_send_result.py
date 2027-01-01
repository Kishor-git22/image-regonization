"""Sending a finished test result to the dashboard (#434): only when asked, and never at the run's cost."""

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from artlens_ai import send_result

KEY = "k" * 43
BODY = {"kind": "test", "scans": 3}


@pytest.fixture
def server(monkeypatch):
    """A stand-in for the API on this machine. `status` and `headers` are what it answers."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            seen.requests.append((self.path, dict(self.headers), json.loads(self.rfile.read(length))))
            self.send_response(seen.status)
            for name, value in seen.headers.items():
                self.send_header(name, value)
            self.end_headers()

        def do_GET(self):
            seen.requests.append((self.path, dict(self.headers), None))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    seen = HTTPServer(("127.0.0.1", 0), Handler)
    seen.requests, seen.status, seen.headers = [], 201, {}
    seen.url = f"http://127.0.0.1:{seen.server_port}"
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    thread = threading.Thread(target=seen.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(send_result.URL, seen.url)
    monkeypatch.setenv(send_result.KEY, KEY)
    yield seen
    seen.shutdown()
    seen.server_close()
    thread.join(5)


def test_sends_the_result_with_the_key_in_its_header_only(server, capsys):
    send_result.send(lambda: BODY)
    [(path, headers, body)] = server.requests
    assert (path, body, headers["X-Results-Key"]) == ("/v1/results", BODY, KEY)
    out = capsys.readouterr()
    assert out.out.strip() == "result sent to the dashboard"
    assert KEY not in out.out + out.err


@pytest.mark.parametrize("missing", [send_result.URL, send_result.KEY])
@pytest.mark.parametrize("value", [None, "", "  "])
def test_without_both_settings_nothing_happens(server, monkeypatch, capsys, missing, value):
    monkeypatch.delenv(missing) if value is None else monkeypatch.setenv(missing, value)
    send_result.send(lambda: pytest.fail("built a result"))
    assert server.requests == []
    assert capsys.readouterr().out == ""


def test_an_older_result_is_said_not_to_be_shown(server, capsys):
    server.status = 409
    send_result.send(lambda: BODY)
    assert capsys.readouterr().out.strip() == "result not shown: the dashboard already has newer results"


def test_a_result_that_must_not_be_shown_is_one_line_with_the_reason(server, capsys):
    def build():
        raise send_result.NotSent("2 of 3 test photos failed with an error")

    send_result.send(build)
    assert server.requests == []
    assert capsys.readouterr().out.strip() == "result not sent: 2 of 3 test photos failed with an error"


def test_a_local_address_is_never_reached_through_a_proxy(server, monkeypatch, capsys):
    """The stand-in is also the proxy, on its other name: a request through it has the full address as path."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, server.url)
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    send_result.send(lambda: BODY)
    assert [path for path, *_ in server.requests] == ["/v1/results"]
    assert capsys.readouterr().out.strip() == "result sent to the dashboard"


def test_only_a_local_address_skips_the_proxy(monkeypatch):
    """A network that needs its proxy to reach the internet still works; https hides the key from it."""
    used = []

    def build_opener(*handlers):
        used.append([handler for handler in handlers if isinstance(handler, urllib.request.ProxyHandler)])
        raise OSError

    monkeypatch.setattr(send_result.urllib.request, "build_opener", build_opener)
    for address in ("https://api.example/v1/results", "http://localhost:8001/v1/results"):
        with pytest.raises(OSError):
            send_result._post(address, KEY, BODY)
    assert [len(handlers) for handlers in used] == [0, 1]


@pytest.fixture(scope="module")
def terminal_that_sends():
    """Both settings exported before the tests start, as in the terminal of a real test run."""
    with pytest.MonkeyPatch.context() as terminal:
        terminal.setenv(send_result.URL, "http://127.0.0.1:1")
        terminal.setenv(send_result.KEY, KEY)
        yield


def test_a_test_never_sends_even_from_a_terminal_that_does(terminal_that_sends):
    """Fails without the fixture in conftest.py."""
    send_result.send(lambda: pytest.fail("a test would have sent its made-up result"))


@pytest.mark.parametrize("status", [401, 422, 429, 500, 503])
def test_a_refusal_is_one_line_without_the_key(server, capsys, status):
    server.status = status
    send_result.send(lambda: BODY)
    assert capsys.readouterr().out.strip() == f"result not sent: the server answered {status}"


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_never_followed(server, capsys, status):
    server.status, server.headers = status, {"Location": f"{server.url}/elsewhere"}
    send_result.send(lambda: BODY)
    assert [path for path, _, _ in server.requests] == ["/v1/results"]
    assert capsys.readouterr().out.strip() == f"result not sent: the server answered {status}"


@pytest.mark.parametrize(
    "address",
    [
        "http://example.org",
        "ftp://example.org",
        "file:///etc/passwd",
        "example.org",
        "https://",
        "https://user:pass@example.org",
        "https://example.org/?key=x",
        "http://127.0.0.1.example.org",
    ],
)
def test_only_https_or_this_machine(monkeypatch, capsys, address):
    monkeypatch.setenv(send_result.URL, address)
    monkeypatch.setenv(send_result.KEY, KEY)
    monkeypatch.setattr(send_result, "_post", lambda *_: pytest.fail("sent"))
    send_result.send(lambda: BODY)
    assert capsys.readouterr().out.strip() == "result not sent: ARTLENS_RESULTS_URL must be an https address"


def test_an_https_address_may_end_with_a_slash():
    assert send_result._address(" https://example.org/ ") == "https://example.org/v1/results"


@pytest.mark.parametrize("key", ["short", "a" * 30 + "\nX-Other: 1", "a" * 30 + "é"])
def test_something_that_is_not_a_key_is_not_sent_or_shown(server, monkeypatch, capsys, key):
    monkeypatch.setenv(send_result.KEY, key)
    send_result.send(lambda: BODY)
    assert server.requests == []
    assert capsys.readouterr().out.strip() == "result not sent: ARTLENS_RESULTS_KEY is not a results key"


def test_no_server_never_fails_the_run(monkeypatch, capsys):
    monkeypatch.setenv(send_result.URL, "http://127.0.0.1:1")
    monkeypatch.setenv(send_result.KEY, KEY)
    send_result.send(lambda: BODY)
    assert capsys.readouterr().out.strip() == "result not sent: URLError"


def test_an_error_that_quotes_the_key_is_not_repeated(monkeypatch, capsys):
    def broken(_address, key, _body):
        raise ValueError(f"bad header {key}")

    monkeypatch.setenv(send_result.URL, "https://example.org")
    monkeypatch.setenv(send_result.KEY, KEY)
    monkeypatch.setattr(send_result, "_post", broken)
    send_result.send(lambda: BODY)
    out = capsys.readouterr()
    assert out.out.strip() == "result not sent: ValueError" and KEY not in out.out + out.err


def test_a_result_that_cannot_be_built_never_fails_the_run(server, capsys):
    send_result.send(lambda: {}["missing"])
    assert server.requests == []
    assert capsys.readouterr().out.strip() == "result not sent: KeyError"
