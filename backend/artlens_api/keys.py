"""Checking the API key a request sends against the per-install keys in the database.

Known keys are cached for CACHE_SECONDS, so most requests need no database read and a revoked
key stops working within that time. Unknown keys are cached for a shorter MISS_SECONDS (a key
created just after a mistyped attempt works soon), in their own pool, so a flood of random keys
can never push the real installs out. Both pools drop their oldest entry when full.
A lookup only happens on a cache miss, and `before_lookup` (a per-IP limit) runs first. On top,
this process allows at most MAX_LOOKUPS_PER_SECOND lookups, kept in memory: it holds even when
Valkey (the per-IP limit) is down or every caller shares one address behind a proxy.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from artlens_ai.api_keys import hash_key

CACHE_SECONDS = 60
MISS_SECONDS = 10
MAX_CACHED = 10_000
MAX_MISSES = 10_000
# Real keys are 43 characters; anything far longer is refused before it is hashed.
MAX_KEY_LENGTH = 256

MAX_LOOKUPS_PER_SECOND = 50


class TooManyLookups(Exception):
    """This process has done its share of key lookups for this second."""


LOOKUP = "SELECT id FROM api_keys WHERE key_hash = %s AND revoked_at IS NULL"

_known: OrderedDict[str, tuple[int, float]] = OrderedDict()
_unknown: OrderedDict[str, float] = OrderedDict()
_lock = threading.Lock()
_window = [0, 0]  # [the current second, lookups in it]


def _take_lookup(now: float) -> None:
    with _lock:
        second = int(now)
        if _window[0] != second:
            _window[0], _window[1] = second, 0
        if _window[1] >= MAX_LOOKUPS_PER_SECOND:
            raise TooManyLookups
        _window[1] += 1


def _remember(pool: OrderedDict, digest: str, value, limit: int) -> None:
    pool[digest] = value
    pool.move_to_end(digest)
    while len(pool) > limit:
        pool.popitem(last=False)


def key_id(
    key: str,
    find: Callable[[str], int | None],
    before_lookup: Callable[[], None] = lambda: None,
) -> int | None:
    """The id of the active key `key`, or None. `find` looks a hash up in the database;
    `before_lookup` runs before any database lookup and may raise to refuse it."""
    if not key or len(key) > MAX_KEY_LENGTH:
        return None
    digest = hash_key(key)
    now = time.monotonic()
    with _lock:
        known = _known.get(digest)
        if known is not None and known[1] > now:
            _known.move_to_end(digest)
            return known[0]
        missed_until = _unknown.get(digest)
        if missed_until is not None and missed_until > now:
            return None
    before_lookup()
    _take_lookup(now)
    found = find(digest)
    with _lock:
        if found is None:
            _known.pop(digest, None)
            _remember(_unknown, digest, now + MISS_SECONDS, MAX_MISSES)
        else:
            _unknown.pop(digest, None)
            _remember(_known, digest, (found, now + CACHE_SECONDS), MAX_CACHED)
    return found


def clear_cache() -> None:
    with _lock:
        _known.clear()
        _unknown.clear()
        _window[0], _window[1] = 0, 0
