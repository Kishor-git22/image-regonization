"""Checking the API key a request sends against the per-install keys in the database.

Known keys are cached for CACHE_SECONDS, so most requests need no database read and a revoked
key stops working within that time. Unknown keys are cached for a shorter MISS_SECONDS (a key
created just after a mistyped attempt works soon), in their own pool, so a flood of random keys
can never push the real installs out. Both pools drop their oldest entry when full.
A lookup only happens on a cache miss, and `before_lookup` (a per-IP limit) runs first. On top,
this process allows at most MAX_LOOKUPS_PER_SECOND lookups, kept in memory: it holds even when
Valkey (the per-IP limit) is down or every caller shares one address behind a proxy.
"""

import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

import psycopg
from artlens_ai.api_keys import KEY_BYTES, hash_key

CACHE_SECONDS = 60
# Team keys open the logs, so a revoked one stops working sooner.
TEAM_CACHE_SECONDS = 10
MISS_SECONDS = 10
MAX_CACHED = 10_000
MAX_MISSES = 10_000
# Real keys are 43 characters; anything far longer is refused before it is hashed.
MAX_KEY_LENGTH = 256

MAX_LOOKUPS_PER_SECOND = 50


class TooManyLookups(Exception):
    """This process has done its share of key lookups for this second."""


LOOKUP = "SELECT id FROM api_keys WHERE key_hash = %s AND revoked_at IS NULL"

# A self-registered install's key: scan-only, because gallery_id is never written (the API role
# may only insert label and key_hash, see setup_api_user).
REGISTER = "INSERT INTO api_keys (label, key_hash) VALUES (%s, %s) RETURNING id"
# The app's install id: a random UUID made once per install (mobile/src/device.ts).
INSTALL_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


# An install whose own key was revoked: it doesn't get a new one by signing up again.
REVOKED_INSTALL = "SELECT 1 FROM api_keys WHERE label = %s AND revoked_at IS NOT NULL LIMIT 1"


def install_label(install_id: str) -> str:
    return f"auto: {install_id}"


def install_was_revoked(connection: psycopg.Connection, install_id: str) -> bool:
    return connection.execute(REVOKED_INSTALL, (install_label(install_id),)).fetchone() is not None


def new_install_key(connection: psycopg.Connection, install_id: str) -> tuple[int, str]:
    """Store a new scan key for this install; return its id and the key, which is shown only now."""
    if not INSTALL_ID.fullmatch(install_id):
        raise ValueError("the install id must be a lowercase UUID")
    key = secrets.token_urlsafe(KEY_BYTES)
    row = connection.execute(REGISTER, (install_label(install_id), hash_key(key))).fetchone()
    connection.commit()
    return row[0], key


_known: OrderedDict[str, tuple[int, float]] = OrderedDict()
_unknown: OrderedDict[str, float] = OrderedDict()
# Team keys (#304) have pools of their own, so a cached install key is never a team key.
_team_known: OrderedDict[str, tuple[int, float]] = OrderedDict()
_team_unknown: OrderedDict[str, float] = OrderedDict()
_lock = threading.Lock()
_window = [0, 0]  # [the current second, lookups in it]
# Team lookups count against a budget of their own, so a flood of bad team keys can never use up
# the lookups the app's install keys need (and the reverse).
_team_window = [0, 0]


def _take_lookup(now: float, window: list[int] = _window) -> None:
    with _lock:
        second = int(now)
        if window[0] != second:
            window[0], window[1] = second, 0
        if window[1] >= MAX_LOOKUPS_PER_SECOND:
            raise TooManyLookups
        window[1] += 1


def _remember(pool: OrderedDict, digest: str, value, limit: int) -> None:
    pool[digest] = value
    pool.move_to_end(digest)
    while len(pool) > limit:
        pool.popitem(last=False)


def key_id(
    key: str,
    find: Callable[[str], int | None],
    before_lookup: Callable[[], None] = lambda: None,
    *,
    team: bool = False,
) -> int | None:
    """The id of the active key `key`, or None. `find` looks a hash up in the database;
    `before_lookup` runs before any database lookup and may raise to refuse it. `team` uses the
    team keys' own cache."""
    known_pool, unknown_pool = (_team_known, _team_unknown) if team else (_known, _unknown)
    if not key or len(key) > MAX_KEY_LENGTH:
        return None
    digest = hash_key(key)
    now = time.monotonic()
    with _lock:
        known = known_pool.get(digest)
        if known is not None and known[1] > now:
            known_pool.move_to_end(digest)
            return known[0]
        missed_until = unknown_pool.get(digest)
        if missed_until is not None and missed_until > now:
            return None
    before_lookup()
    _take_lookup(now, _team_window if team else _window)
    found = find(digest)
    with _lock:
        if found is None:
            known_pool.pop(digest, None)
            _remember(unknown_pool, digest, now + MISS_SECONDS, MAX_MISSES)
        else:
            unknown_pool.pop(digest, None)
            ttl = TEAM_CACHE_SECONDS if team else CACHE_SECONDS
            _remember(known_pool, digest, (found, now + ttl), MAX_CACHED)
    return found


def clear_cache() -> None:
    with _lock:
        for pool in (_known, _unknown, _team_known, _team_unknown):
            pool.clear()
        for window in (_window, _team_window):
            window[0], window[1] = 0, 0
        _window[0], _window[1] = 0, 0
