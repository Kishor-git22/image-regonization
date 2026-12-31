"""Error tracking to GlitchTip (#386): off without a DSN, nothing personal or secret ever sent, daily cap."""

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
import sentry_sdk
from artlens_api import errors, main
from artlens_api.config import Settings
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sentry_sdk.transport import Transport

DSN = "https://abc123@app.glitchtip.com/42"
SECRET_HEADERS = {
    "X-Api-Key": "key-secret",
    "X-Team-Key": "team-secret",
    "X-Health-Token": "health-secret",
    "Authorization": "Bearer secret",
    "Cookie": "session=secret",
    "X-Forwarded-For": "203.0.113.9",
    "X-Real-IP": "203.0.113.9",
    "X-Install-Id": "device-123",
}
REQUIRED = {"postgres_db": "d", "api_postgres_password": "p", "valkey_password": "v", "valkey_api_password": "w"}
RUNTIME_KEY = "-".join(["runtime", "key", "value"])
RUNTIME_IP = ".".join(["198", "51", "100", "7"])


def full(**values) -> Settings:
    return Settings(_env_file=None, **REQUIRED, **values)


def settings(**values) -> Settings:
    return Settings.model_construct(**{"glitchtip_environment": "test", "api_workers": 1, **values})


def event() -> dict:
    return {
        "event_id": "e1",
        "user": {"ip_address": "203.0.113.9"},
        "breadcrumbs": {"values": [{"message": "x"}]},
        "extra": {"k": "v"},
        "tags": {"t": "secret"},
        "server_name": "box",
        "request": {
            "method": "POST",
            "url": "https://api.example/scan?key=secret",
            "headers": {**SECRET_HEADERS, "Content-Type": "image/jpeg", "User-Agent": "ArtLens/1"},
            "cookies": {"session": "secret"},
            "data": "photo-bytes",
            "query_string": "key=secret",
            "env": {"REMOTE_ADDR": "203.0.113.9"},
        },
        "contexts": {"client": {"ip": "203.0.113.9"}, "trace": {"trace_id": "t"}, "runtime": {"name": "CPython"}},
        "exception": {
            "values": [
                {
                    "type": "E",
                    "value": "boom",
                    "stacktrace": {"frames": [{"function": "f", "vars": {"api_key": "secret"}, "pre_context": ["x"]}]},
                }
            ]
        },
    }


def test_scrub_keeps_only_the_allowlist():
    scrubbed = errors.scrub(event())
    assert "secret" not in repr(scrubbed) and "203.0.113.9" not in repr(scrubbed) and "photo" not in repr(scrubbed)
    assert scrubbed == {
        "event_id": "e1",
        "exception": {"values": [{"type": "E", "value": "boom", "stacktrace": {"frames": [{"function": "f"}]}}]},
        "contexts": {"runtime": {"name": "CPython"}},
        "request": {
            "method": "POST",
            "url": "/scan",
            "headers": {"Content-Type": "image/jpeg", "User-Agent": "ArtLens/1"},
        },
    }


def test_scrub_keeps_headers_given_as_pairs():
    scrubbed = errors.scrub({"request": {"headers": [["X-Api-Key", "s"], ["Accept", "*/*"], ["bad"]]}})
    assert scrubbed["request"]["headers"] == {"Accept": "*/*"}


@pytest.mark.parametrize(
    "text",
    [
        "GET https://user:pa55@db.internal/x failed",
        "GET https://h.io/y?key=SECRETVALUE failed",
        "from 203.0.113.9 refused",
        "from 2001:db8::1 refused",
        "token abcdefABCDEF0123456789abcdefABCDEF01 rejected",
    ],
)
def test_error_text_is_redacted(text):
    scrubbed = errors.scrub(
        {"exception": {"values": [{"type": "E", "value": text}]}, "logentry": {"formatted": text, "params": ["x"]}}
    )
    for secret in ("pa55", "SECRETVALUE", "203.0.113.9", "2001:db8::1", "abcdefABCDEF0123"):
        assert secret not in repr(scrubbed)
    assert scrubbed["logentry"] == {"message": scrubbed["exception"]["values"][0]["value"]}


def test_error_text_without_secrets_is_kept():
    assert errors.redact("division by zero at line 12:30") == "division by zero at line 12:30"


def test_scrub_tolerates_minimal_events():
    assert errors.scrub({"message": "m"}) == {"message": "m"}
    assert errors.scrub({"request": {"headers": None}, "exception": {"values": None}}) == {
        "request": {"headers": {}},
        "exception": {"values": []},
    }


def test_no_dsn_sends_nothing(monkeypatch):
    called = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: called.append(kw))
    assert errors.init_error_tracking(settings(glitchtip_dsn=None)) is False
    assert called == []


def test_daily_limit_resets_after_a_day():
    now = [0.0]
    limit = errors.DailyLimit(limit=2, clock=lambda: now[0])
    assert [limit.allow() for _ in range(3)] == [True, True, False]
    now[0] = errors.DAY_SECONDS
    assert limit.allow() is True


def test_before_send_drops_events_over_the_limit():
    hook = errors.before_send(errors.DailyLimit(limit=1))
    assert hook(crash_event("A"), {}) is not None
    assert hook(crash_event("B"), {}) is None


def test_the_cap_is_shared_between_workers(monkeypatch):
    seen = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: seen.update(kw))
    errors.init_error_tracking(settings(glitchtip_dsn=SecretStr(DSN), api_workers=4))
    hook = seen["before_send"]
    assert sum(hook(crash_event(str(n)), {}) is not None for n in range(20)) == errors.DAILY_LIMIT // 4


def crash_event(kind: str = "E", function: str = "f") -> dict:
    return {
        "exception": {
            "values": [
                {"type": kind, "value": "x", "stacktrace": {"frames": [{"filename": "a.py", "function": function}]}}
            ]
        }
    }


def test_the_same_error_is_sent_once_an_hour_and_counts_repeats():
    now = [0.0]
    hook = errors.before_send(errors.DailyLimit(limit=100), errors.RepeatLimit(clock=lambda: now[0]))
    assert hook(crash_event(), {}) is not None
    assert [hook(crash_event(), {}) for _ in range(5)] == [None] * 5
    now[0] = errors.REPEAT_SECONDS
    again = hook(crash_event(), {})
    assert again["extra"] == {"repeats_dropped": 5}
    assert "extra" not in hook(crash_event("Other"), {})


def test_a_different_error_gets_through_while_one_repeats():
    hook = errors.before_send(errors.DailyLimit(limit=100))
    assert hook(crash_event(), {}) is not None
    assert hook(crash_event(), {}) is None
    assert hook(crash_event(function="g"), {}) is not None
    assert hook(crash_event("KeyError"), {}) is not None


def test_repeats_do_not_use_up_the_daily_cap():
    hook = errors.before_send(errors.DailyLimit(limit=2))
    for _ in range(50):
        hook(crash_event(), {})
    assert hook(crash_event("Second"), {}) is not None
    assert hook(crash_event("Third"), {}) is None


def test_repeat_memory_is_bounded():
    limit = errors.RepeatLimit(max_tracked=2)
    for key in ("a", "b", "c"):
        assert limit.allow((key,)) == (True, 0)
    assert len(limit.last_sent) == 2 and ("a",) not in limit.last_sent


@pytest.mark.parametrize(
    "bad",
    [
        "http://abc@app.glitchtip.com/1",
        "https://app.glitchtip.com/1",
        "not a dsn",
        "https://a@h/x",
        "https://a@./1",
        "https://a@a..b.com/1",
        "https://a@-x.com/1",
    ],
)
def test_dsn_must_be_https_and_is_never_echoed(bad):
    with pytest.raises(ValidationError) as caught:
        full(glitchtip_dsn=bad)
    assert bad not in str(caught.value)


@pytest.mark.parametrize("bad", ["Prod", "a b", "", "x" * 33])
def test_environment_must_be_plain(bad):
    with pytest.raises(ValidationError):
        full(glitchtip_environment=bad)


def test_dsn_accepted_and_hidden():
    value = full(glitchtip_dsn=DSN).glitchtip_dsn
    assert value.get_secret_value() == DSN and "abc123" not in repr(value)
    assert full(glitchtip_dsn="").glitchtip_dsn is None


class Capture(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)

    def items(self):
        return [item for envelope in self.envelopes for item in envelope.items]

    def sent(self) -> bytes:
        return b"".join(item.get_bytes() for item in self.items())


@pytest.fixture
def transport(monkeypatch):
    capture = Capture()
    real_init = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: real_init(transport=capture, **kw))
    assert errors.init_error_tracking(settings(glitchtip_dsn=SecretStr(DSN))) is True
    yield capture
    real_init(dsn=None)


def fail_with_secret_local() -> None:
    api_key = RUNTIME_KEY  # noqa: F841 — a local that must not be sent
    raise RuntimeError("boom")


def test_a_real_error_reaches_the_transport_with_nothing_secret(transport):
    sentry_sdk.set_user({"ip_address": RUNTIME_IP})
    try:
        fail_with_secret_local()
    except RuntimeError as error:
        sentry_sdk.capture_exception(error)
    sentry_sdk.flush()
    sent = transport.sent()
    assert b"boom" in sent
    assert RUNTIME_KEY.encode() not in sent and RUNTIME_IP.encode() not in sent
    assert b'"vars"' not in sent and b"pre_context" not in sent
    assert {item.headers["type"] for item in transport.items()} == {"event"}


def build_app() -> FastAPI:
    app = FastAPI()

    @app.post("/crash")
    async def crash():
        raise RuntimeError("crashed")

    @app.get("/busy")
    async def busy():
        raise HTTPException(503, "busy")

    return app


def test_an_unhandled_error_through_fastapi_sends_nothing_secret(transport):
    client = TestClient(build_app(), raise_server_exceptions=False, client=(RUNTIME_IP, 5000))
    headers = {**SECRET_HEADERS, "X-Api-Key": RUNTIME_KEY, "Cookie": "session=" + RUNTIME_KEY}
    photo = {"image": ("p.jpg", b"PHOTO-" + RUNTIME_KEY.encode(), "image/jpeg")}
    assert client.post("/crash?key=" + RUNTIME_KEY, headers=headers, files=photo).status_code == 500
    sentry_sdk.flush()
    sent = transport.sent()
    assert b"crashed" in sent
    for secret in (RUNTIME_KEY, RUNTIME_IP, "PHOTO", "REMOTE_ADDR", *SECRET_HEADERS.values()):
        assert secret.encode() not in sent
    request = json.loads(transport.items()[0].get_bytes())["request"]
    assert request["url"] == "/crash" and request["method"] == "POST"
    assert {name.lower() for name in request["headers"]} <= errors.KEPT_HEADERS


def test_expected_5xx_and_logged_errors_are_not_sent(transport):
    client = TestClient(build_app(), raise_server_exceptions=False)
    assert client.get("/busy").status_code == 503
    logging.getLogger("artlens").error("Valkey at %s refused", RUNTIME_IP)
    sentry_sdk.flush()
    assert transport.items() == []


def test_lifespan_starts_error_tracking(monkeypatch):
    started = []
    monkeypatch.setattr(main.errors, "init_error_tracking", started.append)
    monkeypatch.setattr(main, "get_settings", lambda: "settings")
    monkeypatch.setattr(main, "get_clients", lambda: {"ai": SimpleNamespace(data_dir="d")})
    monkeypatch.setattr(main.activity, "configure", lambda _: None)
    steps = []

    def serve(settings):
        steps.append(f"metrics on with {settings}")
        return lambda: steps.append("metrics off")

    monkeypatch.setattr(main.metrics, "serve", serve)

    async def run():
        async with main.lifespan(main.app):
            steps.append("running")

    asyncio.run(run())
    assert started == ["settings"]
    assert steps == ["metrics on with settings", "running", "metrics off"]


def test_test_command_needs_a_dsn(monkeypatch):
    monkeypatch.setattr("sys.argv", ["errors", "--test"])
    monkeypatch.setattr(errors, "Settings", lambda: settings(glitchtip_dsn=None))
    with pytest.raises(SystemExit):
        errors.main()
