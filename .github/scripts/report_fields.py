"""Does a test error in GlitchTip hold only the fields docs/error-tracking.md allows? (#405)

Used by error_issues.py when "Error issues" is run by hand with a part to check. The event is what GlitchTip's
API returns for .../issues/<number>/events/latest/ (IssueEventDetailSchema in its apps/issue_events/schema.py,
version 7.0.3). An allowlist: anything that is not in FIELDS is a problem.

The run's log is public and anyone can send an event to a public DSN. So a problem is told only in names written
in this file, never in anything taken from the event. An event that is not in the known shape raises Unreadable.
"""

import re
from ipaddress import ip_address

MAX_ITEMS = 200  # stack frames, tags or parts of the reporter; the reporters send at most 30 frames

ID = re.compile(r"[0-9a-f]{32}|\d{1,20}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT[\d:.]{5,18}(?:Z|[+-]\d\d:\d\d)")
WORDS = re.compile(r"[\w .,()+/-]{1,60}", re.A)  # a system, a version
MODEL = re.compile(r"[\w .,()+/'’-]{1,60}")  # a phone's model, in any script
CODE = re.compile(r"[\w$.<>@ ()?/\[\]-]{1,500}", re.A)  # a function, a module, or "function(file)"
SDK = re.compile(r"(?:[a-z]{1,10}:)?[\w@/. -]{1,100}", re.A)  # npm:@sentry/react-native
RELEASE = re.compile(r"[\w.@+-]{1,100}", re.A)
FILE = re.compile(r"/?[\w.-]{1,200}", re.A)  # the phone app sends no folders
PAGE = re.compile(r"(?:/[\w.%-]{0,200}){1,10}", re.A)  # the website's files and pages, without a query string
# Never in an allowed field either: an IPv4 address, an email address, an install ID, a key.
SECRET = re.compile(
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|[^\s@]@[^\s@]+\.[a-z]{2,}|[0-9a-f]{8}-[0-9a-f]{4}-|[0-9a-f]{20,}", re.I
)

# Fields that must not be there. Only these names, and the ones in FIELDS, are ever printed.
NEVER_SENT = """
    abs_path arch boot_time breadcrumbs browser build cloud_resource context context_line cookies csp culture data
    description device_app_hash device_unique_identifier dist email env errors extra family fragment geo gpu headers id
    language locale logger memory_size meta method modules name packages post_context pre_context query query_string
    raw_stacktrace registers replay request response runtime screen_resolution server_name simulator source_link state
    threads timezone trace url user.email user.id user.username userReport username vars
"""
NEVER = frozenset(NEVER_SENT.split())


class Unreadable(Exception):
    """The event is not in the shape this check knows. The message never holds anything from the event."""


def shortened(text) -> bool:
    """An address the way GlitchTip shortens it: the last number (IPv4) or the last half (IPv6) is zero."""
    try:
        address = ip_address(text)
    except ValueError:
        return False
    return isinstance(text, str) and int(address) % (2**8 if address.version == 4 else 2**64) == 0


def fields(text: str, file: re.Pattern, tags: dict, contexts: dict, more: dict) -> dict:
    """What one part's test error may hold: a dict is an object, a list holds items of one form."""
    message = re.compile(re.escape(text))
    title = re.compile(rf"(?:[\w$.<>-]{{1,100}}: )?{message.pattern}", re.A)
    frame = {"filename": file, "absPath": file, "module": CODE, "function": CODE, "platform": WORDS}
    frame |= {"lineNo": int, "colNo": int, "inApp": bool}
    error = {
        "type": CODE,
        "value": message,
        "mechanism": {"type": CODE, "handled": bool},
        "stacktrace": {"frames": [frame]},
    }
    return {
        **dict.fromkeys(("id", "eventID", "projectID", "groupID", "nextEventID", "previousEventID"), ID),
        **dict.fromkeys(("dateCreated", "dateReceived"), TIME),
        "type": WORDS,
        "platform": WORDS,
        "title": title,
        "message": title,
        "culprit": CODE,
        "metadata": {"type": CODE, "value": message, "title": title, "filename": file, "function": CODE},
        "entries": {
            "exception": {"values": [error], "hasSystemFrames": bool},
            "message": {"formatted": message, "message": message},
            **more,
        },
        "tags": {"environment": WORDS, "release": RELEASE, **tags},
        "contexts": contexts,
        "user": {"ip_address": shortened},
        "sdk": {"name": SDK, "version": SDK, "packages": [{"name": SDK, "version": SDK}], "integrations": [SDK]},
    }


# For each part that can be checked: its GlitchTip platform, its test error's text and its allowed fields.
APP_TEXT, WEBSITE_TEXT = "ArtLens app test", "ArtLens website test"
PARTS = {
    "app": (
        "react-native",
        APP_TEXT,
        fields(
            APP_TEXT,
            FILE,
            tags={"os.name": WORDS, "device": MODEL},
            contexts={
                "device": {"type": WORDS, "model": MODEL},
                "os": {"type": WORDS, "name": WORDS, "version": WORDS},
                "app": {"type": WORDS, "app_version": WORDS},
            },
            more={},
        ),
    ),
    "website": (
        "javascript",
        WEBSITE_TEXT,
        fields(WEBSITE_TEXT, PAGE, tags={}, contexts={}, more={"request": {"url": PAGE}}),
    ),
}
# GlitchTip always returns these, empty or not. Without one, a field could be there without being seen.
REQUIRED = ("entries", "tags", "contexts", "context", "user", "sdk", "packages", "userReport", "message", "metadata")


def _named(items, key: str, value: str) -> dict:
    """GlitchTip's list of named things as a dict. A name used twice, or more keys, would hide something."""
    if not isinstance(items, list) or len(items) > MAX_ITEMS or any(set(item) != {key, value} for item in items):
        raise Unreadable
    named = {item[key]: item[value] for item in items}
    if len(named) != len(items) or not all(isinstance(name, str) for name in named):
        raise Unreadable
    return named


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _compare(value, allowed, path: str):
    """The places where `value` holds more than `allowed`. Never goes into anything that is not allowed."""
    if _empty(value):
        return
    if isinstance(allowed, dict) and isinstance(value, dict):
        for key, item in value.items():
            if key in allowed:
                yield from _compare(item, allowed[key], f"{path}.{key}".lstrip("."))
            elif not _empty(item):
                name = key if key in NEVER else "a field this check has no name for"
                yield f"{path}: {name}" if path else name
    elif isinstance(allowed, list) and isinstance(value, list) and len(value) <= MAX_ITEMS:
        for item in value:
            yield from _compare(item, allowed[0], path)
    elif allowed is shortened:
        if not shortened(value):
            yield f"{path}: not a shortened address"
    elif isinstance(allowed, re.Pattern):
        text = str(value) if type(value) is int else value
        good = isinstance(text, str) and allowed.fullmatch(text)
        if not good or (allowed is not ID and SECRET.search(text)):
            yield f"{path}: not in the expected form"
    elif type(value) is not allowed:
        yield f"{path}: not in the expected form"


def problems(event, part: str) -> list[str]:
    """What the test error of `part` holds that it must not; empty when it passes."""
    allowed = PARTS[part][2]
    try:
        if any(key not in event for key in REQUIRED):
            raise Unreadable
        if any(key not in allowed and key not in NEVER and not _empty(item) for key, item in event.items()):
            raise Unreadable
        event = event | {
            "tags": _named(event["tags"], "key", "value"),
            "entries": _named(event["entries"], "type", "data"),
        }
        if not any(error["value"] for error in event["entries"]["exception"]["values"]):
            raise Unreadable
        return sorted(set(_compare(event, allowed, "")))
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        raise Unreadable from None
