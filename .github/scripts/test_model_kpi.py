import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import kpi_report as kpi
import model_kpi as models
import pytest
from test_kpi_report import REAL_SETTINGS, _raw, _repo

NOW = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)
LOG = (
    '{"data":"2026-12-21 05:18:56,489 epoch 1: InfoNCE 0.244, TCM off, 306 steps, 2771 s\\n"}\n'
    ',{"data":"2026-12-21 06:06:36,446 epoch 2: InfoNCE 0.156, TCM 0.012, 306 steps, 1981 s\\n"}\n'
)


def _eval(
    path: Path, outcomes: list[str], unknown: tuple[str, ...] = ("correct_refusal",), ai: bool = True, **totals
) -> Path:
    """A saved evaluation: one known photo per outcome, zoomed and full in turn, then unknown ones."""
    queries = [
        {"expected": f"met:{i}", "view": ("zoomed", "full")[i % 2], "outcome": outcome, "ms": 100.0 + i}
        for i, outcome in enumerate(outcomes)
    ] + [
        {"expected": f"none:new:{i}", "view": "full", "outcome": outcome, "ms": 50.0}
        for i, outcome in enumerate(unknown)
    ]
    # The first photo is answered by the quick check, the rest by the full search.
    queries[0]["route"] = "artlens_fast" if ai else "words"
    queries[1]["route"] = "words+artlens" if ai else "words"
    right = sum(o in ("hit", "candidate") for o in outcomes)
    wrong_unknown = sum(o == "false_match" for o in unknown)
    saved = {
        "generated_at": "2026-12-22T08:43:50+00:00",
        "totals": {
            "recall_1": round(right / len(outcomes), 3),
            "unknown_queries": len(unknown),
            "false_matches": sum(o == "false_match" for o in outcomes) + wrong_unknown,
            "false_matches_unknown": wrong_unknown,
            "p50_ms": 101.0,
            "p95_ms": 900.0,
        }
        | totals,
        "stages": {"embed" if ai else "words": {"runs": len(queries), "p50_ms": 31.6, "p95_ms": 47.6, "mean_ms": 33.4}},
        "queries": queries,
    }
    path.write_text(json.dumps(saved))
    return path


HELD = {"met:0", "met:3"}


def _run(folder: Path, log: str = LOG) -> Path:
    (folder / "out").mkdir(parents=True)
    (folder / "out" / "run.txt").write_text(
        "commit abc\nbase dinov3-vits16 114c\noptions --epochs 6 --amp\n\nnumpy==1\n"
    )
    (folder / "train.log").write_text(log)
    return folder


def _add(tmp_path: Path, name: str, outcomes: list[str] | None = None, *extra: str) -> int:
    onnx = tmp_path / "m.onnx"
    onnx.write_bytes(name.encode())
    args = [name, "--label", name.title(), "--model", str(onnx), *extra]
    if outcomes is not None:
        held = tmp_path / "holdout.json"
        held.write_text(json.dumps({"seed": 41, "held_out": sorted(HELD)}))
        args += ["--eval", str(_eval(tmp_path / f"{name}.eval", outcomes)), "--holdout", str(held)]
    return models.main(args, tmp_path / "models")


def _rows(tmp_path: Path) -> list[dict]:
    return models.payload(models.load(tmp_path / "models"))


def test_recognised_counts_firm_matches_and_the_right_artwork_offered_as_a_question(tmp_path):
    result = models.evaluation(_eval(tmp_path / "e", ["hit", "candidate", "missed", "false_match"]), HELD)
    assert (result["photos"], result["right"], result["sure"], result["wrong"]) == (4, 2, 1, 1)
    assert result["views"] == {"full": {"photos": 2, "right": 1}, "zoomed": {"photos": 2, "right": 1}}
    assert (result["hits"], result["unseen"]) == ("1100", "1001")


def test_an_evaluation_that_disagrees_with_its_own_recall_is_refused(tmp_path):
    with pytest.raises(models.ModelError, match="doesn't match its recall"):
        models.evaluation(_eval(tmp_path / "e", ["hit", "missed"], recall_1=0.9), HELD)


def test_failed_photos_and_counts_that_do_not_add_up_are_refused(tmp_path):
    with pytest.raises(models.ModelError, match="failed with an error"):
        models.evaluation(_eval(tmp_path / "e", ["hit", "error"]), HELD)
    with pytest.raises(models.ModelError, match="don't add up"):
        models.evaluation(_eval(tmp_path / "e", ["hit"], unknown_queries=5), HELD)


def test_wrong_answers_on_known_and_unknown_artworks_are_counted_apart(tmp_path):
    result = models.evaluation(_eval(tmp_path / "e", ["hit", "false_match"], unknown=("false_match",)), HELD)
    assert (result["photos"], result["wrong"], result["unknown_wrong"]) == (2, 2, 1)


def test_training_settings_and_rounds_come_from_the_run(tmp_path):
    trained = models.training(_run(tmp_path / "run"))
    assert (trained["base"], trained["options"]) == ("dinov3-vits16", "--epochs 6 --amp")
    assert trained["rounds"] == [
        {"round": 1, "at": "2026-12-21T05:18:56Z", "loss": 0.244, "steps": 306, "seconds": 2771},
        {"round": 2, "at": "2026-12-21T06:06:36Z", "loss": 0.156, "steps": 306, "seconds": 1981},
    ]


def test_a_run_with_no_finished_round_or_no_log_is_refused(tmp_path):
    with pytest.raises(models.ModelError, match="no finished"):
        models.training(_run(tmp_path / "a", "nothing yet"))
    with pytest.raises(models.ModelError, match="exactly one"):
        models.training(tmp_path)


@pytest.mark.parametrize(
    ("gained", "lost", "expected"), [(0, 0, 1.0), (2, 2, 1.0), (5, 0, 0.0625), (10, 4, 0.1796), (6, 0, 0.03125)]
)
def test_chance_is_the_exact_two_sided_test(gained, lost, expected):
    assert models.chance(gained, lost) == pytest.approx(expected, abs=1e-4)


def test_a_difference_is_called_only_when_luck_does_not_explain_it(tmp_path):
    _add(tmp_path, "now", ["missed"] * 6 + ["hit"] * 6, "--in-use")
    _add(tmp_path, "up", ["hit"] * 12)
    _add(tmp_path, "level", ["hit"] * 5 + ["missed"] + ["hit"] * 6)
    _add(tmp_path, "down", ["missed"] * 12)
    changes = {row["name"]: row["against_current"] for row in _rows(tmp_path)}
    assert changes["now"] is None
    assert changes["up"] == {
        "gained": 6, "lost": 0, "unseen_gained": 2, "unseen_lost": 0, "chance": 0.031, "verdict": "better",
    }  # fmt: skip
    assert changes["level"]["verdict"] == "same"
    assert (changes["down"]["lost"], changes["down"]["verdict"]) == (6, "worse")


def test_models_tested_on_other_photos_are_not_compared(tmp_path):
    _add(tmp_path, "now", ["hit", "hit"], "--in-use")
    _add(tmp_path, "other", ["hit", "hit", "hit"])
    assert _rows(tmp_path)[1]["against_current"] is None
    assert "tested on other photos" in "\n".join(models.table(_rows(tmp_path)))


def test_scan_times_show_only_when_every_tested_model_shares_a_session(tmp_path):
    _add(tmp_path, "a", ["hit"])
    _add(tmp_path, "b", ["hit"])
    _add(tmp_path, "training-only")
    folder, timed = tmp_path / "models", str(_eval(tmp_path / "t", ["hit", "hit"]))
    assert models.main(["a", "--timing", timed, "--session", "quiet-1"], folder) == 0
    assert [row["timing"] for row in _rows(tmp_path)] == [None] * 3
    models.main(["b", "--timing", timed, "--session", "quiet-2"], folder)
    assert [row["timing"] for row in _rows(tmp_path)] == [None] * 3
    models.main(["b", "--timing", timed, "--session", "quiet-1"], folder)
    first, second, third = _rows(tmp_path)
    assert first["timing"] == second["timing"]
    assert first["timing"]["p50_ms"] == 101.0
    assert (first["timing"]["mean_ms"], first["timing"]["photos"], first["timing"]["quick"]) == (83.7, 3, 1)
    assert first["timing"]["steps"] == {"embed": 31.6}
    assert first["timing"]["views"] == {"full": 75.5, "zoomed": 100.0}
    assert third["timing"] is None


def _timed(tmp_path, outcomes=("hit", "missed")):
    for name in ("now", "next"):
        _add(tmp_path, name, ["hit", "missed"], *(["--in-use"] if name == "now" else []))
        saved = _eval(tmp_path / f"{name}.t", list(outcomes))
        models.main([name, "--timing", str(saved), "--session", "quiet"], tmp_path / "models")
    return _rows(tmp_path)


def test_average_times_cover_the_answer_the_photo_type_and_the_step(tmp_path):
    average = _timed(tmp_path)[0]["timing"]["average"]
    # 100 ms recognised; 101 ms missed and 50 ms for an artwork that isn't in the catalogue.
    assert (average["right"], average["other"]) == (100.0, 75.5)
    assert average["views"] == {"full": 75.5, "zoomed": 100.0}
    assert average["steps"] == {"embed": 33.4}


def test_an_untested_entry_never_shows_times_of_another_session(tmp_path):
    _timed(tmp_path)
    _add(tmp_path, "early")
    timed = str(_eval(tmp_path / "e.t", ["hit", "missed"]))
    assert models.main(["early", "--timing", timed, "--session", "other"], tmp_path / "models") == 0
    assert [bool(row["timing"]) for row in _rows(tmp_path)] == [True, False, True]


def test_times_saved_by_an_older_version_count_as_not_timed(tmp_path):
    _timed(tmp_path)
    path = tmp_path / "models" / "next.json"
    old = json.loads(path.read_text())
    del old["timing"]["average"]
    path.write_text(json.dumps(old))
    assert [row["timing"] for row in _rows(tmp_path)] == [None, None]


def test_the_averages_say_which_photos_they_cover(tmp_path):
    text = "\n".join(models.averages(_timed(tmp_path), "x.svg", steps=True))
    assert "a separate run of 3 photos, 1 of them of artworks that are not in ArtLens" in text
    assert "compare the whole scans, not one step" in text


def test_the_average_tables_are_in_seconds(tmp_path):
    rows = _timed(tmp_path)
    head, _, first, second = models.average_table(rows)
    assert head == "| Average time per scan | All photos | Recognised | Not recognised | Full | Zoomed |"
    assert first == "| Now | 0.08 s | 0.10 s | 0.08 s | 0.08 s | 0.10 s |"
    assert second.startswith("| Next |")
    assert models.step_table(rows)[-3] == "| AI model | 0.033 s | 0.033 s |"
    rows[1]["timing"]["average"] |= {"right": None, "steps": {"new": 5.0}}
    assert "| Next | 0.08 s | — |" in models.average_table(rows)[-1]
    assert models.step_table(rows)[-4:-2] == ["| AI model | 0.033 s | — |", "| new | — | 0.005 s |"]


def test_steps_without_a_time_are_named_as_not_measured_yet(tmp_path):
    rows = _timed(tmp_path)
    known = dict.fromkeys(models.STEP_LABELS, 5.0)
    rows[0]["timing"]["average"]["steps"] = {k: v for k, v in known.items() if k not in ("artlens_crops", "wide")}
    assert models.step_table(rows)[-2:] == ["", "Not measured yet: AI zoom check, Wider search."]
    rows[1]["timing"]["average"]["steps"] = known  # one model is enough
    assert not any("Not measured yet" in line for line in models.step_table(rows))


def test_the_average_chart_is_valid_and_missing_until_there_are_times(tmp_path):
    chart = models.average_chart(_timed(tmp_path))
    ET.fromstring(chart)  # noqa: S314 - our own output
    assert "Average scan time of each model. Now: 0.08 s; Next: 0.08 s" in chart
    assert ">0.10</text>" in chart
    untimed = [row | {"timing": None} for row in _rows(tmp_path)]
    assert models.average_chart(untimed) is None
    assert models.averages(untimed, "x.svg", steps=True) == []


def test_the_step_names_match_the_website():
    script = (models.ROOT / "website" / "averages.js").read_text()
    stages = re.search(r"^STAGES = \((.*?)^\)", (models.ROOT / "ai/artlens_ai/eval.py").read_text(), re.M | re.S)
    assert list(models.STEP_LABELS) == re.findall(r'"(\w+)"', stages[1])
    for name, label in models.STEP_LABELS.items():
        assert f"{name}: '{label}'" in script


def test_times_from_different_photos_are_never_compared(tmp_path):
    _add(tmp_path, "a", ["hit"])
    _add(tmp_path, "b", ["hit"])
    for name, photos in (("a", 2), ("b", 3)):
        timed = _eval(tmp_path / f"t{name}", ["hit"] * photos)
        models.main([name, "--timing", str(timed), "--session", "quiet-1"], tmp_path / "models")
    assert [row["timing"] for row in _rows(tmp_path)] == [None, None]


def test_putting_a_new_model_in_use_retires_the_old_one(tmp_path):
    _add(tmp_path, "old", ["hit"], "--in-use")
    _add(tmp_path, "new", ["hit"], "--in-use")
    assert [(row["name"], row["in_use"]) for row in _rows(tmp_path)] == [("new", True), ("old", False)]


def test_a_retrained_model_does_not_keep_the_old_results(tmp_path):
    _add(tmp_path, "a", ["hit"], "--run", str(_run(tmp_path / "run")))
    (tmp_path / "m2.onnx").write_bytes(b"retrained")
    assert models.main(["a", "--model", str(tmp_path / "m2.onnx")], tmp_path / "models") == 0
    row = _rows(tmp_path)[0]
    assert (row["evaluation"], row["training"]["rounds"]) == (None, [])


def test_an_evaluation_needs_the_held_out_list(tmp_path):
    with pytest.raises(SystemExit):
        models.main(["a", "--eval", "x"], tmp_path)


def test_timing_needs_a_session(tmp_path):
    with pytest.raises(SystemExit):
        models.main(["a", "--timing", "x"], tmp_path)


def test_updating_one_part_keeps_the_rest(tmp_path):
    _add(tmp_path, "a", ["hit"], "--run", str(_run(tmp_path / "run")))
    assert models.main(["a", "--label", "New name"], tmp_path / "models") == 0
    row = _rows(tmp_path)[0]
    assert row["label"] == "New name"
    assert row["evaluation"]["right"] == 1
    assert len(row["training"]["rounds"]) == 2


@pytest.mark.parametrize(
    "args", [["../x"], ["new"], ["new", "--label", "<b>x</b>"], ["new", "--label", "ok"], ["new", "--run", "missing"]]
)
def test_bad_input_writes_nothing(tmp_path, capsys, args):
    assert models.main(args, tmp_path / "models") == 1
    assert args[0] in capsys.readouterr().err
    assert not (tmp_path / "models").exists()


def test_hand_edited_files_are_checked(tmp_path):
    good = {"name": "a", "label": "A", "size_bytes": 1, "in_use": True}
    (tmp_path / "a.json").write_text(json.dumps(good | {"label": "a|b"}))
    with pytest.raises(models.ModelError, match="plain text"):
        models.load(tmp_path)
    (tmp_path / "a.json").write_text(json.dumps(good | {"name": "b"}))
    with pytest.raises(models.ModelError, match="match the file name"):
        models.load(tmp_path)
    (tmp_path / "a.json").write_text(json.dumps(good))
    (tmp_path / "b.json").write_text(json.dumps(good | {"name": "b"}))
    with pytest.raises(models.ModelError, match="only one"):
        models.load(tmp_path)


def test_the_chart_is_valid_starts_at_zero_and_never_reuses_a_colour(tmp_path):
    _add(tmp_path, "now", ["hit"] * 4, "--in-use")
    for i in range(5):
        _add(tmp_path, f"m{i}", ["missed", "hit"] * 2)
    chart = models.missed_chart(_rows(tmp_path))
    ET.fromstring(chart)  # noqa: S314 - our own output
    assert ">M4<" in chart
    assert ">M0<" not in chart  # only the current model and the newest four
    assert all(chart.count(f'rx="2" fill="{color}"') == 1 for color in models.COLORS)
    assert ">0</text>" in chart
    assert models.missed_chart([]) is None


def test_a_long_legend_goes_on_below_inside_the_picture(tmp_path):
    rows = []
    for i in range(5):
        _add(tmp_path, f"a-model-with-a-long-name-{i}", ["hit", "missed"], *(["--in-use"] if i == 0 else []))
    rows = _rows(tmp_path)
    chart = ET.fromstring(models.missed_chart(rows))  # noqa: S314 - our own output
    keys = [rect for rect in chart.iter() if rect.get("rx") == "2"]
    assert len(keys) == 5
    assert len({key.get("y") for key in keys}) == 2
    assert all(float(key.get("x")) + 15 + 7 * len(rows[0]["label"]) <= 720 for key in keys)


def _no_model(tmp_path, *extra):
    held = tmp_path / "holdout.json"
    held.write_text(json.dumps({"held_out": sorted(HELD)}))
    saved = str(_eval(tmp_path / "plain.eval", ["hit", "missed", "missed", "hit"], ai=False))
    args = ["plain", "--label", "No AI", "--no-model", "--eval", saved, "--holdout", str(held), *extra]
    return models.main(args, tmp_path / "models")


def test_artlens_without_a_model_is_compared_like_the_others(tmp_path):
    _add(tmp_path, "now", ["hit"] * 4, "--in-use")
    assert _no_model(tmp_path) == 0
    now, plain = _rows(tmp_path)
    assert (now["no_model"], plain["no_model"], plain["size_bytes"]) == (False, True, 0)
    assert (plain["against_current"]["gained"], plain["against_current"]["lost"]) == (0, 2)
    line = models.table([now, plain])[-1]
    assert line.startswith("| No AI | 50.0% |")
    assert "| no model |" in line
    assert "MB" not in line


def test_a_run_with_the_ai_on_is_never_shown_as_the_entry_without_it(tmp_path, capsys):
    assert _no_model(tmp_path) == 0
    with_ai = str(_eval(tmp_path / "ai", ["hit"]))
    assert models.main(["plain", "--timing", with_ai, "--session", "q"], tmp_path / "models") == 1
    assert "the AI model was on" in capsys.readouterr().err
    # The other way round: the model never loaded, so the plain search answered.
    _add(tmp_path, "real", ["hit"])
    without = str(_eval(tmp_path / "plain", ["hit"], ai=False))
    assert models.main(["real", "--timing", without, "--session", "q"], tmp_path / "models") == 1
    assert "answered on 0 of 2 photos" in capsys.readouterr().err


@pytest.mark.parametrize(("route", "code"), [("words", 1), ("words+light", 1), ("words+wide", 0), ("phash", 0)])
def test_a_model_that_failed_on_a_photo_is_refused(tmp_path, route, code):
    _add(tmp_path, "real", ["hit"])
    path = _eval(tmp_path / "t", ["hit", "hit"])
    saved = json.loads(path.read_text())
    saved["queries"][1]["route"] = route  # its "embed" step ran and was timed, then failed
    path.write_text(json.dumps(saved))
    assert models.main(["real", "--timing", str(path), "--session", "q"], tmp_path / "models") == code


def test_the_entry_without_a_model_never_mixes_with_a_real_one(tmp_path, capsys):
    _no_model(tmp_path)
    onnx = tmp_path / "x.onnx"
    onnx.write_bytes(b"x")
    assert models.main(["plain", "--model", str(onnx)], tmp_path / "models") == 1
    _add(tmp_path, "real", ["hit"] * 4)
    assert models.main(["real", "--no-model"], tmp_path / "models") == 1
    assert "already belongs" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        _no_model(tmp_path, "--in-use")


def test_the_report_the_readme_and_the_website_get_the_comparison(tmp_path):
    root = _repo(tmp_path / "repo") if (tmp_path / "repo").mkdir() is None else None
    _add(tmp_path, "now", ["hit", "missed"], "--in-use")
    _add(tmp_path, "next", None, "--run", str(_run(tmp_path / "run")))
    (tmp_path / "models").rename(root / "docs" / "kpi" / "models")
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)
    report, readme = files[root / "docs" / "kpi" / "README.md"], files[root / "README.md"]
    assert "| Now | 50.0% |" in report
    assert "0.244 → 0.156" in report
    assert "being tested" in readme
    assert "Average recognition time" not in report + readme  # nothing timed yet
    assert root / "docs" / "kpi" / "model-times.svg" not in files
    assert "https://image-regonization.vercel.app/models" in readme
    assert root / "docs" / "kpi" / "models.svg" in files
    shown = json.loads(files[root / "website" / "data" / "kpi.json"])["models"]
    assert [m["name"] for m in shown] == ["now", "next"]


def test_the_report_and_the_readme_get_the_average_times(tmp_path):
    (tmp_path / "repo").mkdir()
    root = _repo(tmp_path / "repo")
    _timed(tmp_path)
    (tmp_path / "models").rename(root / "docs" / "kpi" / "models")
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)
    report, readme = files[root / "docs" / "kpi" / "README.md"], files[root / "README.md"]
    for page, picture in ((report, "(model-times.svg)"), (readme, "(docs/kpi/model-times.svg)")):
        assert "| Now | 0.08 s | 0.10 s |" in page
        assert picture in page
    assert "| AI model | 0.033 s |" in report
    assert "| AI model |" not in readme
    assert root / "docs" / "kpi" / "model-times.svg" in files


def test_without_models_the_report_has_no_empty_section(tmp_path):
    files = kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), _repo(tmp_path), NOW)
    assert "Models under test" not in files[tmp_path / "docs" / "kpi" / "README.md"]
    assert "Models under test" not in files[tmp_path / "README.md"]
    assert tmp_path / "docs" / "kpi" / "models.svg" not in files


def test_a_broken_model_file_stops_the_report_with_a_clear_message(tmp_path):
    root = _repo(tmp_path)
    (root / "docs" / "kpi" / "models").mkdir()
    (root / "docs" / "kpi" / "models" / "x.json").write_text("{broken")
    with pytest.raises(kpi.SettingsError, match="docs/kpi/models"):
        kpi.build(kpi.load_settings(REAL_SETTINGS), _raw(), root, NOW)


def test_the_real_files_load_and_publish_no_per_photo_results():
    rows = models.payload(models.load(models.MODELS_DIR))
    assert [row["in_use"] for row in rows].count(True) == 1
    text = json.dumps(rows)
    assert not re.search(r"photo_set|hits|sha256|[01]{50}|met:|aic:|/", text)


# ---------- the dashboard, before the merge (#434) ----------


def test_a_new_evaluation_is_sent_as_counts_and_a_verdict(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(models.ROOT / "ai"))
    from artlens_ai import send_result

    sent = []
    monkeypatch.setattr(send_result, "send", lambda build: sent.append(build()))
    assert _add(tmp_path, "current", ["hit", "hit", "missed", "hit"], "--in-use") == 0
    assert _add(tmp_path, "next", ["hit", "hit", "candidate", "hit"]) == 0
    assert _add(tmp_path, "waiting") == 0  # no evaluation yet, nothing to send
    assert [(body["name"], body["verdict"]) for body in sent] == [("current", None), ("next", "same")]
    evaluated = {row["name"]: row["evaluation"] for row in _rows(tmp_path)}
    assert sent[1] == {
        "kind": "model",
        "name": "next",
        "at": evaluated["next"]["at"],
        "photos": 4,
        "right": 4,
        "sure": 3,
        "wrong": 0,
        "unknown_photos": 1,
        "unknown_wrong": 0,
        "unseen_photos": 2,
        "unseen_right": 2,
        "verdict": "same",
        "baseline_at": evaluated["current"]["at"],
    }
    assert sent[0]["baseline_at"] is None  # the model in use is compared with nothing


def test_the_real_models_results_are_ones_the_api_accepts():
    results = pytest.importorskip("artlens_api.results")
    rows = models.payload(models.load(models.MODELS_DIR))
    names = [row["name"] for row in rows if row["evaluation"] and row["name"] in results.MODELS]
    assert names
    for name in names:
        sent = models.dashboard_result(rows, name)
        assert results.ModelResult(**sent).model_dump() == sent


def test_a_server_that_cannot_be_reached_never_fails_the_script(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ARTLENS_RESULTS_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("ARTLENS_RESULTS_KEY", "k" * 43)
    assert _add(tmp_path, "next", ["hit", "missed"]) == 0
    out = capsys.readouterr()
    assert "next.json written" in out.out and "result not sent: URLError" in out.out
    assert "k" * 43 not in out.out + out.err


@pytest.fixture(scope="module")
def terminal_that_sends():
    """Both settings exported before the tests start, as in the terminal of a real test run."""
    with pytest.MonkeyPatch.context() as terminal:
        terminal.setenv("ARTLENS_RESULTS_URL", "http://127.0.0.1:1")
        terminal.setenv("ARTLENS_RESULTS_KEY", "k" * 43)
        yield


def test_a_test_never_sends_even_from_a_terminal_that_does(terminal_that_sends, tmp_path, capsys):
    """Fails without the fixture in conftest.py."""
    assert _add(tmp_path, "next", ["hit", "missed"]) == 0
    assert "result not sent" not in capsys.readouterr().out
