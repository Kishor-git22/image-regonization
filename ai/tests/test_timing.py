"""Stage timings for a scan (#219): where the time goes, without changing what is found."""

from types import SimpleNamespace

import pytest
from artlens_ai import timing


@pytest.fixture
def clock(monkeypatch):
    """A fake perf_counter: each call returns the next time, in seconds."""

    def use(*seconds: float) -> None:
        ticks = iter(seconds)
        monkeypatch.setattr(timing, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))

    return use


def test_collects_each_stage_and_adds_up_repeats(clock):
    clock(0.000, 0.002, 0.010, 0.011, 0.020, 0.023)  # words 2 ms, verify 1 ms, words 3 ms
    with timing.collect() as stages:
        with timing.stage("words"):
            pass
        with timing.stage("verify"):
            pass
        with timing.stage("words"):
            pass
    assert list(stages) == ["words", "verify"]
    assert stages == pytest.approx({"words": 5.0, "verify": 1.0})


def test_a_stage_inside_another_counts_in_both(clock):
    clock(0.000, 0.001, 0.004, 0.006)  # light starts, words 3 ms, light ends at 6 ms
    with timing.collect() as stages, timing.stage("light"), timing.stage("words"):
        pass
    assert stages == pytest.approx({"light": 6.0, "words": 3.0})


def test_outside_a_collection_nothing_is_measured_or_kept(clock):
    clock()  # any call to the clock would raise StopIteration
    with timing.stage("words"):
        pass
    with timing.collect() as stages:
        pass
    assert stages == {}


def test_a_failing_stage_is_still_timed_and_the_error_kept(clock):
    clock(0.000, 0.004)
    with timing.collect() as stages, pytest.raises(ValueError, match="bad image"), timing.stage("decode"):
        raise ValueError("bad image")
    assert stages == pytest.approx({"decode": 4.0})


def test_collections_do_not_leak_into_each_other(clock):
    clock(0.000, 0.001, 0.002, 0.003)
    with timing.collect() as outer:
        with timing.collect() as inner, timing.stage("words"):
            pass
        with timing.stage("verify"):
            pass
    assert list(inner) == ["words"] and list(outer) == ["verify"]


def test_log_field_is_whole_milliseconds_in_run_order():
    assert timing.as_field({"decode": 12.4, "words": 95.6}) == "decode:12,words:96"
    assert timing.as_field({}) == ""
