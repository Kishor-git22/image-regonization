import hashlib
import logging
import threading
import time
from collections import OrderedDict

import redis

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60
MAX_SCANS_PER_WINDOW = 60
# Buckets the local fallback keeps while Valkey is down. When full, buckets whose window has
# ended are cleared; if it is still full, a new bucket is refused rather than a live one dropped,
# so nobody can reset their own limit by flooding it with new buckets.
MAX_LOCAL_BUCKETS = 10_000


class RateLimitUnavailable(Exception):
    """Valkey can't be reached and the caller asked to fail closed."""


_local: OrderedDict[str, tuple[float, int]] = OrderedDict()  # bucket -> (window end, count)
_local_lock = threading.Lock()


def _allow_locally(bucket: str, limit: int, now: float, window: int = WINDOW_SECONDS) -> bool:
    """Count against this process's own window while Valkey is down."""
    with _local_lock:
        if bucket not in _local and len(_local) >= MAX_LOCAL_BUCKETS:
            for ended in [name for name, (ends, _) in _local.items() if ends <= now]:
                del _local[ended]
            if len(_local) >= MAX_LOCAL_BUCKETS:
                return False  # full of live buckets: fail closed for newcomers
        ends, used = _local.get(bucket, (0.0, 0))
        if ends <= now:
            ends, used = now + window, 0
        used += 1
        _local[bucket] = (ends, used)
    return used <= limit


def clear_local() -> None:
    with _local_lock:
        _local.clear()


def allow(
    cache: redis.Redis,
    api_key: str,
    limit: int = MAX_SCANS_PER_WINDOW,
    fail_closed: bool = False,
    window: int = WINDOW_SECONDS,
) -> bool:
    """Count one request against this key's window (`window` seconds). False once the limit is reached.

    The key is hashed so the secret itself is never written to the cache or kept in memory.
    If Valkey can't be reached, the limit still holds: counted per process in memory, or, with
    `fail_closed`, refused outright by raising RateLimitUnavailable.
    """
    bucket = f"rate:{hashlib.sha256(api_key.encode()).hexdigest()[:32]}"
    try:
        pipeline = cache.pipeline()
        pipeline.incr(bucket)
        pipeline.expire(bucket, window, nx=True)
        used, _ = pipeline.execute()
    except redis.RedisError as exc:
        logger.warning("rate limit store unavailable: %s", type(exc).__name__)
        if fail_closed:
            raise RateLimitUnavailable from exc
        return _allow_locally(bucket, limit, time.monotonic(), window)
    return int(used) <= limit
