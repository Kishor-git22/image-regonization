"""The evaluation harness, plus a floor that fails the build if the matcher regresses."""

import contextlib
import os
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from artlens_ai import eval as evaluation
from artlens_ai import views
from artlens_ai.eval import _percentile, report
from artlens_ai.search import Candidate, Result
from artlens_ai.settings import Settings
from helpers_ai import artwork

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the services and an index")

# Measured with visual words on 10 088 artworks, using this gate's own sample (100 queries,
# seed 4242): full 100%, angled 85%, screen 95%, partial 65%, zoomed 10%. Each floor sits a
# step or two below, so ordinary change passes and a real regression fails the build.
FLOORS = {"full": 0.9, "angled": 0.75, "screen": 0.8, "partial": 0.5, "zoomed": 0.05}
# The product target is at most 1% false matches. A 100-query sample cannot tell 1% from 2%,
# so the gate allows 2%; the full 400-query evaluation checks the real target.
MAX_FALSE_MATCH_RATE = 0.02
MAX_P95_MS = 1500


def test_percentiles():
    assert _percentile([], 0.5) == 0.0
    assert _percentile([5.0], 0.95) == 5.0
    # Nearest rank: the median of 1..9 is its 5th value, and p95 of 1..20 its 19th.
    assert _percentile([float(n) for n in range(1, 10)], 0.5) == 5.0
    assert _percentile([float(n) for n in range(1, 21)], 0.95) == 19.0
    assert _percentile([float(n) for n in range(1, 21)], 0.0) == 1.0


def test_a_correct_match_counts_as_a_hit(monkeypatch, tmp_path):
    monkeypatch.setattr(
        evaluation.search, "search", lambda *_: Result(status="match", confidence=1.0, artwork_id="met:1")
    )
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    outcome = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert outcome["by_view"]["full"]["recall_1"] == 1.0
    assert outcome["totals"]["false_matches"] == 0


def test_a_wrong_match_is_counted_and_listed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        evaluation.search, "search", lambda *_: Result(status="match", confidence=1.0, artwork_id="met:999")
    )
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    outcome = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert outcome["totals"]["false_matches"] == 1
    assert outcome["by_view"]["full"]["recall_1"] == 0.0
    assert outcome["wrong_matches"] == [{"expected": "met:1", "got": "met:999", "view": "full"}]


def test_the_right_artwork_offered_as_a_candidate_counts_for_recall_5(monkeypatch, tmp_path):
    result = Result(
        status="candidates",
        confidence=0.4,
        candidates=[
            Candidate(artwork_id="met:2", inliers=20, score=0.9),
            Candidate(artwork_id="met:1", inliers=15, score=0.8),
        ],
    )
    monkeypatch.setattr(evaluation.search, "search", lambda *_: result)
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    outcome = evaluation.evaluate([("met:1", "partial", b"x")], _settings(tmp_path), groups={})
    assert outcome["by_view"]["partial"]["recall_1"] == 0.0
    assert outcome["by_view"]["partial"]["recall_5"] == 1.0


def test_refusing_an_artwork_that_is_not_indexed_is_correct(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluation.search, "search", lambda *_: Result(status="no_match", confidence=0.0))
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    outcome = evaluation.evaluate([("none", "unknown", b"x")], _settings(tmp_path), groups={})
    row = outcome["by_view"]["unknown"]
    assert row["correct_refusals"] == 1
    assert row["false_matches"] == 0
    assert "recall_1" not in row  # nothing to recall for an artwork we do not hold


def test_matching_an_artwork_that_is_not_indexed_is_a_false_match(monkeypatch, tmp_path):
    monkeypatch.setattr(
        evaluation.search, "search", lambda *_: Result(status="match", confidence=1.0, artwork_id="met:7")
    )
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    outcome = evaluation.evaluate([("none", "unknown", b"x")], _settings(tmp_path), groups={})
    assert outcome["by_view"]["unknown"]["false_matches"] == 1


def _match(monkeypatch, artwork_id):
    monkeypatch.setattr(
        evaluation.search, "search", lambda *_: Result(status="match", confidence=1.0, artwork_id=artwork_id)
    )
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)


def test_matching_another_record_of_the_same_artwork_counts_as_correct(monkeypatch, tmp_path):
    _match(monkeypatch, "aic:131611")
    groups = {"aic:131611": "aic:131611", "aic:131612": "aic:131611"}
    outcome = evaluation.evaluate([("aic:131612", "partial", b"x")], _settings(tmp_path), groups=groups)
    assert outcome["by_view"]["partial"]["recall_1"] == 1.0
    assert outcome["by_view"]["partial"]["duplicate_records"] == 1
    assert outcome["totals"]["false_matches"] == 0
    assert outcome["totals"]["duplicate_records"] == 1


def test_a_part_and_its_whole_are_right_for_each_other_but_the_other_part_is_wrong(monkeypatch, tmp_path):
    parts = {"aic:29757": "aic:198906", "aic:29759": "aic:198906"}
    _match(monkeypatch, "aic:29757")
    queries = [("aic:198906", "zoomed", b"x")]
    assert evaluation.evaluate(queries, _settings(tmp_path), {}, parts)["totals"]["false_matches"] == 0
    queries = [("aic:29759", "zoomed", b"x")]
    assert evaluation.evaluate(queries, _settings(tmp_path), {}, parts)["totals"]["false_matches"] == 1


def test_the_stored_links_are_used_when_none_are_given(monkeypatch, tmp_path):
    _match(monkeypatch, "aic:1")
    monkeypatch.setattr(evaluation.duplicates, "load_links", lambda settings: ({}, {"aic:1": "aic:2"}))
    totals = evaluation.evaluate([("aic:2", "full", b"x")], _settings(tmp_path))["totals"]
    assert totals["false_matches"] == 0 and totals["duplicate_records"] == 1


def test_a_different_group_is_still_a_false_match(monkeypatch, tmp_path):
    _match(monkeypatch, "met:2")
    groups = {"met:1": "met:1", "met:9": "met:1", "met:2": "met:2", "met:3": "met:2"}
    outcome = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups=groups)
    assert outcome["totals"]["false_matches"] == 1


def test_two_ungrouped_artworks_are_never_the_same(monkeypatch, tmp_path):
    _match(monkeypatch, "met:2")
    outcome = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert outcome["totals"]["false_matches"] == 1


def test_report_is_printable():
    text = report(
        {
            "totals": {"queries": 1, "recall_1": 1.0, "false_matches": 0, "p50_ms": 10.0, "p95_ms": 20.0},
            "by_view": {
                "full": {
                    "queries": 1,
                    "recall_1": 1.0,
                    "recall_5": 1.0,
                    "false_matches": 0,
                    "p50_ms": 10.0,
                    "p95_ms": 20.0,
                }
            },
        }
    )
    assert "recall@1" in text
    assert "full" in text


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        api_postgres_password="a",
        valkey_password="v",
        qdrant_api_key="q",
        data_dir=tmp_path,
    )


@integration
def test_the_matcher_still_meets_its_floor():
    """Fails the build if a change makes the matcher worse than it was measured to be.

    Skips where there is no index to measure, such as a fresh CI run with no ingested
    artworks. It only guards against regression where there is something to regress.
    """
    from artlens_ai import index

    settings = Settings()
    client = index.qdrant(settings)
    if not client.collection_exists(index.COLLECTION):
        pytest.skip("no index: run ingest and build_index first")
    queries = evaluation.synthetic_queries(settings, 100, seed=4242)
    if len(queries) < 30:
        pytest.skip("index too small to measure")
    outcome = evaluation.evaluate(queries, settings)

    false_rate = outcome["totals"]["false_matches"] / outcome["totals"]["queries"]
    assert false_rate <= MAX_FALSE_MATCH_RATE, outcome["wrong_matches"]
    assert outcome["totals"]["p95_ms"] <= MAX_P95_MS

    for view_type, floor in FLOORS.items():
        row = outcome["by_view"].get(view_type)
        if row and row["queries"] >= 5:
            assert row["recall_1"] >= floor, f"{view_type} fell to {row['recall_1']}, floor is {floor}"


def _timing() -> dict:
    return {"false_matches": 0, "p50_ms": 30.0, "p95_ms": 78.2}


def _result() -> dict:
    return {
        "generated_at": "2026-11-12T09:19:16+00:00",
        "source": "synthetic-400",
        "thresholds": {"match_inliers": 40, "candidate_inliers": 12},
        "totals": {"queries": 10, "recall_1": 0.7, "false_matches": 0, "p50_ms": 30.0, "p95_ms": 78.2},
        "by_view": {
            "full": {"queries": 4, "recall_1": 1.0, "shown_as_candidate": 0, **_timing()},
            "zoomed": {"queries": 4, "recall_1": 0.25, "shown_as_candidate": 1, **_timing()},
            "oldcam": {"queries": 4, "recall_1": 0.5, "shown_as_candidate": 0, **_timing()},
            "unknown": {"queries": 2, "unknown_queries": 2, **_timing()},
        },
        "queries": [
            {"expected": "met:1", "status": "match", "ms": 30.0},
            {"expected": "met:2", "status": "match", "ms": 40.0},
            {"expected": "none:1", "status": "no_match", "ms": 80.0},
        ],
    }


def test_an_evaluation_becomes_one_kpi_row():
    row = evaluation.kpi_row(_result(), "Visual words", "own vocabulary", 10088)
    assert row["at"] == "2026-11-12T09:19:16Z"
    assert row["date"] == "2026-11-12"
    assert row["stage"] == "Visual words"
    assert row["indexed_artworks"] == 10088
    assert row["recall_overall"] == 0.7
    assert row["recall_full"] == 1.0
    assert row["recall_zoomed"] == 0.25
    assert row["recall_oldcam"] == 0.5
    assert row["recall_cluttered"] == ""
    assert row["recall_angled"] == ""  # a view that was not measured stays empty
    assert row["not_sure_rate"] == 0.083  # 1 of the 12 known photos; unknown ones are left out
    assert row["p95_ms"] == 78.2
    assert row["evidence"] == "saved eval run (synthetic-400)"


def test_kpi_rows_are_appended_with_one_header(tmp_path):
    path = tmp_path / "kpi" / "recognition.csv"
    row = evaluation.kpi_row(_result(), "A, with a comma", "", 1)
    evaluation.append_kpi(row, path)
    evaluation.append_kpi(row | {"stage": "B"}, path)
    lines = path.read_text().splitlines()
    assert lines[0].split(",") == evaluation.KPI_FIELDS
    assert len(lines) == 3
    assert '"A, with a comma"' in lines[1]  # quoted, so the CSV stays valid


def _run_main(
    monkeypatch, tmp_path, argv: list[str], result: dict | None = None, speed_rows: list | None = None
) -> list[dict]:
    """Run the eval command with the matcher, index and KPI file replaced; returns KPI rows written.
    With `speed_rows`, speed rows go there instead of into the returned list."""
    written: list[dict] = []

    class Count:
        count = 10088

    class Client:
        def count(self, collection, exact):
            return Count()

    monkeypatch.setattr("sys.argv", ["eval", *argv])
    monkeypatch.setattr(evaluation, "Settings", lambda: _settings(tmp_path))
    monkeypatch.setattr(
        evaluation, "synthetic_queries", lambda *_, hard: [("met:1", "steep" if hard else "full", b"x")]
    )
    monkeypatch.setattr(evaluation, "evaluate", lambda queries, settings: result or _result())
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: Client())
    monkeypatch.setattr(evaluation, "append_kpi", lambda row, *where: written.append(row))
    monkeypatch.setattr(evaluation.speed, "append", (written if speed_rows is None else speed_rows).append)
    evaluation.main()
    return written


def test_the_eval_command_writes_its_result(monkeypatch, tmp_path, capsys):
    assert _run_main(monkeypatch, tmp_path, ["--synthetic", "1"]) == []  # no --kpi, no KPI row
    assert len(list((tmp_path / "eval").glob("*-synthetic-1.json"))) == 1
    assert "recall@1 0.7" in capsys.readouterr().out


def test_the_eval_command_adds_a_kpi_row_when_asked(monkeypatch, tmp_path):
    rows = _run_main(monkeypatch, tmp_path, ["--synthetic", "1", "--kpi", "Visual words", "--kpi-note", "why"])
    recognition, timed = rows
    assert (recognition["stage"], recognition["what_changed"], recognition["indexed_artworks"]) == (
        "Visual words",
        "why",
        10088,
    )
    assert (timed["source"], timed["what_changed"], timed["scans"]) == ("eval", "Visual words: why", "3")


def test_the_eval_command_needs_a_number_of_synthetic_views(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        _run_main(monkeypatch, tmp_path, [])


def test_an_older_kpi_file_gains_the_new_columns_and_keeps_its_rows(tmp_path):
    import csv

    path = tmp_path / "recognition.csv"
    old_fields = [f for f in evaluation.KPI_FIELDS if f not in ("recall_cluttered", "recall_oldcam")]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=old_fields)
        writer.writeheader()
        writer.writerow(dict.fromkeys(old_fields, "") | {"stage": "Old, with, commas", "recall_full": "0.9"})
    evaluation.append_kpi(evaluation.kpi_row(_result(), "New", "oldcam", 10088), path)
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    assert reader.fieldnames == evaluation.KPI_FIELDS
    assert [(r["stage"], r["recall_full"], r["recall_oldcam"]) for r in rows] == [
        ("Old, with, commas", "0.9", ""),
        ("New", "1.0", "0.5"),
    ]


def _matcher(monkeypatch, result: Result) -> None:
    monkeypatch.setattr(evaluation.search, "search", lambda *_: result)
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)


def test_every_scan_is_saved_with_its_outcome(monkeypatch, tmp_path):
    best = Candidate(artwork_id="met:1", inliers=77, score=0.9)
    _matcher(monkeypatch, Result(status="match", confidence=1.0, artwork_id="met:1", candidates=[best], route="words"))
    outcome = evaluation.evaluate([("met:1", "zoomed", b"x")], _settings(tmp_path), groups={})
    (record,) = outcome["queries"]
    assert record["ms"] >= 0
    assert record | {"ms": 0} == {
        "expected": "met:1",
        "view": "zoomed",
        "status": "match",
        "got": "met:1",
        "confidence": 1.0,
        "first_right": True,
        "inliers": 77,
        "route": "words",
        "ms": 0,
        "outcome": "hit",
    }


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        (Result(status="no_match", confidence=0.0), "missed"),
        (Result(status="match", confidence=1.0, artwork_id="met:9"), "false_match"),
        (
            Result(status="candidates", confidence=0.4, candidates=[Candidate("met:1", 20, 0.9)]),
            "candidate",
        ),
    ],
)
def test_outcomes_of_a_known_artwork(monkeypatch, tmp_path, result, outcome):
    _matcher(monkeypatch, result)
    saved = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert saved["queries"][0]["outcome"] == outcome


def test_a_failed_scan_is_saved_as_an_error(monkeypatch, tmp_path):
    def broken(*_):
        raise ValueError("bad image")

    _matcher(monkeypatch, Result(status="no_match", confidence=0.0))
    monkeypatch.setattr(evaluation.search, "search", broken)
    saved = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert saved["queries"] == [{"expected": "met:1", "view": "full", "outcome": "error"}]


def test_artworks_we_do_not_hold_are_counted_apart(monkeypatch, tmp_path):
    _matcher(monkeypatch, Result(status="match", confidence=1.0, artwork_id="met:1"))
    queries = [("met:1", "full", b"x"), ("none:aic:5", "full", b"y"), ("none", "zoomed", b"z")]
    saved = evaluation.evaluate(queries, _settings(tmp_path), groups={})
    totals = saved["totals"]
    assert totals["recall_1"] == 1.0  # of the one known artwork
    assert totals["unknown_queries"] == 2
    assert totals["false_matches_unknown"] == 2
    assert totals["false_matches"] == 2
    assert [q["outcome"] for q in saved["queries"]] == ["hit", "false_match", "false_match"]
    assert "not in the catalog 2  wrongly matched 2" in report(saved)


def test_refusing_or_only_offering_an_unknown_artwork(monkeypatch, tmp_path):
    _matcher(monkeypatch, Result(status="no_match", confidence=0.0))
    refused = evaluation.evaluate([("none:aic:5", "full", b"y")], _settings(tmp_path), groups={})
    assert refused["queries"][0]["outcome"] == "correct_refusal"
    assert refused["totals"]["false_matches_unknown"] == 0
    _matcher(monkeypatch, Result(status="candidates", confidence=0.3, candidates=[Candidate("met:1", 15, 0.5)]))
    offered = evaluation.evaluate([("none:aic:5", "full", b"y")], _settings(tmp_path), groups={})
    assert offered["queries"][0]["outcome"] == "false_candidate"
    assert offered["totals"]["false_candidates_unknown"] == 1


def _run(*outcomes: tuple[str, str, str]) -> dict:
    return {"queries": [{"expected": e, "view": v, "outcome": o} for e, v, o in outcomes]}


def test_comparing_two_runs_lists_what_was_gained_and_lost():
    before = _run(
        ("met:1", "zoomed", "missed"),
        ("met:2", "zoomed", "hit"),
        ("met:3", "full", "hit"),
        ("met:4", "partial", "missed"),
        ("none:aic:5", "full", "correct_refusal"),
        ("met:6", "full", "hit"),
    )
    after = _run(
        ("met:1", "zoomed", "hit"),
        ("met:2", "zoomed", "candidate"),
        ("met:3", "full", "hit"),
        ("met:4", "partial", "candidate"),  # wrong before and after: not a change
        ("none:aic:5", "full", "false_match"),
        ("met:7", "full", "hit"),
    )
    result = evaluation.compare(before, after)
    assert result["shared"] == 5
    assert result["only_in_one"] == 2
    assert result["gained"] == [{"expected": "met:1", "view": "zoomed", "before": "missed", "after": "hit"}]
    assert [(c["expected"], c["after"]) for c in result["lost"]] == [
        ("met:2", "candidate"),
        ("none:aic:5", "false_match"),
    ]
    assert result["by_view"] == {"full": {"gained": 0, "lost": 1}, "zoomed": {"gained": 1, "lost": 1}}
    text = evaluation.compare_report(result)
    assert "gained 1  lost 2" in text
    assert "none:aic:5: correct_refusal -> false_match" in text


def test_runs_without_shared_photos_cannot_be_compared():
    with pytest.raises(SystemExit):
        evaluation.compare({"totals": {}}, _run(("met:1", "full", "hit")))


def test_the_kpi_row_records_unknown_artworks():
    result = _result()
    result["totals"] |= {"unknown_queries": 200, "false_matches_unknown": 0}
    row = evaluation.kpi_row(result, "stage", "", 1)
    assert (row["unknown_queries"], row["false_matches_unknown"]) == (200, 0)
    # A run without unknown artworks leaves both empty, not a misleading zero.
    row = evaluation.kpi_row(_result(), "stage", "", 1)
    assert (row["unknown_queries"], row["false_matches_unknown"]) == ("", "")


class _Connection:
    def __init__(self, ids):
        self.ids = ids

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, _query):
        return [(artwork_id,) for artwork_id in self.ids]


def _jpeg(path, shade: int) -> None:
    import cv2
    import numpy as np

    rng = np.random.default_rng(shade)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), rng.integers(0, 255, (240, 320, 3), dtype=np.uint8))


def test_fetching_unknown_artworks_skips_the_catalog_and_stores_nothing_else(monkeypatch, tmp_path):
    from artlens_ai.catalog import Artwork
    from artlens_ai.images import DownloadError

    seen = {}

    def loader(client, settings, limit, skip_ids):
        seen["skip"], seen["limit"] = skip_ids, limit
        for number in (1, 2, 3):
            yield Artwork("aic", str(number), "t", "https://x/a", f"https://x/{number}.jpg", "CC0")

    def download(client, url, destination):
        if url.endswith("2.jpg"):
            raise DownloadError("not a valid JPEG")
        _jpeg(destination, 1)
        return True

    monkeypatch.setattr(evaluation, "connect", lambda settings: _Connection(["aic:7", "met:8"]))
    monkeypatch.setattr(evaluation, "LOADERS", {"aic": loader})
    monkeypatch.setattr(evaluation, "download_image", download)
    monkeypatch.setattr(evaluation.time, "sleep", lambda _: None)
    counts = evaluation.fetch_unknown(_settings(tmp_path), client=None, count=3)
    assert counts == {"stored": 2, "failed": 1}
    assert seen == {"skip": {"aic:7", "met:8"}, "limit": 3}
    assert sorted(p.name for p in (tmp_path / "eval" / "unknown").iterdir()) == ["aic-1.jpg", "aic-3.jpg"]


def test_unknown_views_leave_out_an_artwork_that_has_since_been_added(tmp_path):
    settings = _settings(tmp_path)
    for number in (1, 2, 3):
        _jpeg(evaluation.unknown_dir(settings) / f"met-{number}.jpg", number)
    queries = evaluation.unknown_queries(settings, 2, seed=7, held={"met:2"})
    assert sorted(expected for expected, _, _ in queries) == ["none:met:1", "none:met:3"]
    assert all(not evaluation.is_known(expected) and data[:2] == b"\xff\xd8" for expected, _, data in queries)
    # Repeatable for a seed.
    assert queries == evaluation.unknown_queries(settings, 2, seed=7, held={"met:2"})
    with pytest.raises(SystemExit):
        evaluation.unknown_queries(settings, 3, seed=7, held={"met:2"})


def test_known_and_unknown_ids_are_told_apart():
    assert evaluation.is_known("met:1")
    assert not evaluation.is_known("none")
    assert not evaluation.is_known("none:met:1")
    assert evaluation.is_known("nonesuch:1")


def test_the_eval_command_compares_two_saved_runs(monkeypatch, tmp_path, capsys):
    import json

    (tmp_path / "a.json").write_text(json.dumps(_run(("met:1", "full", "missed"))))
    (tmp_path / "b.json").write_text(json.dumps(_run(("met:1", "full", "hit"))))
    assert _run_main(monkeypatch, tmp_path, ["--compare", str(tmp_path / "a.json"), str(tmp_path / "b.json")]) == []
    assert "gained 1  lost 0" in capsys.readouterr().out


def test_the_eval_command_adds_unknown_views(monkeypatch, tmp_path):
    asked = {}

    def unknown(settings, count, seed, held, hard):
        asked.update(count=count, held=held, hard=hard)
        return [("none:met:5", "full", b"y")]

    monkeypatch.setattr(evaluation, "connect", lambda settings: _Connection(["met:1"]))
    monkeypatch.setattr(evaluation, "unknown_queries", unknown)
    _run_main(monkeypatch, tmp_path, ["--synthetic", "1", "--unknown", "1"])
    assert asked == {"count": 1, "held": {"met:1"}, "hard": False}
    assert len(list((tmp_path / "eval").glob("*-synthetic-1-unknown-1.json"))) == 1


def test_the_eval_command_fetches_unknown_artworks_and_stops(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(evaluation, "fetch_unknown", lambda settings, client, count: {"stored": count, "failed": 0})
    assert _run_main(monkeypatch, tmp_path, ["--fetch-unknown", "4"]) == []
    assert "'stored': 4" in capsys.readouterr().out
    assert not list((tmp_path / "eval").glob("*.json"))


# The nearest artwork shown on a no-match (#149).


def _no_match_with_nearest(monkeypatch, artwork_id: str, inliers: int = 9) -> None:
    near = Candidate(artwork_id=artwork_id, inliers=inliers, score=0.4)
    _matcher(monkeypatch, Result(status="no_match", confidence=0.0, route="words", nearest=near))


def test_the_nearest_is_saved_with_the_photo(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:5", inliers=10)
    (record,) = evaluation.evaluate([("met:1", "zoomed", b"x")], _settings(tmp_path), groups={})["queries"]
    assert (record["nearest"], record["nearest_inliers"], record["outcome"]) == ("met:5", 10, "missed")


def test_a_photo_without_a_nearest_saves_none(monkeypatch, tmp_path):
    _matcher(monkeypatch, Result(status="no_match", confidence=0.0))
    (record,) = evaluation.evaluate([("met:1", "zoomed", b"x")], _settings(tmp_path), groups={})["queries"]
    assert "nearest" not in record and "nearest_inliers" not in record


def test_an_unknown_artwork_with_a_nearest_is_counted_and_still_correctly_refused(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:5")
    outcome = evaluation.evaluate([("none:aic:9", "full", b"x")], _settings(tmp_path), groups={})
    assert outcome["by_view"]["full"]["correct_refusals"] == 1
    assert outcome["totals"]["false_matches_unknown"] == 0
    assert outcome["totals"]["nearest_shown_unknown"] == 1
    assert outcome["totals"]["nearest_shown_known"] == 0


def test_a_known_miss_whose_nearest_is_the_right_artwork_counts_as_right(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:1")
    totals = evaluation.evaluate([("met:1", "oldcam", b"x")], _settings(tmp_path), groups={})["totals"]
    assert (totals["nearest_shown_known"], totals["nearest_right_known"], totals["no_match_known"]) == (1, 1, 1)
    assert totals["recall_1"] == 0.0  # a nearest is never a hit


def test_another_record_of_the_same_artwork_as_nearest_counts_as_right(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "aic:131611")
    groups = {"aic:131611": "aic:131611", "aic:131612": "aic:131611"}
    totals = evaluation.evaluate([("aic:131612", "partial", b"x")], _settings(tmp_path), groups=groups)["totals"]
    assert totals["nearest_right_known"] == 1


def test_a_known_miss_whose_nearest_is_another_artwork_is_not_right(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:2")
    totals = evaluation.evaluate([("met:1", "oldcam", b"x")], _settings(tmp_path), groups={})["totals"]
    assert (totals["nearest_shown_known"], totals["nearest_right_known"]) == (1, 0)


def test_the_report_and_the_kpi_row_show_the_nearest(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:5")
    queries = [("none:aic:9", "full", b"x"), ("met:1", "oldcam", b"y"), ("met:5", "oldcam", b"z")]
    result = evaluation.evaluate(queries, _settings(tmp_path), groups={}) | {"source": "synthetic-2-unknown-1"}
    report = evaluation.report(result)
    assert "nearest shown: unknown 1 of 1 (not in the catalog, so a different work)" in report
    assert "known no-matches 2 of 2, 1 right" in report
    row = evaluation.kpi_row(result, "Nearest", "measured", 10)
    assert (row["nearest_shown_unknown"], row["nearest_unknown_rate"]) == (1, 1.0)
    assert (row["no_match_known"], row["nearest_shown_known"], row["nearest_right_known"]) == (2, 2, 1)


def test_a_candidate_miss_is_not_counted_among_the_no_matches(monkeypatch, tmp_path):
    miss = Result(
        status="candidates", confidence=0.2, candidates=[Candidate(artwork_id="met:9", inliers=13, score=0.4)]
    )
    near = Result(status="no_match", confidence=0.0, nearest=Candidate(artwork_id="met:2", inliers=9, score=0.4))
    answers = iter([miss, near])
    monkeypatch.setattr(evaluation.search, "search", lambda *_: next(answers))
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)
    queries = [("met:1", "zoomed", b"x"), ("met:2", "zoomed", b"y")]
    totals = evaluation.evaluate(queries, _settings(tmp_path), groups={})["totals"]
    # Both photos missed, but only the plain no-match could show a nearest.
    assert (totals["no_match_known"], totals["nearest_shown_known"], totals["nearest_right_known"]) == (1, 1, 1)


def test_an_older_result_without_nearest_figures_leaves_the_columns_empty():
    row = evaluation.kpi_row(_result(), "Visual words", "own vocabulary", 10088)
    names = (
        "nearest_shown_unknown",
        "nearest_unknown_rate",
        "no_match_known",
        "nearest_shown_known",
        "nearest_right_known",
    )
    assert [row[name] for name in names] == [""] * len(names)


def test_a_run_without_unknown_artworks_leaves_the_unknown_figures_out(monkeypatch, tmp_path):
    _no_match_with_nearest(monkeypatch, "met:1")
    result = evaluation.evaluate([("met:1", "oldcam", b"x")], _settings(tmp_path), groups={}) | {
        "source": "synthetic-1"
    }
    report = evaluation.report(result)
    assert "nearest shown: known no-matches 1 of 1, 1 right" in report
    assert "unknown 0 of 0" not in report
    row = evaluation.kpi_row(result, "Nearest", "measured", 10)
    assert (row["nearest_shown_unknown"], row["nearest_unknown_rate"]) == ("", "")
    assert (row["no_match_known"], row["nearest_shown_known"], row["nearest_right_known"]) == (1, 1, 1)


def test_an_unknown_artwork_refused_without_a_nearest_is_not_counted(monkeypatch, tmp_path):
    _matcher(monkeypatch, Result(status="no_match", confidence=0.0))
    totals = evaluation.evaluate([("none:aic:9", "full", b"x")], _settings(tmp_path), groups={})["totals"]
    assert (totals["nearest_shown_unknown"], totals["false_matches_unknown"]) == (0, 0)


def test_the_report_of_an_older_result_has_no_nearest_line():
    assert "nearest shown" not in evaluation.report(_result())


def test_stage_summary_is_over_the_queries_that_ran_the_stage():
    summary = evaluation.stage_summary({"words": [10.0, 30.0], "light": [40.0], "lowres": []})
    assert summary["words"] == {
        "runs": 2,
        "p50_ms": _percentile([10.0, 30.0], 0.5),
        "p95_ms": _percentile([10.0, 30.0], 0.95),
        "mean_ms": 20.0,
    }
    assert (summary["light"]["runs"], summary["light"]["p50_ms"], summary["light"]["mean_ms"]) == (1, 40.0, 40.0)
    assert "lowres" not in summary


def test_evaluate_reports_stage_times_for_every_query(monkeypatch, tmp_path):
    def timed(*_):
        with evaluation.timing.stage("words"):
            pass
        return Result(status="match", confidence=1.0, artwork_id="met:1")

    _match(monkeypatch, "met:1")
    monkeypatch.setattr(evaluation.search, "search", timed)
    outcome = evaluation.evaluate([("met:1", "full", b"x"), ("met:1", "full", b"y")], _settings(tmp_path), groups={})
    assert set(outcome["stages"]) == {"words"}  # stages a query skipped are not counted as 0 ms
    assert outcome["stages"]["words"]["runs"] == 2
    assert outcome["stages"]["words"]["p95_ms"] >= 0


def test_a_failed_query_is_left_out_of_the_stage_table(monkeypatch, tmp_path):
    def broken(*_):
        with evaluation.timing.stage("decode"):
            raise ValueError("bad image")

    _match(monkeypatch, "met:1")
    monkeypatch.setattr(evaluation.search, "search", broken)
    outcome = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups={})
    assert outcome["stages"] == {}


def test_report_prints_the_stage_table_only_when_there_is_one():
    base = {"totals": {"queries": 1, "recall_1": 1.0, "false_matches": 0, "p50_ms": 1.0, "p95_ms": 2.0}, "by_view": {}}
    assert "mean ms" not in report(base)
    text = report(base | {"stages": {"words": {"runs": 180, "p50_ms": 95.0, "p95_ms": 210.5, "mean_ms": 120.0}}})
    row = next(line for line in text.splitlines() if line.startswith("words"))
    assert row.split() == ["words", "180", "95.0", "210.5", "120.0"]
    assert "over the queries that ran the stage" in text


def _timed_result() -> dict:
    return _result() | {
        "queries": [
            {"expected": "met:1", "status": "match", "ms": 100.0},
            {"expected": "met:2", "status": "match", "ms": 300.0},
            {"expected": "none:1", "status": "no_match", "ms": 900.0},
            {"expected": "met:3", "outcome": "error"},
        ],
        "stages": {"fingerprint": {"runs": 3, "p50_ms": 70.4, "p95_ms": 90.0, "mean_ms": 75.0}},
    }


def test_an_evaluation_becomes_one_speed_row_with_matches_and_misses_apart():
    row = evaluation.speed_row(_timed_result(), "Lazy crops", "#236")
    assert (row["source"], row["what_changed"]) == ("eval", "Lazy crops: #236")
    assert (row["scans"], row["matched"]) == ("3", "2")
    assert (row["match_p50_ms"], row["match_p95_ms"]) == ("100", "300")
    assert (row["miss_p50_ms"], row["all_p50_ms"]) == ("900", "300")
    assert row["stages_p50"] == "fingerprint:70"


def test_an_evaluation_with_no_timed_query_adds_no_speed_row():
    assert evaluation.speed_row(_result() | {"queries": [{"outcome": "error"}]}, "x") is None


def test_eval_stages_are_listed_in_scan_order():
    result = _timed_result() | {
        "stages": {
            "verify": {"p50_ms": 6.4},
            "decode": {"p50_ms": 3.0},
            "words": {"p50_ms": 70.4},
            "light": {"p50_ms": 70.6},
        }
    }
    assert evaluation.speed_row(result, "x")["stages_p50"] == "decode:3,words:70,verify:6,light:71"


def test_kpi_with_no_timed_query_writes_the_recognition_row_only(monkeypatch, tmp_path):
    speeds: list[dict] = []
    untimed = _result() | {"queries": [{"outcome": "error"}]}
    rows = _run_main(monkeypatch, tmp_path, ["--synthetic", "1", "--kpi", "x"], result=untimed, speed_rows=speeds)
    assert len(rows) == 1 and rows[0]["stage"] == "x"
    assert speeds == []


def test_without_kpi_neither_row_is_written(monkeypatch, tmp_path):
    speeds: list[dict] = []
    assert _run_main(monkeypatch, tmp_path, ["--synthetic", "1"], result=_timed_result(), speed_rows=speeds) == []
    assert speeds == []


@pytest.mark.parametrize(
    ("argv", "sent"),
    [
        (["--synthetic", "1", "--kpi", "A name", "--kpi-note", "a note"], 1),
        (["--synthetic", "1"], 0),  # not a run for the history
        (["--synthetic", "1", "--hard", "--kpi", "x"], 0),  # hard photos never mix with the others
    ],
)
def test_only_a_run_for_the_kpi_history_is_sent_to_the_dashboard(monkeypatch, tmp_path, argv, sent):
    bodies = []
    monkeypatch.setattr(evaluation.send_result, "send", lambda build: bodies.append(build()))
    rows = _run_main(monkeypatch, tmp_path, argv)
    assert len(bodies) == sent
    if sent:
        assert (bodies[0]["at"], bodies[0]["artworks"]) == (rows[0]["at"], 10088)
        assert "name" not in str(bodies) and "note" not in str(bodies)


def test_a_run_with_failed_photos_is_recorded_but_not_sent(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ARTLENS_RESULTS_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("ARTLENS_RESULTS_KEY", "k" * 43)
    monkeypatch.setattr(evaluation.send_result, "_post", lambda *_: pytest.fail("sent"))
    result = _result()
    result["queries"].append({"expected": "met:3", "view": "full", "outcome": "error"})
    assert _run_main(monkeypatch, tmp_path, ["--synthetic", "10", "--kpi", "x"], result)
    assert "result not sent: 1 of 4 test photos failed with an error" in capsys.readouterr().out


def test_the_artlens_stages_are_reported_in_the_order_a_scan_runs_them():
    assert evaluation.STAGES[:4] == ("decode", "embed", "fast", "fingerprint")


def _by_photo(monkeypatch, results: dict[bytes, Result]) -> None:
    """The matcher answers each photo (by its bytes) with its own result."""
    monkeypatch.setattr(evaluation.search, "search", lambda image, *_: results[image])
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(evaluation.index, "valkey", lambda settings: None)


def test_precision_counts_every_firm_answer_and_rejection_only_known_photos(monkeypatch, tmp_path):
    offered = Result(status="candidates", confidence=0.4, candidates=[Candidate("met:3", 20, 0.9)])
    _by_photo(
        monkeypatch,
        {
            b"right": Result(status="match", confidence=1.0, artwork_id="met:1"),
            b"wrong": Result(status="match", confidence=1.0, artwork_id="met:9"),
            b"unsure": offered,
            b"none": Result(status="no_match", confidence=0.0),
            b"unknown": Result(status="match", confidence=1.0, artwork_id="met:5"),
            b"refused": Result(status="no_match", confidence=0.0),
        },
    )
    queries = [
        ("met:1", "full", b"right"),
        ("met:2", "full", b"wrong"),
        ("met:3", "zoomed", b"unsure"),  # right artwork, but only "not sure": no firm answer
        ("met:4", "zoomed", b"none"),
        ("none:aic:5", "full", b"unknown"),
        ("none:aic:6", "full", b"refused"),
    ]
    totals = evaluation.evaluate(queries, _settings(tmp_path), groups={})["totals"]
    # Firm answers: right, wrong, unknown matched; 1 of 3 right.
    assert (totals["answered"], totals["precision"]) == (3, 0.333)
    # Known photos with no firm answer: "not sure" and no match, 2 of 4. Unknown refusals are correct, not rejections.
    assert totals["rejection_rate"] == 0.5


def test_precision_and_rejection_are_empty_when_nothing_could_be_worked_out(monkeypatch, tmp_path):
    _by_photo(monkeypatch, {b"refused": Result(status="no_match", confidence=0.0)})
    totals = evaluation.evaluate([("none:aic:6", "full", b"refused")], _settings(tmp_path), groups={})["totals"]
    assert totals["answered"] == 0
    assert totals["precision"] is None and totals["rejection_rate"] is None
    assert "precision - of 0 answers  rejected -" in report(
        {"totals": {**totals, "queries": 1, "recall_1": None, "p50_ms": 0.0, "p95_ms": 0.0}, "by_view": {}}
    )
    row = evaluation.kpi_row({**_result(), "totals": {**_result()["totals"], **totals}}, "Nothing answered", "", 1)
    assert row["answered"] == 0 and row["precision"] == row["rejection_rate"] == ""


def test_precision_and_rejection_reach_the_report_and_the_kpi_row(monkeypatch, tmp_path):
    _by_photo(
        monkeypatch,
        {b"right": Result(status="match", confidence=1.0, artwork_id="met:1"), b"none": Result("no_match", 0.0)},
    )
    saved = evaluation.evaluate([("met:1", "full", b"right"), ("met:2", "full", b"none")], _settings(tmp_path), {})
    assert "precision 1.0 of 1 answers (meets 99% target)  rejected 0.5" in report(saved)
    row = evaluation.kpi_row(saved, "Sure-Shot", "", 1)
    assert (row["answered"], row["precision"], row["rejection_rate"]) == (1, 1.0, 0.5)
    assert evaluation.KPI_FIELDS[-4:] == ["answered", "precision", "rejection_rate", "evidence"]


def test_a_run_saved_before_precision_existed_leaves_the_columns_empty():
    row = evaluation.kpi_row(_result(), "Older run", "", 1)
    assert row["answered"] == row["precision"] == row["rejection_rate"] == ""


def test_a_failed_known_scan_is_a_rejection_not_an_answer(monkeypatch, tmp_path):
    def search(image, *_):
        if image == b"broken":
            raise RuntimeError("down")
        return Result(status="match", confidence=1.0, artwork_id="met:1")

    _by_photo(monkeypatch, {})
    monkeypatch.setattr(evaluation.search, "search", search)
    queries = [("met:1", "full", b"ok"), ("met:2", "full", b"broken")]
    totals = evaluation.evaluate(queries, _settings(tmp_path), {})["totals"]
    assert (totals["answered"], totals["precision"], totals["rejection_rate"]) == (1, 1.0, 0.5)


def test_another_record_of_the_same_artwork_is_a_right_answer(monkeypatch, tmp_path):
    _by_photo(monkeypatch, {b"x": Result(status="match", confidence=1.0, artwork_id="met:2")})
    groups = {"met:1": "g", "met:2": "g"}
    totals = evaluation.evaluate([("met:1", "full", b"x")], _settings(tmp_path), groups)["totals"]
    assert (totals["precision"], totals["rejection_rate"]) == (1.0, 0.0)


def test_precision_just_under_the_target_never_rounds_up_to_it(monkeypatch, tmp_path):
    right = Result(status="match", confidence=1.0, artwork_id="met:1")
    _by_photo(monkeypatch, {b"r": right, b"w": Result(status="match", confidence=1.0, artwork_id="met:9")})
    queries = [("met:1", "full", b"r")] * 95 + [("met:2", "full", b"w")]  # 95 of 96 = 0.98958...
    assert evaluation.evaluate(queries, _settings(tmp_path), {})["totals"]["precision"] == 0.989


def test_a_demo_row_leaves_the_new_columns_empty():
    from datetime import UTC, datetime

    from artlens_ai import demo

    scored = {"counts": {"right": 1, "wrong": 0, "not_sure": 0, "no_match": 0}, "rows": [{}], "scans": 1,
              "p50_ms": 1.0, "p95_ms": 1.0}  # fmt: skip
    row = demo.kpi_row(scored, 1, datetime(2026, 12, 18, tzinfo=UTC))
    assert row["answered"] == row["precision"] == row["rejection_rate"] == ""


def test_the_report_says_when_precision_is_below_the_target(monkeypatch, tmp_path):
    right = Result(status="match", confidence=1.0, artwork_id="met:1")
    _by_photo(monkeypatch, {b"r": right, b"w": Result(status="match", confidence=1.0, artwork_id="met:9")})
    queries = [("met:1", "full", b"r")] * 95 + [("met:2", "full", b"w")]
    assert "precision 0.989 of 96 answers (below 99% target)" in report(
        evaluation.evaluate(queries, _settings(tmp_path), {})
    )


def test_a_hard_run_is_sent_as_the_app_sends_photos_in_each_hard_condition(tmp_path):
    settings = _settings(tmp_path)
    folder = evaluation.unknown_dir(settings)
    folder.mkdir(parents=True)
    for number in range(5):
        cv2.imwrite(str(folder / f"met-{number}.jpg"), artwork(number, (900, 1200)))
    queries = evaluation.unknown_queries(settings, 5, seed=7, held=set(), hard=True)
    assert [view for _, view, _ in queries] == list(views.HARD_VIEW_TYPES)
    for _, _, data in queries:
        photo = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        assert max(photo.shape[:2]) == evaluation.APP_LONG_SIDE
    standard = evaluation.unknown_queries(settings, 5, seed=7, held=set())
    assert [view for _, view, _ in standard] == list(views.VIEW_TYPES[:5])
    assert max(cv2.imdecode(np.frombuffer(standard[0][2], np.uint8), 1).shape[:2]) == 1200  # as before


def test_hard_photos_of_the_catalogue_go_through_every_hard_condition(monkeypatch, tmp_path):
    settings = _settings(tmp_path)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(settings.data_dir / "a.jpg"), artwork(1, (300, 400)))
    ids = [f"met:{number}" for number in range(5)]
    monkeypatch.setattr(evaluation.index, "qdrant", lambda _: None)
    monkeypatch.setattr(evaluation.index, "indexed_ids", lambda _: set(ids))
    rows = SimpleNamespace(fetchall=lambda: [(artwork_id, "a.jpg") for artwork_id in ids])
    database = SimpleNamespace(execute=lambda _: rows)
    monkeypatch.setattr(evaluation, "connect", lambda _: contextlib.nullcontext(database))
    hard = evaluation.synthetic_queries(settings, 5, seed=7, hard=True)
    assert [view for _, view, _ in hard] == list(views.HARD_VIEW_TYPES)
    assert [view for _, view, _ in evaluation.synthetic_queries(settings, 5, seed=7)] == list(views.VIEW_TYPES[:5])


def test_a_small_hard_photo_is_not_enlarged():
    _, data = evaluation._photo(artwork(3, (300, 400)), 0, 7, hard=True)
    assert cv2.imdecode(np.frombuffer(data, np.uint8), 1).shape[:2] == (300, 400)


def test_a_hard_run_goes_to_its_own_history_only(monkeypatch, tmp_path):
    hard_file, speeds = tmp_path / "hard-cases.csv", []
    real_append, asked = evaluation.append_kpi, []
    monkeypatch.setattr(evaluation, "HARD_KPI_FILE", hard_file)
    _run_main(monkeypatch, tmp_path, ["--synthetic", "1", "--hard"], speed_rows=speeds)
    monkeypatch.setattr(evaluation, "evaluate", lambda queries, settings: asked.extend(queries) or _result())
    assert len(list((tmp_path / "eval").glob("*-hard-1.json"))) == 1
    rows = []
    monkeypatch.setattr("sys.argv", ["eval", "--synthetic", "1", "--hard", "--kpi", "Steep", "--kpi-note", "why"])
    monkeypatch.setattr(evaluation, "append_kpi", lambda *a: rows.append(a) or real_append(*a))
    evaluation.main()
    assert [view for _, view, _ in asked] == ["steep"]  # --hard reached the photos too
    assert [(row["stage"], path) for row, path, _ in rows] == [("Steep", hard_file)]
    assert speeds == []
    assert hard_file.read_text().splitlines()[0].split(",") == evaluation.HARD_KPI_FIELDS


def test_the_hard_row_has_each_conditions_recall_and_the_precision():
    result = _result()
    result["by_view"] = {"steep": {"queries": 4, "recall_1": 0.75, **_timing()}}
    result["totals"] |= {"answered": 3, "precision": 1.0}
    row = evaluation.hard_kpi_row(result, "x", "", 10)
    assert (row["recall_steep"], row["recall_glare"], row["precision"], row["answered"]) == (0.75, "", 1.0, 3)
    assert list(row) == evaluation.HARD_KPI_FIELDS


def test_the_grain_of_a_dim_photo_does_not_depend_on_the_size_of_the_original():
    def grain(size: tuple[int, int]) -> float:
        number = views.HARD_VIEW_TYPES.index("dim")
        _, data = evaluation._photo(np.full((*size, 3), 128, np.uint8), number, 7, hard=True)
        return float(cv2.imdecode(np.frombuffer(data, np.uint8), 1).std())

    assert grain((3000, 3000)) == pytest.approx(grain((768, 768)), rel=0.05)


def test_the_confidence_table_sets_each_claim_against_how_often_it_was_right(monkeypatch, tmp_path):
    def unsure(first: str, confidence: float = 0.6) -> Result:
        return Result("candidates", confidence, candidates=[Candidate(first, 20, 0.9), Candidate("met:3", 15, 0.8)])

    _by_photo(
        monkeypatch,
        {
            b"right": Result("match", 0.99, artwork_id="met:1"),
            b"wrong": Result("match", 0.99, artwork_id="met:9"),
            b"first": unsure("met:3"),
            b"second": unsure("met:9"),  # the right artwork is only the second choice
            b"unknown": unsure("met:5"),
            b"weak": unsure("met:3", 0.3),
            b"none": Result("no_match", 0.0),
        },
    )
    queries = [("met:1", "full", b"right"), ("met:2", "full", b"wrong"), ("met:4", "full", b"none")]
    queries += [("met:3", "full", photo) for photo in (b"first", b"second", b"weak")]
    queries += [("none:aic:5", "full", b"unknown")]
    saved = evaluation.evaluate(queries, _settings(tmp_path), groups={})
    assert saved["confidence"] == [
        {"status": "match", "confidence": 0.99, "photos": 2, "right": 1, "share": 0.5},
        {"status": "candidates", "confidence": 0.6, "photos": 3, "right": 1, "share": 0.333},
        {"status": "candidates", "confidence": 0.3, "photos": 1, "right": 1, "share": 1.0},
    ]
    assert "candidates      0.600       3      1  0.333" in report(saved)
    assert "candidates  " not in report({**saved, "confidence": []})


def test_the_confidence_table_counts_linked_records_as_right_and_leaves_failed_scans_out(monkeypatch, tmp_path):
    answers = {
        b"twin": Result("match", 0.99, artwork_id="met:1"),
        b"whole": Result("candidates", 0.9, candidates=[Candidate("aic:9", 20, 0.9)]),
    }
    _by_photo(monkeypatch, answers)  # b"broken" has no answer, so its scan fails
    queries = [("aic:1", "full", b"twin"), ("aic:8", "full", b"whole"), ("met:3", "full", b"broken")]
    groups = {"aic:1": "aic:1", "met:1": "aic:1"}
    saved = evaluation.evaluate(queries, _settings(tmp_path), groups, {"aic:8": "aic:9"})
    assert [(row["confidence"], row["photos"], row["right"]) for row in saved["confidence"]] == [
        (0.99, 1, 1),
        (0.9, 1, 1),
    ]


def test_a_share_just_under_its_claim_is_rounded_down():
    records = [{"status": "match", "confidence": 0.99, "first_right": n > 0} for n in range(96)]
    assert evaluation.confidence_table(records)[0]["share"] == 0.989
