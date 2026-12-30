"""The 50-artwork demo (#29): log parsing, pairing scans with the checklist, and the pass gate."""

import argparse
import os
import random
from datetime import UTC, datetime
from pathlib import Path

import pytest
from artlens_ai import demo
from artlens_ai.demo import Scan, outcome, read_scans, score

LOG = """\
2026-12-03 10:59:59 event=scan result=match artwork=met:1 status=200 ms=500 install=a model="iPhone" app=1.0.0 ip=x
2026-12-03 11:00:00 device=new install=a model="iPhone" app=1.0.0 ip=x
2026-12-03 11:00:01 event=scan result=match artwork=met:1 status=200 ms=800 install=a model="iPhone" app=1.0.0 ip=x
2026-12-03 11:00:05 event=scan result=candidates artwork=- status=200 ms=900 install=b model="iPhone" app=1.0.0 ip=y
2026-12-03 11:00:09 event=error reason="too many scans" status=429 ms=2 install=a model="iPhone" app=1.0.0 ip=x
2026-12-03 11:00:12 event=scan result=no_match artwork=- status=200 ms=700 install=a model="iPhone" app=1.0.0 ip=x
"""


def items(count: int) -> list[dict]:
    return [{"n": str(n), "id": f"met:{n}", "title": f"Work {n}"} for n in range(1, count + 1)]


def match(artwork: str) -> Scan:
    return Scan("2026-12-03 11:00:00", "match", artwork, 200, 900)


def test_reads_only_scans_from_the_start_time_in_order(tmp_path: Path):
    log = tmp_path / "api.log"
    log.write_text(LOG)
    scans = read_scans(log, "2026-12-03 11:00:00", install="a")
    assert [(s.result, s.artwork, s.ms) for s in scans] == [("match", "met:1", 800), ("no_match", None, 700)]


def test_reads_scan_lines_that_carry_stage_times(tmp_path: Path):
    log = tmp_path / "api.log"
    log.write_text(
        "2026-12-03 11:00:01 event=scan result=match artwork=met:1 status=200 ms=800 "
        'stages=decode:9,words:95 install=a model="iPhone" app=1.0.0 ip=x\n'
    )
    assert [(s.result, s.artwork, s.ms) for s in read_scans(log, "2026-12-03 11:00:00", install="a")] == [
        ("match", "met:1", 800)
    ]


def test_keeps_only_the_demo_phone_and_stops_at_until(tmp_path: Path):
    log = tmp_path / "api.log"
    log.write_text(LOG)
    assert [s.result for s in read_scans(log, "2026-12-03 11:00:00", install="b")] == ["candidates"]
    assert read_scans(log, "2026-12-03 11:00:00", install="ab") == []
    assert [s.ms for s in read_scans(log, "2026-12-03 11:00:00", "a", until="2026-12-03 11:00:05")] == [800]


@pytest.mark.parametrize("value", ["03/12/2026 09:00:00", "2026-12-03", "2026-12-03 25:00:00", "now"])
def test_a_time_in_another_format_is_refused(value):
    with pytest.raises(argparse.ArgumentTypeError):
        demo.parse_time(value)


def test_a_time_in_the_log_format_is_kept():
    assert demo.parse_time("2026-12-03 09:00:00") == "2026-12-03 09:00:00"
    assert demo.parse_time("2026-12-03 9:00:00") == "2026-12-03 09:00:00"  # padded, so it compares in order


def test_a_forged_line_inside_another_value_is_not_a_scan(tmp_path: Path):
    log = tmp_path / "api.log"
    forged = 'reason="x event=scan result=match artwork=met:1 status=200 ms=1"'
    log.write_text(f"2026-12-03 11:00:01 event=error {forged} status=422 ms=1\n")
    assert read_scans(log, "2026-12-03 11:00:00", install="a") == []


@pytest.mark.parametrize(
    ("scan", "expected"),
    [
        (match("met:1"), "right"),
        (match("aic:9"), "right"),  # the same artwork held by both museums
        (match("met:2"), "wrong"),
        (Scan("t", "candidates", None, 200, 1), "not_sure"),
        (Scan("t", "no_match", None, 200, 1), "no_match"),
        (Scan("t", "match", "met:1", 500, 1), "error"),
        (None, "missing"),
    ],
)
def test_each_scan_gets_one_outcome(scan, expected):
    assert outcome("met:1", scan, {"met:1": "g", "aic:9": "g"}, {}) == expected


def test_passes_with_45_right_and_no_wrong_match():
    scans = [match(f"met:{n}") for n in range(1, 46)] + [Scan("t", "no_match", None, 200, 900)] * 5
    result = score(items(50), scans, {})
    assert result["counts"]["right"] == 45 and result["passed"]


def test_one_wrong_match_fails_even_with_49_right():
    scans = [match(f"met:{n}") for n in range(1, 50)] + [match("met:999")]
    result = score(items(50), scans, {})
    assert result["counts"] == {"right": 49, "wrong": 1, "not_sure": 0, "no_match": 0, "missing": 0, "error": 0}
    assert not result["passed"]


def test_44_right_fails():
    scans = [match(f"met:{n}") for n in range(1, 45)] + [Scan("t", "candidates", None, 200, 900)] * 6
    assert not score(items(50), scans, {})["passed"]


def test_too_few_scans_fail_and_extra_ones_are_counted_not_scored():
    assert not score(items(50), [match(f"met:{n}") for n in range(1, 49)], {})["passed"]
    result = score(items(50), [match(f"met:{n}") for n in range(1, 51)] + [match("met:50")] * 2, {})
    assert result["passed"] and result["scans"] == 52
    assert [note for _, note in result["notes"]] == ["ignored: #50 scanned again"] * 2


def no_match() -> Scan:
    return Scan("t", "no_match", None, 200, 900)


def test_retries_before_a_match_count_once_and_keep_the_order():
    scans = [match("met:1"), no_match(), no_match(), match("met:2"), match("met:3")]
    rows = score(items(3), scans, {})["rows"]
    assert [(row["outcome"], row["tries"]) for row in rows] == [("right", 1), ("right", 3), ("right", 1)]


def test_scanning_the_work_just_recognised_again_is_ignored():
    result = score(items(3), [match("met:1"), match("met:1"), match("met:2"), match("met:3")], {})
    assert result["counts"]["right"] == 3 and result["counts"]["wrong"] == 0
    assert [note for _, note in result["notes"]] == ["ignored: #1 scanned again"]


def test_a_match_to_an_earlier_work_is_wrong():
    result = score(items(3), [match("met:1"), match("met:2"), match("met:1"), match("met:3")], {})
    assert result["counts"]["wrong"] == 1 and not result["passed"]
    assert ("met:1", "wrong match") in [(scan.artwork, note) for scan, note in result["notes"]]


def notes_of(result: dict) -> list[tuple[str | None, str]]:
    return [(scan.artwork, note) for scan, note in result["notes"]]


def test_a_match_to_a_later_work_with_no_miss_between_is_wrong():
    result = score(items(4), [match("met:1"), match("met:3"), match("met:2"), match("met:3"), match("met:4")], {})
    assert result["counts"]["wrong"] == 1 and result["counts"]["right"] == 4 and not result["passed"]
    assert notes_of(result) == [("met:3", "wrong match")]


def test_a_wrong_later_match_after_a_miss_shows_up_when_the_skipped_works_are_scanned():
    scans = [match("met:1"), no_match(), match("met:3"), match("met:2"), match("met:3"), match("met:4")]
    result = score(items(4), scans, {})
    assert result["counts"]["wrong"] == 1 and result["counts"]["right"] == 4 and not result["passed"]
    assert notes_of(result) == [("met:3", "wrong match")]


def test_a_skip_ahead_is_not_credited_until_the_next_work_confirms_it():
    # #1 is on screen: not sure, then a wrong match to #2; then #2 is shown and matched, then #3.
    scans = [Scan("t", "candidates", None, 200, 1), match("met:2"), match("met:2"), match("met:3")]
    result = score(items(3), scans, {})
    assert [row["outcome"] for row in result["rows"]] == ["wrong", "right", "right"]
    assert result["counts"]["wrong"] == 1
    assert notes_of(result) == [("met:2", "wrong match"), ("met:2", "moved on past 1 work(s) after a miss")]


def test_a_skip_ahead_left_unconfirmed_at_the_end_is_wrong():
    result = score(items(3), [match("met:1"), no_match(), match("met:3")], {})
    assert [row["outcome"] for row in result["rows"]] == ["right", "no_match", "wrong"]
    assert result["counts"]["wrong"] == 1 and result["counts"]["right"] == 1


def test_a_scan_that_failed_on_the_server_is_an_error_not_right():
    result = score(items(1), [Scan("t", "match", "met:1", 500, 1)], {})
    assert result["rows"][0]["outcome"] == "error" and result["counts"]["right"] == 0


def test_times_are_the_median_and_95th_percentile_of_every_scan():
    scans = [Scan("t", "no_match", None, 200, ms) for ms in range(1, 21)]
    assert (score(items(1), scans, {})["p50_ms"], score(items(1), scans, {})["p95_ms"]) == (11, 20)
    assert (score(items(1), [], {})["p50_ms"], score(items(1), [], {})["p95_ms"]) == (None, None)


def test_misses_before_a_later_match_go_to_the_works_skipped():
    candidates = Scan("t", "candidates", None, 200, 1)
    scans = [match("met:1"), no_match(), no_match(), candidates, match("met:4"), match("met:5")]
    result = score(items(5), scans, {})
    assert [row["outcome"] for row in result["rows"]] == ["right", "no_match", "not_sure", "right", "right"]
    assert [note for _, note in result["notes"]] == ["moved on past 2 work(s) after a miss"]
    assert [row["tries"] for row in result["rows"]] == [1, 2, 1, 1, 1]


def test_a_wrong_match_in_the_middle_fails_even_if_a_retry_is_right():
    scans = [match("met:1"), match("met:999"), match("met:2"), match("met:3")]
    result = score(items(3), scans, {})
    assert result["counts"]["right"] == 3 and result["counts"]["wrong"] == 1
    assert not result["passed"]


def test_a_duplicate_of_the_work_counts_as_right_and_moves_on():
    result = score(items(2), [match("aic:9"), match("met:2")], {"met:1": "g", "aic:9": "g"})
    assert result["counts"]["right"] == 2


def test_report_and_kpi_row_state_the_verdict():
    result = score(items(50), [match(f"met:{n}") for n in range(1, 51)], {})
    window = {"since": "2026-12-03 11:00:00", "until": None, "install": "b1913d7a-9b12-4f3b", "seed": 29,
              "indexed": 10092, "excluded": ["2026-12-03 11:30:00"], "reason": "slideshow restarted"}  # fmt: skip
    text = demo.report_markdown(result, window)
    assert text.splitlines()[2].startswith("**PASSED:** 50 of 50 right")
    assert (
        "install b1913d7a…. Seed 29, 10092 works indexed" in text
        and "9b12" not in text
        and "not a test of artworks on a gallery wall" in text
    )
    assert "| 2026-12-03 11:30:00 | - | left out by the operator: slideshow restarted |" in text
    row = demo.kpi_row(result, 10092, datetime(2026, 12, 3, tzinfo=UTC))
    assert set(row) == set(demo.KPI_FIELDS)
    assert row["recall_overall"] == 1.0 and row["false_matches"] == 0 and row["queries"] == 50
    assert "50 scans with retries; best case, not a gallery" in row["what_changed"]


def test_the_mix_adds_up_to_50():
    assert sum(count for _, _, count in demo.MIX) == demo.COUNT == 50


def test_slideshow_escapes_titles_and_links_local_images(tmp_path: Path):
    page = demo.slideshow([{"n": 1, "title": "<b>x</b>", "image_path": "images/met/1.jpg"}], tmp_path)
    assert "&lt;b&gt;x&lt;/b&gt;" in page and "<b>x</b>" not in page
    assert (tmp_path / "images/met/1.jpg").resolve().as_uri() in page


@pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the catalog database")
def test_pick_chooses_50_indexed_works_the_same_way_each_time():
    from artlens_ai.settings import Settings

    settings = Settings()
    if not any((settings.data_dir / "keypoints").glob("*/*.npz")):
        pytest.skip("needs the indexed keypoints, which CI does not have")
    first, second = demo.pick(settings), demo.pick(settings)
    assert len(first) == 50 and len({item["id"] for item in first}) == 50
    assert first == second


def test_two_works_in_one_duplicate_group_can_both_score_right():
    groups = {"met:1": "g", "met:2": "g"}
    result = score(items(3), [match("met:1"), match("met:2"), match("met:3")], groups)
    assert result["counts"]["right"] == 3 and result["notes"] == []


def test_assign_gives_retries_to_the_first_work_and_one_scan_to_each_other():
    scans = [no_match() for _ in range(4)]
    assert [len(part) for part in demo._assign(scans, 2)] == [3, 1]
    assert [len(part) for part in demo._assign(scans, 4)] == [1, 1, 1, 1]
    assert [len(part) for part in demo._assign(scans[:1], 3)] == [1, 0, 0]
    assert demo._assign(scans, 0) == []


def test_distinct_sample_draws_like_sample_and_skips_a_duplicate_of_a_work_taken():
    rows = [(f"met:{n}",) for n in range(1, 11)]
    plain = demo.distinct_sample(random.Random(1), rows, 3, {}, [])
    assert plain == random.Random(1).sample(rows, 3)
    groups = {row[0]: "g" for row in rows[:9]}
    picked = demo.distinct_sample(random.Random(1), rows, 2, groups, [])
    assert len({groups.get(row[0], row[0]) for row in picked}) == 2
    with pytest.raises(SystemExit):
        demo.distinct_sample(random.Random(1), rows, 3, groups, [])


def test_the_checklist_keeps_the_seed(tmp_path: Path):
    path = tmp_path / "checklist.csv"
    demo.write_checklist([{"n": 1, "seed": 7, "id": "met:1", "title": "t", "artist": "", "museum": "m",
                           "classification": "c", "image_path": "p"}], path)  # fmt: skip
    assert demo.read_checklist(path)[0]["seed"] == "7"


def test_leave_out_needs_a_reason_and_exactly_one_scan_at_the_time():
    scans = [
        Scan("2026-12-03 11:00:00", "match", "met:1", 200, 1),
        Scan("2026-12-03 11:00:05", "no_match", None, 200, 1),
    ]
    assert demo.leave_out(scans, ["2026-12-03 11:00:05"], "restarted") == scans[:1]
    with pytest.raises(ValueError, match="needs --reason"):
        demo.leave_out(scans, ["2026-12-03 11:00:05"], " ")
    with pytest.raises(ValueError, match="matches 0 scans"):
        demo.leave_out(scans, ["2026-12-03 12:00:00"], "x")
    with pytest.raises(ValueError, match="matches 2 scans"):
        demo.leave_out([*scans, scans[1]], ["2026-12-03 11:00:05"], "x")


def test_a_scan_of_a_part_credits_its_whole_and_never_the_other_part():
    parts = {"met:2": "met:1", "met:3": "met:1"}
    assert outcome("met:1", match("met:2"), {}, parts) == "right"
    assert outcome("met:2", match("met:3"), {}, parts) == "wrong"
