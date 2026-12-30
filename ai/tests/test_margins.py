"""Tests for the ArtLens-1 margin measurement (#267): read-only analysis, no matcher change."""

import numpy as np
import pytest
from artlens_ai import margins
from artlens_ai.margins import RIGHT, UNKNOWN, WRONG, Pick


def pick(outcome: str, similarity: float, rival: float, view: str = "full", seed: int = 41) -> Pick:
    expected = "met:1" if outcome != UNKNOWN else "none:x"
    top = "met:1" if outcome == RIGHT else "met:2"
    return Pick(seed, expected, view, top, similarity, rival, outcome)


# read_pick


def test_a_right_first_pick_and_its_margin_against_the_next_artwork():
    found = margins.read_pick(41, "met:1", "full", [("met:1", 0.9), ("met:2", 0.6)], {}, {})
    assert (found.outcome, found.top, found.similarity, found.rival, found.margin) == (RIGHT, "met:1", 0.9, 0.6, 0.3)


def test_another_record_of_the_same_artwork_is_not_a_rival():
    groups = {"met:1": "g", "nga:9": "g"}
    found = margins.read_pick(41, "met:1", "full", [("met:1", 0.9), ("nga:9", 0.88), ("met:2", 0.5)], groups, {})
    assert found.rival == 0.5
    assert found.margin == pytest.approx(0.4)


def test_a_first_pick_that_is_another_record_of_the_expected_artwork_counts_as_right():
    groups = {"met:1": "g", "nga:9": "g"}
    found = margins.read_pick(41, "met:1", "angled", [("nga:9", 0.8), ("met:3", 0.7)], groups, {})
    assert found.outcome == RIGHT


def test_a_wrong_first_pick():
    found = margins.read_pick(41, "met:1", "zoomed", [("met:2", 0.7), ("met:1", 0.69)], {}, {})
    assert found.outcome == WRONG
    assert found.margin == pytest.approx(0.01)


def test_any_first_pick_for_an_unknown_painting_is_marked_unknown():
    found = margins.read_pick(41, "none:aic:5", "full", [("met:2", 0.95), ("met:3", 0.4)], {}, {})
    assert found.outcome == UNKNOWN


def test_no_different_artwork_among_the_neighbours_means_no_rival_and_never_cleared():
    alone = margins.read_pick(41, "met:1", "full", [("met:1", 0.8)], {}, {})
    groups = {"met:1": "g", "nga:9": "g"}
    only_its_records = margins.read_pick(41, "met:1", "full", [("met:1", 0.95), ("nga:9", 0.9)], groups, {})
    for found in (alone, only_its_records):
        assert (found.rival, found.margin) == (None, 0.0)
        assert not margins.clears(found, 0.0, 0.0)


def test_no_neighbours_is_never_cleared_and_a_known_view_counts_as_not_right():
    known = margins.read_pick(41, "met:1", "full", [], {}, {})
    unknown = margins.read_pick(41, "none:x", "full", [], {}, {})
    assert (known.top, known.outcome) == (None, WRONG)
    assert unknown.outcome == UNKNOWN
    assert not margins.clears(known, 0.0, 0.0)
    assert known.rival is None
    assert margins.outcome_stats([known, unknown]) == margins.outcome_stats([])


# choose


def test_the_chosen_pair_lets_no_wrong_or_unknown_pick_through_and_clears_the_most_right_ones():
    picks = [
        pick(RIGHT, 0.95, 0.50),
        pick(RIGHT, 0.80, 0.70),  # high similarity but a close rival
        pick(RIGHT, 0.60, 0.20),
        pick(WRONG, 0.75, 0.70),
        pick(UNKNOWN, 0.70, 0.30, seed=13),
    ]
    chosen = margins.choose(picks)
    assert chosen is not None
    cleared = [p for p in picks if margins.clears(p, chosen["similarity"], chosen["margin"])]
    assert all(p.outcome == RIGHT for p in cleared)
    # Similarity above the wrong pick's 0.75 clears the two surest right picks; the 0.60 one can't
    # join without the margin alone, and a margin low enough for it lets the wrong one through.
    assert {p.similarity for p in cleared} == {0.95, 0.80}
    best_possible = max(
        sum(margins.clears(p, s, m) for p in picks)
        for s in margins.SIMILARITY_GRID
        for m in margins.MARGIN_GRID
        if not any(margins.clears(p, s, m) and p.outcome != RIGHT for p in picks)
    )
    assert len(cleared) == best_possible


def test_a_wrong_pick_on_any_seed_rules_a_pair_out_for_all_seeds():
    picks = [pick(RIGHT, 0.9, 0.3, seed=41), pick(WRONG, 0.85, 0.3, seed=29)]
    chosen = margins.choose(picks)
    assert chosen is not None
    assert not margins.clears(picks[1], chosen["similarity"], chosen["margin"])


def test_ties_go_to_the_safer_pair():
    chosen = margins.choose([pick(RIGHT, 0.95, 0.5)])
    assert chosen == {"similarity": 0.95, "margin": 0.3}  # highest pair in the grid that still clears it


def test_no_safe_pair_when_every_wrong_pick_is_at_least_as_sure_as_the_right_ones():
    assert margins.choose([pick(RIGHT, 0.5, 0.4), pick(WRONG, 0.99, 0.0)]) is None
    assert margins.choose([pick(WRONG, 0.9, 0.1)]) is None
    assert margins.choose([]) is None


# coverage and summary


def test_coverage_counts_known_views_only_overall_and_per_view():
    picks = [
        pick(RIGHT, 0.9, 0.3, view="full"),
        pick(RIGHT, 0.5, 0.4, view="full"),
        pick(WRONG, 0.4, 0.3, view="zoomed"),
        pick(UNKNOWN, 0.9, 0.3, view="full"),
    ]
    cover = margins.coverage(picks, 0.8, 0.2)
    assert cover["overall"] == {"known": 3, "cleared": 1, "share": 0.333}
    assert cover["by_view"]["full"] == {"known": 2, "cleared": 1, "share": 0.5}
    assert cover["by_view"]["zoomed"] == {"known": 1, "cleared": 0, "share": 0.0}


def test_summary_and_report_with_and_without_a_safe_pair():
    picks = [pick(RIGHT, 0.9, 0.3), pick(RIGHT, 0.85, 0.2, seed=13), pick(UNKNOWN, 0.6, 0.1, seed=13)]
    result = margins.summarise(picks)
    assert result["seeds"] == [13, 41]
    assert result["outcomes"][RIGHT]["count"] == 2
    assert result["outcomes"][WRONG] == {"count": 0}
    assert result["coverage"]["overall"]["cleared"] == 2
    assert set(result["coverage_by_seed"]) == {"13", "41"}
    text = margins.report(result)
    assert "Safe pair" in text and "| 41 |" in text and "| wrong | 0 |" in text

    unsafe = margins.summarise([pick(RIGHT, 0.5, 0.4), pick(WRONG, 0.99, 0.0)])
    assert unsafe["thresholds"] is None and "coverage" not in unsafe
    assert "No (similarity, margin) pair" in margins.report(unsafe)


# collect, with a stand-in model and index


def test_collect_prepares_each_view_like_a_scan_and_reads_the_nearest_artworks(monkeypatch, tmp_path):
    from artlens_ai.settings import Settings

    settings = Settings(data_dir=tmp_path)
    views = {41: [("met:1", "full", b"a"), ("met:1", "zoomed", b"b")]}
    unknowns = {41: [("none:aic:5", "full", b"c")]}
    nearest = {
        b"a": [("met:1", 0.9), ("met:2", 0.5)],
        b"b": [("met:2", 0.6), ("met:1", 0.58)],
        b"c": [("met:3", 0.7), ("met:2", 0.2)],
    }
    asked = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, _sql):
            return [("met:1",), ("met:2",), ("met:3",)]

    monkeypatch.setattr(margins.embedding, "available", lambda _s: True)
    monkeypatch.setattr(margins.index, "qdrant", lambda _s: "client")
    monkeypatch.setattr(margins.duplicates, "load_links", lambda _s: ({}, {}))
    monkeypatch.setattr(margins, "connect", lambda _s: Connection())
    monkeypatch.setattr(margins.evaluation, "synthetic_queries", lambda _s, count, seed: views[seed][:count])
    monkeypatch.setattr(margins.evaluation, "unknown_queries", lambda _s, count, seed, held: unknowns[seed][:count])
    (tmp_path / "unknown").mkdir()
    (tmp_path / "unknown" / "aic-5.jpg").write_bytes(b"")
    monkeypatch.setattr(margins.evaluation, "unknown_dir", lambda _s: tmp_path / "unknown")
    monkeypatch.setattr(margins.search, "decode", lambda data: np.frombuffer(data, dtype=np.uint8))
    monkeypatch.setattr(margins.embedding, "embed", lambda _s, image: image)

    def search_embeddings(client, vector, limit):
        asked.append((client, limit))
        return nearest[vector.tobytes()]

    monkeypatch.setattr(margins.index, "search_embeddings", search_embeddings)
    picks = margins.collect(settings, [41], synthetic=2, unknown=1)
    assert [(p.view, p.outcome) for p in picks] == [("full", RIGHT), ("zoomed", WRONG), ("full", UNKNOWN)]
    assert asked == [("client", margins.NEIGHBOURS)] * 3


def test_collect_stops_without_the_model(monkeypatch, tmp_path):
    from artlens_ai.settings import Settings

    monkeypatch.setattr(margins.embedding, "available", lambda _s: False)
    with pytest.raises(SystemExit, match="ArtLens-1 is not loaded"):
        margins.collect(Settings(data_dir=tmp_path), [41], 1, 0)


def test_leaving_a_seed_out_shows_a_pair_that_only_holds_on_the_data_it_was_chosen_from():
    picks = [
        pick(RIGHT, 0.9, 0.4, seed=41),
        pick(RIGHT, 0.9, 0.4, seed=13),
        pick(UNKNOWN, 0.6, 0.1, seed=13),
        # Only seed 29 has this sure-looking unknown: a pair chosen without it lets it through.
        pick(RIGHT, 0.95, 0.5, seed=29),
        pick(UNKNOWN, 0.92, 0.40, seed=29),  # similarity 0.92, margin 0.52
    ]
    checks = margins.cross_check(picks)
    assert checks["29"]["leaks"] == [{"outcome": UNKNOWN, "view": "full", "similarity": 0.92, "margin": 0.52}]
    assert checks["41"]["leaks"] == [] and checks["13"]["leaks"] == []
    assert checks["29"]["coverage"] == {"known": 1, "cleared": 1, "share": 1.0}
    text = margins.report(margins.summarise(picks))
    assert "Leave one seed out" in text and "| 29 |" in text


def test_a_seed_with_no_safe_pair_from_the_others_is_reported_as_none():
    picks = [pick(WRONG, 0.9, 0.3, seed=41), pick(RIGHT, 0.5, 0.1, seed=13), pick(WRONG, 0.95, 0.4, seed=29)]
    checks = margins.cross_check(picks)
    assert checks["13"] == {"thresholds": None}


def test_the_report_marks_a_left_out_seed_without_a_safe_pair():
    result = margins.summarise([pick(RIGHT, 0.9, 0.3, seed=41), pick(RIGHT, 0.9, 0.3, seed=13)])
    result["cross_check"]["13"] = {"thresholds": None}
    assert "| 13 | none | – | – |" in margins.report(result)


def test_each_seed_draws_unknown_paintings_no_earlier_seed_used(monkeypatch, tmp_path):
    from artlens_ai.settings import Settings

    folder = tmp_path / "unknown"
    folder.mkdir()
    for number in range(5):
        (folder / f"aic-{number}.jpg").write_bytes(b"")
    drawn_by_seed = {}

    def unknown_queries(_s, count, seed, held):
        free = sorted(f"aic:{n}" for n in range(5) if f"aic:{n}" not in held)
        drawn_by_seed[seed] = free[:count]
        return [(f"none:{artwork_id}", "full", b"x") for artwork_id in free[:count]]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, _sql):
            return [("met:1",)]

    monkeypatch.setattr(margins.embedding, "available", lambda _s: True)
    monkeypatch.setattr(margins.index, "qdrant", lambda _s: None)
    monkeypatch.setattr(margins.duplicates, "load_links", lambda _s: ({}, {}))
    monkeypatch.setattr(margins, "connect", lambda _s: Connection())
    monkeypatch.setattr(margins.evaluation, "unknown_dir", lambda _s: folder)
    monkeypatch.setattr(margins.evaluation, "synthetic_queries", lambda _s, count, seed: [])
    monkeypatch.setattr(margins.evaluation, "unknown_queries", unknown_queries)
    monkeypatch.setattr(margins.search, "decode", lambda data: data)
    monkeypatch.setattr(margins.embedding, "embed", lambda _s, image: image)
    monkeypatch.setattr(margins.index, "search_embeddings", lambda *_: [("met:1", 0.5), ("met:2", 0.1)])
    picks = margins.collect(Settings(data_dir=tmp_path), [41, 13, 29], synthetic=0, unknown=2)
    assert drawn_by_seed == {41: ["aic:0", "aic:1"], 13: ["aic:2", "aic:3"], 29: ["aic:4"]}
    assert len({pick.expected for pick in picks}) == len(picks) == 5


def test_a_fresh_check_counts_leaks_and_gives_a_bound_only_when_none_leak():
    fresh = [
        pick(RIGHT, 0.9, 0.5, seed=53),
        pick(RIGHT, 0.7, 0.6, seed=53),
        pick(WRONG, 0.75, 0.6, seed=53),
        pick(UNKNOWN, 0.6, 0.5, seed=53),
    ]
    safe, loose = margins.validate(fresh, [{"similarity": 0.8, "margin": 0.15}, {"similarity": 0.7, "margin": 0.1}])
    assert safe["leaks"] == [] and safe["wrong_or_unknown_tested"] == 2 and safe["bound"] == 1.5
    assert safe["coverage"]["overall"] == {"known": 3, "cleared": 1, "share": 0.333}
    assert [leak["outcome"] for leak in loose["leaks"]] == [WRONG] and loose["bound"] is None
    text = margins.validation_report([safe, loose], [53])
    assert "Fresh check on seed(s) 53" in text
    assert "| 0.8 / 0.15 | 0 of 2 | 1 / 3 | < 150.0% |" in text
    assert "| 0.7 / 0.1 | 1 of 2 | 3 / 3 | – |" in text  # the leaked wrong pick is counted as cleared too
    assert "- 0.8 / 0.15 by view: full 1/3" in text


@pytest.mark.parametrize(
    "argv",
    [["--seeds", "41", "13", "--validate", "13"], ["--seeds", "41", "41"], ["--validate", "53", "53"]],
)
def test_a_seed_used_twice_or_in_both_tuning_and_the_fresh_check_is_refused(monkeypatch, argv):
    monkeypatch.setattr("sys.argv", ["margins", *argv])
    monkeypatch.setattr(margins, "collect", lambda *_: pytest.fail("measured overlapping seeds"))
    with pytest.raises(SystemExit) as exited:
        margins.main()
    assert exited.value.code == 2


def test_a_seed_or_view_with_no_known_views_reports_a_dash_instead_of_crashing():
    assert margins.percent(None) == "–"
    assert margins.percent(0.705) == "70%"
    picks = [
        Pick(41, "met:1", "full", "met:1", 0.95, 0.3, RIGHT),
        Pick(13, "none:x", "zoomed", "met:9", 0.4, 0.38, UNKNOWN),
    ]
    text = margins.report(margins.summarise(picks))
    assert "| 13 | 0 / 0 (–) |" in text


def test_a_part_is_right_for_its_whole_and_is_not_its_rival():
    nearest = [("aic:part", 0.9), ("aic:whole", 0.88), ("met:2", 0.5)]
    found = margins.read_pick(41, "aic:whole", "full", nearest, {}, {"aic:part": "aic:whole"})
    assert found.outcome == margins.RIGHT and found.rival == 0.5
