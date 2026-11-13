"""The evaluation harness, plus a floor that fails the build if the matcher regresses."""

import os

import pytest
from artlens_ai import eval as evaluation
from artlens_ai.eval import _percentile, report
from artlens_ai.search import Candidate, Result
from artlens_ai.settings import Settings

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


def _run_main(monkeypatch, tmp_path, argv: list[str]) -> list[dict]:
    """Run the eval command with the matcher, index and KPI file replaced; returns KPI rows written."""
    written: list[dict] = []

    class Count:
        count = 10088

    class Client:
        def count(self, collection, exact):
            return Count()

    monkeypatch.setattr("sys.argv", ["eval", *argv])
    monkeypatch.setattr(evaluation, "Settings", lambda: _settings(tmp_path))
    monkeypatch.setattr(evaluation, "synthetic_queries", lambda settings, count, seed: [("met:1", "full", b"x")])
    monkeypatch.setattr(evaluation, "evaluate", lambda queries, settings: _result())
    monkeypatch.setattr(evaluation.index, "qdrant", lambda settings: Client())
    monkeypatch.setattr(evaluation, "append_kpi", written.append)
    evaluation.main()
    return written


def test_the_eval_command_writes_its_result(monkeypatch, tmp_path, capsys):
    assert _run_main(monkeypatch, tmp_path, ["--synthetic", "1"]) == []  # no --kpi, no KPI row
    assert len(list((tmp_path / "eval").glob("*-synthetic-1.json"))) == 1
    assert "recall@1 0.7" in capsys.readouterr().out


def test_the_eval_command_adds_a_kpi_row_when_asked(monkeypatch, tmp_path):
    rows = _run_main(monkeypatch, tmp_path, ["--synthetic", "1", "--kpi", "Visual words", "--kpi-note", "why"])
    assert [(r["stage"], r["what_changed"], r["indexed_artworks"]) for r in rows] == [("Visual words", "why", 10088)]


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
