"""The latest automated checks on main and the latest release, from GitHub's public API (#434).

No token: two small reads at most once every CACHE_SECONDS, whoever asks, and a third while the last run
failed: at most 36 an hour of the 60 GitHub allows. One request refreshes; the others get the last answer
at once. GitHub being slow, down or answering nonsense never breaks anything: the last good answer stays,
or there is none yet.

Only a passed or failed, a version number and two times are ever taken from an answer: never a commit
message, a name, a link or the reason a check failed.
"""

import json
import logging
import math
import re
import threading
import time

import httpx

logger = logging.getLogger(__name__)

REPO = "https://api.github.com/repos/Kishor-git22/image-regonization"
# The newest few finished runs: a cancelled one says nothing, so the one before it counts.
CHECKS_URL = f"{REPO}/actions/workflows/ci.yml/runs?branch=main&event=push&status=completed&per_page=5"
REQUIRED_JOB = "CI status"  # what a merge needs; later jobs, such as SonarCloud, can fail a run without it
RELEASE_URL = f"{REPO}/releases/latest"
CACHE_SECONDS = 300
FIRST_WAIT_SECONDS = 2  # for the callers who arrive while the very first answer is being read
TIMEOUT_SECONDS = 3
MAX_SECONDS = 5  # one whole read, however slowly it trickles in
MAX_BYTES = 512 * 1024  # five runs are about 80 kB

STATES = {"success": "passed", "failure": "failed", "timed_out": "failed", "startup_failure": "failed"}
MOMENT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
VERSION = re.compile(r"v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")

_now = time.monotonic  # its own name, so tests can move this clock without freezing everyone's
_transport: httpx.BaseTransport | None = None  # tests put a stand-in for GitHub here
_lock = threading.Lock()
_last: dict = {"asked_at": -math.inf, "checks": None, "release": None}


def _read(client: httpx.Client, url: str) -> dict:
    ends = _now() + MAX_SECONDS
    body = bytearray()
    with client.stream("GET", url) as response:
        if response.status_code != 200:
            raise ValueError(f"status {response.status_code}")
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES or _now() > ends:
                raise ValueError("too large or too slow")
    return json.loads(body)


def _moment(value: object) -> str:
    if not isinstance(value, str) or not MOMENT.fullmatch(value):
        raise ValueError("not a time")
    return value


def _checks(client: httpx.Client) -> dict:
    runs = _read(client, CHECKS_URL)["workflow_runs"]
    run = next(run for run in runs if run["head_branch"] == "main" and run["conclusion"] in STATES)
    state = STATES[run["conclusion"]]
    if run["conclusion"] == "failure":
        jobs = _read(client, f"{REPO}/actions/runs/{int(run['id'])}/jobs?per_page=100")["jobs"]
        if any(job["name"] == REQUIRED_JOB and job["conclusion"] == "success" for job in jobs):
            state = "passed"
    return {"state": state, "at": _moment(run["updated_at"])}


def _release(client: httpx.Client) -> dict:
    answer = _read(client, RELEASE_URL)
    if not VERSION.fullmatch(answer["tag_name"]):
        raise ValueError("not a version")
    return {"tag": answer["tag_name"], "date": _moment(answer["published_at"])[:10]}


def _refresh() -> None:
    with httpx.Client(
        timeout=TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "artlens-api"},
        transport=_transport,
    ) as client:
        for name, read in (("checks", _checks), ("release", _release)):
            try:
                _last[name] = read(client)
            except Exception as exc:  # noqa: BLE001 - whatever GitHub answers, the last good answer stays
                logger.warning("no new %s from GitHub: %s", name, type(exc).__name__)


def latest(workers: int = 1) -> dict:
    """The last known `checks` and `release`, each None until GitHub gave one. Each of `workers` API
    processes asks for itself, so with more of them each asks less often."""
    if _lock.acquire(timeout=FIRST_WAIT_SECONDS if _last["checks"] is None else 0):
        try:
            now = _now()
            if now - _last["asked_at"] >= CACHE_SECONDS * workers:
                _last["asked_at"] = now  # first, so a failure waits as long as an answer does
                _refresh()
        finally:
            _lock.release()
    return {"checks": _last["checks"], "release": _last["release"]}
