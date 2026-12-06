"""Stage timings for a scan (#219): where the time goes, without changing what is found."""

import time

from artlens_ai import timing


def test_collects_each_stage_and_adds_up_repeats():
    with timing.collect() as stages:
        with timing.stage("words"):
            time.sleep(0.002)
        with timing.stage("verify"):
            pass
        with timing.stage("words"):
            time.sleep(0.002)
    assert list(stages) == ["words", "verify"]
    assert stages["words"] >= 4
    assert stages["verify"] >= 0


def test_a_stage_inside_another_counts_in_both():
    with timing.collect() as stages, timing.stage("light"), timing.stage("words"):
        time.sleep(0.002)
    assert stages["light"] >= stages["words"] >= 2


def test_outside_a_collection_nothing_is_measured_or_kept():
    with timing.stage("words"):
        pass
    with timing.collect() as stages:
        pass
    assert stages == {}


def test_a_failing_stage_is_still_timed_and_the_error_kept():
    with timing.collect() as stages:
        try:
            with timing.stage("decode"):
                raise ValueError("bad image")
        except ValueError:
            pass
    assert "decode" in stages


def test_collections_do_not_leak_into_each_other():
    with timing.collect() as outer:
        with timing.collect() as inner, timing.stage("words"):
            pass
        with timing.stage("verify"):
            pass
    assert list(inner) == ["words"] and list(outer) == ["verify"]


def test_log_field_is_whole_milliseconds_in_run_order():
    assert timing.as_field({"decode": 12.4, "words": 95.6}) == "decode:12,words:96"
    assert timing.as_field({}) == ""
