"""Send one finished test result to the website's dashboard, before it is merged (#434).

Only when both are set in the terminal's environment (they are never read from .env):

    ARTLENS_RESULTS_URL   the API's address, https only (http only for this machine)
    ARTLENS_RESULTS_KEY   a key made with `artlens_ai.api_keys results create`

Sending can never fail a test run: whatever goes wrong is one printed line. The key is never printed,
saved or passed on: a redirect is refused, and an error is named only by its kind, because its text
could quote the key. Standard library only, so .github/scripts/model_kpi.py can use it too.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

URL = "ARTLENS_RESULTS_URL"
KEY = "ARTLENS_RESULTS_KEY"
PATH = "/v1/results"
TIMEOUT_SECONDS = 10
NEWER_STORED = 409  # the API's answer to a result older than the ones it keeps
LOCAL = ("127.0.0.1", "localhost", "::1")
KEY_SHAPE = re.compile(r"[A-Za-z0-9_-]{20,256}")


class NotSent(Exception):
    """A result that must not be shown, with the reason as its text. That text is printed: never the key."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following one would send the key to another address."""

    def redirect_request(self, *_args, **_kwargs):
        return None


def _address(base: str) -> str:
    parts = urllib.parse.urlsplit(base.strip())
    safe = parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL)
    if not safe or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + PATH, "", ""))


def _post(address: str, key: str, body: dict) -> str:
    request = urllib.request.Request(  # noqa: S310 - only https or this machine, see _address
        address,
        json.dumps(body, allow_nan=False).encode(),
        {"Content-Type": "application/json", "X-Results-Key": key, "User-Agent": "artlens-results"},
    )
    handlers = [_NoRedirect]
    if urllib.parse.urlsplit(address).hostname in LOCAL:
        handlers.append(urllib.request.ProxyHandler({}))  # plain http, so a proxy would see the key
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=TIMEOUT_SECONDS):
            return "result sent to the dashboard"
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == NEWER_STORED:
            return "result not shown: the dashboard already has newer results"
        return f"result not sent: the server answered {error.code}"


def send(build: Callable[[], dict]) -> None:
    """Send what `build` returns. Does nothing, and never calls it, unless the address and the key are set."""
    base, key = os.environ.get(URL, "").strip(), os.environ.get(KEY, "").strip()
    if not base or not key:
        return
    try:
        address = _address(base)
    except ValueError:
        print(f"result not sent: {URL} must be an https address")
        return
    if not KEY_SHAPE.fullmatch(key):
        print(f"result not sent: {KEY} is not a results key")
        return
    try:
        print(_post(address, key, build()))
    except NotSent as reason:
        print(f"result not sent: {reason}")
    except Exception as error:  # noqa: BLE001 - the test run is done and saved: sending must not fail it
        print(f"result not sent: {type(error).__name__}")
