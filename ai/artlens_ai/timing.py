"""Where a scan's time goes: milliseconds per stage, for the API log and the eval (#219).

    with timing.collect() as stages:
        search.search(...)          # inside: `with timing.stage("words"): ...`
    stages  # {"decode": 12, "words": 95, ...}

A stage that runs more than once in a scan (the light retry repeats the first pass) adds up.
A stage inside another is counted in both, so stages need not sum to the total. Outside
`collect()`, `stage()` measures nothing and costs next to nothing.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[dict[str, float] | None] = ContextVar("artlens_stage_timings", default=None)


@contextmanager
def collect() -> Iterator[dict[str, float]]:
    """Collect stage times (ms) into the dict yielded, for everything run inside."""
    stages: dict[str, float] = {}
    token = _current.set(stages)
    try:
        yield stages
    finally:
        _current.reset(token)


@contextmanager
def stage(name: str) -> Iterator[None]:
    """Add the time spent inside to `name` in the current collection, if there is one."""
    stages = _current.get()
    if stages is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        stages[name] = stages.get(name, 0.0) + (time.perf_counter() - started) * 1000


def as_field(stages: dict[str, float]) -> str:
    """`decode:12,words:95` for one log field: whole ms, in the order the stages first ran."""
    return ",".join(f"{name}:{round(ms)}" for name, ms in stages.items())
