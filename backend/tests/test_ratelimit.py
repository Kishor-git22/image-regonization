"""The rate limiter when Valkey can't be reached: a bounded local count, or fail closed."""

import pytest
import redis
from artlens_api import ratelimit
from artlens_api.ratelimit import RateLimitUnavailable, allow


class Down:
    """A Valkey client whose every call fails, as when the server is unreachable."""

    def pipeline(self):
        return self

    def incr(self, _):
        return self

    def expire(self, *_, **__):
        return self

    def execute(self):
        raise redis.ConnectionError("cache down")


@pytest.fixture(autouse=True)
def fresh_local_counts():
    ratelimit.clear_local()
    yield
    ratelimit.clear_local()


def test_with_valkey_down_the_limit_still_holds_in_memory():
    assert [allow(Down(), "key", limit=3) for _ in range(4)] == [True, True, True, False]


def test_with_valkey_down_each_key_is_counted_on_its_own():
    for _ in range(3):
        allow(Down(), "busy-key", limit=3)
    assert allow(Down(), "busy-key", limit=3) is False
    assert allow(Down(), "quiet-key", limit=3) is True


def test_the_local_count_starts_again_after_the_window(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: clock[0])
    for _ in range(3):
        allow(Down(), "key", limit=3)
    assert allow(Down(), "key", limit=3) is False
    clock[0] += ratelimit.WINDOW_SECONDS
    assert allow(Down(), "key", limit=3) is True


def test_the_local_count_keeps_at_most_its_cap_of_buckets_dropping_the_oldest(monkeypatch):
    monkeypatch.setattr(ratelimit, "MAX_LOCAL_BUCKETS", 3)
    for _ in range(2):
        allow(Down(), "first", limit=2)
    assert allow(Down(), "first", limit=2) is False
    for name in ("b", "c", "d"):
        allow(Down(), name, limit=2)
    assert len(ratelimit._local) == 3
    assert allow(Down(), "first", limit=2) is True  # dropped, so counted afresh


def test_the_local_count_never_holds_the_key_itself():
    allow(Down(), "super-secret-key")
    assert all("super-secret-key" not in bucket for bucket in ratelimit._local)


def test_fail_closed_refuses_when_valkey_is_down():
    with pytest.raises(RateLimitUnavailable):
        allow(Down(), "key", fail_closed=True)
    assert not ratelimit._local  # nothing counted locally


def test_with_valkey_up_nothing_is_counted_locally(clients):
    assert allow(clients["valkey"], "key") is True
    assert not ratelimit._local
