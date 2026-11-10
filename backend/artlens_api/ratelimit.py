import hashlib
import logging

import redis

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60
MAX_SCANS_PER_WINDOW = 60


def allow(cache: redis.Redis, api_key: str, limit: int = MAX_SCANS_PER_WINDOW) -> bool:
    """Count one scan against this key's window. False once the limit is reached.

    The key is hashed so the secret itself is never written to the cache.
    Fails open: if the cache is unreachable the scan proceeds, because losing
    the rate limit is less harmful than refusing every scan.
    """
    bucket = f"rate:{hashlib.sha256(api_key.encode()).hexdigest()[:32]}"
    try:
        pipeline = cache.pipeline()
        pipeline.incr(bucket)
        pipeline.expire(bucket, WINDOW_SECONDS, nx=True)
        used, _ = pipeline.execute()
    except redis.RedisError as exc:
        logger.warning("rate limit unavailable: %s", type(exc).__name__)
        return True
    return int(used) <= limit
