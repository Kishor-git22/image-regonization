"""Error tracking: unhandled API errors go to GlitchTip (Sentry-compatible), with nothing personal (#386).

Off unless GLITCHTIP_DSN is set. Only unhandled exceptions are sent: no tracing, sessions, breadcrumbs,
logged errors or expected 5xx answers. The SDK is told not to collect user details, cookies, query
strings, bodies, source lines or stack-frame variables, and `scrub` then rebuilds every event from an
allowlist and redacts addresses and tokens from error text, so a key, an IP address or a photo never
reaches GlitchTip even if a later SDK version collects more by default.
"""

import argparse
import re
import threading
import time
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.atexit import AtexitIntegration
from sentry_sdk.integrations.dedupe import DedupeIntegration
from sentry_sdk.integrations.excepthook import ExcepthookIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from artlens_api.config import Settings

# Request headers kept on an event: enough to see what kind of call failed, nothing that identifies
# or authenticates anyone. Every other header (X-Api-Key, X-Team-Key, X-Health-Token, Authorization,
# Cookie, X-Forwarded-For, X-Real-IP, install and device ids) is dropped.
KEPT_HEADERS = frozenset({"content-type", "content-length", "accept", "user-agent"})
# The only top-level fields an event keeps; everything else (user, tags, extra, breadcrumbs...) is dropped.
KEPT_FIELDS = ("event_id", "timestamp", "level", "platform", "environment", "release", "sdk", "exception")
KEPT_CONTEXTS = ("runtime", "os")
KEPT_FRAME_FIELDS = ("filename", "abs_path", "module", "function", "lineno", "in_app")
REDACTED = "[redacted]"
# Free text in error messages: credentials in URLs, query strings, long tokens, IPv4 and IPv6 addresses.
SECRET_TEXT = re.compile(
    r"[a-z][a-z0-9+.-]*://[^\s/@]+@"  # scheme://user:pass@
    r"|\?[^\s\"']*"  # ?query=string
    r"|\b[A-Za-z0-9+/_=-]{32,}"  # keys, tokens, hashes
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b"  # IPv4
    r"|(?<![\w:])(?=[0-9a-f:]*[0-9a-f])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])",  # IPv6
    re.IGNORECASE,
)
# The free plan is 1,000 events a month: at most this many leave the host per day (about 900 a month),
# shared equally between the API workers.
DAILY_LIMIT = 30
DAY_SECONDS = 24 * 60 * 60
# The same error (type and the place it was raised) is sent at most once per hour; repeats are counted.
REPEAT_SECONDS = 60 * 60
MAX_TRACKED_ERRORS = 1000


class DailyLimit:
    """Lets at most `limit` events through per day (a fixed window from start); thread-safe.

    Counted in this process: each API worker gets an equal share (see `init_error_tracking`), and a
    restart starts a fresh count.
    """

    def __init__(self, limit: int = DAILY_LIMIT, clock=time.monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self.started = clock()
        self.sent = 0
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            now = self.clock()
            if now - self.started >= DAY_SECONDS:
                self.started, self.sent = now, 0
            if self.sent >= self.limit:
                return False
            self.sent += 1
            return True


class RepeatLimit:
    """Lets each distinct error through once per `window` seconds and counts the repeats it held back.

    Thread-safe; remembers at most `max_tracked` errors (the oldest are forgotten first).
    """

    def __init__(
        self, window: float = REPEAT_SECONDS, clock=time.monotonic, max_tracked: int = MAX_TRACKED_ERRORS
    ) -> None:
        self.window = window
        self.clock = clock
        self.max_tracked = max_tracked
        self.last_sent: dict[tuple, float] = {}
        self.held_back: dict[tuple, int] = {}
        self.lock = threading.Lock()

    def allow(self, key: tuple) -> tuple[bool, int]:
        """(send it?, repeats held back since it was last sent)."""
        with self.lock:
            now = self.clock()
            sent_at = self.last_sent.get(key)
            if sent_at is not None and now - sent_at < self.window:
                self.held_back[key] = self.held_back.get(key, 0) + 1
                return False, 0
            if key not in self.last_sent and len(self.last_sent) >= self.max_tracked:
                oldest = min(self.last_sent, key=self.last_sent.__getitem__)
                self.last_sent.pop(oldest)
                self.held_back.pop(oldest, None)
            self.last_sent[key] = now
            return True, self.held_back.pop(key, 0)


def fingerprint(event: dict[str, Any]) -> tuple:
    """The error's identity: each exception's type and the file and function it was raised in."""
    parts = []
    for value in (event.get("exception") or {}).get("values") or []:
        frames = (value.get("stacktrace") or {}).get("frames") or [{}]
        parts.append((value.get("type"), frames[-1].get("filename"), frames[-1].get("function")))
    return tuple(parts) or (event.get("message") or (event.get("logentry") or {}).get("message"),)


def redact(text: Any) -> Any:
    return SECRET_TEXT.sub(REDACTED, text) if isinstance(text, str) else None


def _exception(value: dict[str, Any]) -> dict[str, Any]:
    kept = {key: value[key] for key in ("type", "module", "mechanism") if key in value}
    kept["value"] = redact(value.get("value"))
    frames = (value.get("stacktrace") or {}).get("frames") or []
    kept["stacktrace"] = {
        "frames": [{key: frame[key] for key in KEPT_FRAME_FIELDS if key in frame} for frame in frames]
    }
    return kept


def _request(request: dict[str, Any]) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    if isinstance(request.get("method"), str):
        kept["method"] = request["method"]
    if isinstance(request.get("url"), str):
        # Path only: no host, no query string; tokens or addresses in the path are redacted.
        path = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]*", "", request["url"].split("?", 1)[0], flags=re.IGNORECASE)
        kept["url"] = redact(path)
    headers = request.get("headers")
    pairs = headers.items() if isinstance(headers, dict) else headers if isinstance(headers, list) else []
    kept["headers"] = {
        pair[0]: pair[1]
        for pair in pairs
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and str(pair[0]).lower() in KEPT_HEADERS
    }
    return kept


def scrub(event: dict[str, Any]) -> dict[str, Any]:
    """A new event holding only allowlisted fields, with addresses and tokens redacted from error text."""
    clean = {key: event[key] for key in KEPT_FIELDS if key in event}
    if "exception" in clean:
        values = (clean["exception"] or {}).get("values") or []
        clean["exception"] = {"values": [_exception(value) for value in values if isinstance(value, dict)]}
    contexts = event.get("contexts")
    if isinstance(contexts, dict):
        clean["contexts"] = {key: contexts[key] for key in KEPT_CONTEXTS if key in contexts}
    if isinstance(event.get("request"), dict):
        clean["request"] = _request(event["request"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        clean["logentry"] = {"message": redact(logentry.get("formatted") or logentry.get("message"))}
    if "message" in event:
        clean["message"] = redact(event["message"])
    return clean


def before_send(limit: DailyLimit, repeats: RepeatLimit | None = None):
    repeats = repeats or RepeatLimit()

    def hook(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any] | None:
        clean = scrub(event)
        send, held_back = repeats.allow(fingerprint(clean))
        # Repeats are dropped before the daily cap, so one noisy bug can't use up the day's events.
        if not send or not limit.allow():
            return None
        if held_back:
            clean["extra"] = {"repeats_dropped": held_back}
        return clean

    return hook


def init_error_tracking(settings: Settings, limit: DailyLimit | None = None) -> bool:
    """Start sending errors to GlitchTip if GLITCHTIP_DSN is set; True if it started. Empty DSN: nothing is sent."""
    if settings.glitchtip_dsn is None:
        return False
    no_5xx: set[int] = set()  # expected 5xx answers (e.g. 503 while Valkey is down) are not crashes
    sentry_sdk.init(
        dsn=settings.glitchtip_dsn.get_secret_value(),
        environment=settings.glitchtip_environment,
        # Only these: no logging, httpx, Redis or other integrations, which add logs or outgoing request data.
        default_integrations=False,
        auto_enabling_integrations=False,
        integrations=[
            ExcepthookIntegration(),
            DedupeIntegration(),
            AtexitIntegration(),
            StarletteIntegration(failed_request_status_codes=no_5xx),
            FastApiIntegration(failed_request_status_codes=no_5xx),
        ],
        before_send=before_send(limit or DailyLimit(max(1, DAILY_LIMIT // settings.api_workers))),
        # Errors only: no performance tracing, sessions, breadcrumbs, client reports or source lines.
        traces_sample_rate=None,
        trace_propagation_targets=[],
        auto_session_tracking=False,
        max_breadcrumbs=0,
        send_client_reports=False,
        max_request_body_size="never",
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": sorted(KEPT_HEADERS)}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
            "frame_context_lines": 0,
        },
    )
    return True


def main() -> None:
    """Send one test error, to check the setup (#386): `python -m artlens_api.errors --test`."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--test", action="store_true", help="send one test error to GlitchTip")
    arguments = parser.parse_args()
    if not arguments.test:
        parser.error("nothing to do; pass --test")
    if not init_error_tracking(Settings()):
        parser.error("GLITCHTIP_DSN is not set, so error tracking is off")
    try:
        raise RuntimeError("ArtLens API test error (#386): error tracking works")
    except RuntimeError as error:
        event_id = sentry_sdk.capture_exception(error)
    sentry_sdk.flush(timeout=10)
    print(f"sent test error {event_id}" if event_id else "the test error was not sent; check GLITCHTIP_DSN")


if __name__ == "__main__":
    main()
