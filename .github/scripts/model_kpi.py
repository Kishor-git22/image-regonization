"""Compare the ArtLens-1 models under test (#429): one file per model in docs/kpi/models/.

    python .github/scripts/model_kpi.py dinov3-strong --label "DINOv3 strong" \\
        --model data/kaggle/runs/dinov3-strong/dinov3-strong/artlens-1.onnx \\
        --run data/kaggle/runs/dinov3-strong \\
        --eval data/eval/20261222-120000-synthetic-1400-unknown-200.json \\
        --holdout data/kaggle/artlens-train/holdout.json

Run it on the machine that holds the model and the saved evaluation, then commit the JSON file.
ArtLens without any model (visual words and SIFT only) is one of the entries: `--no-model` instead of
`--model`, with an evaluation made while ArtLens-1 was switched off.

kpi_report.py reads those files for the README, docs/kpi/README.md and website/data/kpi.json.
A later run for the same model updates only the parts it is given.

With the address and the key of the dashboard in the environment, a new evaluation is also sent there
at once, marked as not merged yet (#434, see artlens_ai/send_result.py).

Scan times depend on how busy the machine was, so they are kept only with `--session`, the name of
one timing session, and are shown only when every tested model was timed in that same session.
"""

import argparse
import hashlib
import html
import json
import math
import re
import statistics
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "docs" / "kpi" / "models"
VIEWS = ("full", "angled", "screen", "cluttered", "partial", "oldcam", "zoomed")
VIEW_LABELS = {
    "full": "Full", "angled": "Angled", "screen": "Screen", "cluttered": "Cluttered",
    "partial": "Partial", "oldcam": "Old camera", "zoomed": "Zoomed",
}  # fmt: skip
# The same names as on the models page (website/averages.js).
STEP_LABELS = {
    "decode": "Open photo", "embed": "AI model", "fast": "Quick check", "fingerprint": "Find details",
    "phash": "Exact copy check", "words": "Shortlist", "artlens_crops": "AI zoom check",
    "load": "Load candidates", "prefilter": "Narrow down",
    "verify": "Compare shapes", "crops": "Zoomed search", "wide": "Wider search", "light": "Retry, better light",
    "lowres": "Retry, low detail",
    "steep": "Retry, steep angle",
}  # fmt: skip
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
TEXT = re.compile(r"[\w .,:()+-]{1,80}")
EPOCH = re.compile(
    r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d),\d+ epoch (\d+): InfoNCE ([\d.]+), TCM [^,]+, (\d+) steps, (\d+) s"
)
# Recognised, as in the KPIs: a firm right match, or the right artwork offered as "is it this one?".
RIGHT = ("hit", "candidate")
TIMES = ("p50_ms", "p95_ms", "mean_ms", "photos", "unknown", "quick", "views", "steps", "average")
AI_ROUTE = re.compile("artlens|wide")
CHANCE = 0.05  # a difference at least this likely by luck alone is not called real
# Checked for colour-blind readers against white; a model keeps its colour on every chart.
COLORS = ("#8a4b16", "#2a78d6", "#0f8f62", "#7c3aed", "#be185d")


class ModelError(ValueError):
    """A model file, evaluation or training log that can't be used as it is."""


# ---------- reading the evidence ----------


def training(run: Path) -> dict:
    """Settings and one row per training round, from a Kaggle run's run.txt and log."""
    notes = sorted(run.glob("*/run.txt"))
    logs = sorted(run.glob("*.log"))
    if len(notes) != 1 or len(logs) != 1:
        raise ModelError(f"{run} needs exactly one */run.txt and one *.log")
    head = dict(line.partition(" ")[::2] for line in notes[0].read_text().splitlines()[:3])
    rounds = {}
    for day, clock, epoch, loss, steps, seconds in EPOCH.findall(logs[0].read_text(errors="replace")):
        rounds[int(epoch)] = {
            "round": int(epoch),
            "at": f"{day}T{clock}Z",  # Kaggle's clock is UTC
            "loss": float(loss),
            "steps": int(steps),
            "seconds": int(seconds),
        }
    if not rounds:
        raise ModelError(f"{logs[0]} has no finished training round")
    base = head.get("base", "").split()
    return {
        "base": base[0] if base else "",
        "options": head.get("options", "").strip(),
        "rounds": [rounds[n] for n in sorted(rounds)],
    }


def _is_known(query: dict) -> bool:
    """False for an artwork that isn't in the catalogue: "none:<its museum id>", as artlens_ai.eval saves it."""
    return query["expected"] != "none" and not query["expected"].startswith("none:")


def _photo_set(known: list[dict]) -> str:
    """One fingerprint for the same photos in the same order, so two runs can be compared photo by
    photo without publishing which artworks they were."""
    return hashlib.sha256("\n".join(f"{q['expected']} {q['view']}" for q in known).encode()).hexdigest()


def _saved(path: Path) -> tuple[dict, list[dict]]:
    """A saved evaluation and its photos of known artworks; refused when any photo failed."""
    saved = json.loads(path.read_text())
    if any(q["outcome"] == "error" for q in saved["queries"]):
        raise ModelError(f"{path.name} has photos that failed with an error; run it again")
    known = [q for q in saved["queries"] if _is_known(q)]
    if not known or len(known) != len(saved["queries"]) - saved["totals"]["unknown_queries"]:
        raise ModelError(f"{path.name}: the counts of known and unknown photos don't add up")
    return saved, known


def _check_ai(path: Path, no_model: bool) -> None:
    """Refuses a run made with the AI model on for the entry without one, and the other way round:
    a scan whose model can't load falls back to the plain search without a word."""
    saved = json.loads(path.read_text())
    ran = saved["stages"].get("embed", {}).get("runs", 0)
    if no_model and (ran or any("artlens" in (q.get("route") or "") for q in saved["queries"])):
        raise ModelError(f"{path.name}: the AI model was on in this run")
    # A model that starts and then fails leaves the plain route. "wide" is a second search without it, on purpose.
    plain = [r for q in saved["queries"] if (r := q.get("route") or "").startswith("words") and not AI_ROUTE.search(r)]
    if not no_model and (plain or ran < len(saved["queries"])):
        used = min(ran, len(saved["queries"]) - len(plain))
        raise ModelError(f"{path.name}: the AI model answered on {used} of {len(saved['queries'])} photos only")


def evaluation(path: Path, held_out: set[str]) -> dict:
    """Counts per photo type, and which photos were right, from a saved `artlens_ai.eval` run.

    `held_out` names the artworks kept out of training: only those photos show how a model does on
    art it never saw, so they are counted apart."""
    saved, known = _saved(path)
    totals = saved["totals"]
    views = {}
    for view in VIEWS:
        own = [q for q in known if q["view"] == view]
        if own:
            views[view] = {"photos": len(own), "right": sum(q["outcome"] in RIGHT for q in own)}
    right = sum(q["outcome"] in RIGHT for q in known)
    if abs(right / len(known) - totals["recall_1"]) > 0.001:
        raise ModelError(f"{path.name}: {right} of {len(known)} right doesn't match its recall {totals['recall_1']}")
    return {
        "date": saved["generated_at"][:10],
        "at": f"{saved['generated_at'][:19]}Z",
        "photos": len(known),
        "right": right,
        "sure": sum(q["outcome"] == "hit" for q in known),
        "wrong": totals["false_matches"],
        "unknown_photos": totals["unknown_queries"],
        "unknown_wrong": totals["false_matches_unknown"],
        "views": views,
        "photo_set": _photo_set(known),
        "hits": "".join("1" if q["outcome"] in RIGHT else "0" for q in known),
        "unseen": "".join("1" if q["expected"] in held_out else "0" for q in known),
    }


def timing(path: Path, session: str) -> dict:
    """Scan times of one evaluation run, tied to the session all models were timed in."""
    saved, known = _saved(path)
    views = {
        view: round(statistics.median(times), 1)
        for view in VIEWS
        if (times := [q["ms"] for q in saved["queries"] if q["view"] == view and "ms" in q])
    }
    timed = [q for q in saved["queries"] if "ms" in q]

    def mean(photos: list[dict]) -> float | None:
        return round(statistics.mean(q["ms"] for q in photos), 1) if photos else None

    def recognised(q: dict) -> bool:
        return _is_known(q) and q["outcome"] in RIGHT

    return {
        "session": session,
        "photo_set": _photo_set(known),
        "p50_ms": saved["totals"]["p50_ms"],
        "p95_ms": saved["totals"]["p95_ms"],
        "mean_ms": round(statistics.mean(q["ms"] for q in timed), 1),
        "photos": len(timed),
        "unknown": sum(not _is_known(q) for q in timed),
        # Answered by the quick check alone (search.py's fast path), which skips every slower step.
        "quick": sum(q.get("route") == "artlens_fast" for q in timed),
        "views": views,
        "steps": {name: stage["p50_ms"] for name, stage in saved["stages"].items()},
        "average": {
            "right": mean([q for q in timed if recognised(q)]),
            # No answer, a wrong one, or an artwork that isn't in the catalogue.
            "other": mean([q for q in timed if not recognised(q)]),
            "views": {v: mean([q for q in timed if q["view"] == v]) for v in views},
            "steps": {name: stage["mean_ms"] for name, stage in saved["stages"].items()},
        },
    }


def load(folder: Path) -> list[dict]:
    """Every model file, the one in use first, then in the order they were added."""
    models = []
    for path in sorted(folder.glob("*.json")):
        model = json.loads(path.read_text())
        if model.get("name") != path.stem or not NAME.fullmatch(path.stem):
            raise ModelError(f"{path.name}: the name inside must match the file name")
        if not TEXT.fullmatch(model.get("label", "")):
            raise ModelError(f"{path.name}: the label must be plain text")
        models.append(model)
    if sum(bool(m.get("in_use")) for m in models) > 1:
        raise ModelError("only one model can be in use")
    return sorted(models, key=lambda m: (not m.get("in_use"), m.get("added", ""), m["name"]))


# ---------- comparing ----------


def chance(gained: int, lost: int) -> float:
    """How likely a split at least this uneven is by luck alone (exact two-sided McNemar test)."""
    total = gained + lost
    tail = sum(math.comb(total, k) for k in range(min(gained, lost) + 1))
    return min(1.0, 2 * tail / 2**total)


def against(model: dict, base: dict | None) -> dict | None:
    """Photos gained and lost against `base`, or None when they weren't tested on the same photos."""
    ours, theirs = model.get("evaluation"), (base or {}).get("evaluation")
    if not ours or not theirs or model is base or ours["photo_set"] != theirs["photo_set"]:
        return None
    pairs = list(zip(theirs["hits"], ours["hits"], ours["unseen"], strict=True))
    gained, lost = (sum(p[:2] == way for p in pairs) for way in (("0", "1"), ("1", "0")))
    luck = chance(gained, lost)
    verdict = "same" if luck >= CHANCE else "better" if gained > lost else "worse"
    return {
        "gained": gained,
        "lost": lost,
        "unseen_gained": pairs.count(("0", "1", "1")),
        "unseen_lost": pairs.count(("1", "0", "1")),
        "chance": round(luck, 3),
        "verdict": verdict,
    }


def _unseen(result: dict) -> dict:
    """Photos of artworks kept out of training, and how many of those were right."""
    pairs = list(zip(result["unseen"], result["hits"], strict=True))
    return {"photos": sum(p[0] == "1" for p in pairs), "right": pairs.count(("1", "1"))}


def payload(models: list[dict]) -> list[dict]:
    """What the website may show: named fields only, never the per-photo results."""
    base = next((m for m in models if m.get("in_use")), None)
    tested = [m for m in models if m.get("evaluation")]
    # A timing without every figure comes from an older version of this script: not timed.
    usable = {m["name"]: t for m in tested if (t := m.get("timing")) and all(key in t for key in TIMES)}
    fair = (
        len(tested) > 1
        and len(usable) == len(tested)
        and len({(t["session"], t["photo_set"]) for t in usable.values()}) == 1
    )
    out = []
    for model in models:
        result, trained, times = model.get("evaluation"), model.get("training") or {}, usable.get(model["name"])
        out.append(
            {
                "name": model["name"],
                "label": model["label"],
                "in_use": bool(model.get("in_use")),
                "size_bytes": model["size_bytes"],
                "no_model": bool(model.get("no_model")),
                "training": {
                    "base": trained.get("base", ""),
                    "options": trained.get("options", ""),
                    "rounds": [
                        {k: r[k] for k in ("round", "at", "loss", "steps", "seconds")}
                        for r in trained.get("rounds", [])
                    ],
                },
                "evaluation": {
                    k: result[k]
                    for k in ("date", "at", "photos", "right", "sure", "wrong", "unknown_photos", "unknown_wrong")
                }
                | {"unseen": _unseen(result)}
                | {"views": {v: {k: result["views"][v][k] for k in ("photos", "right")} for v in result["views"]}}
                if result
                else None,
                "against_current": against(model, base),
                "timing": {k: times[k] for k in TIMES} if fair and times else None,
            }
        )
    return out


# ---------- the report ----------

VERDICTS = {"same": "no clear difference", "better": "better", "worse": "worse"}


def _verdict(row: dict) -> str:
    if row["in_use"]:
        return "in use"
    if not row["evaluation"]:
        return "being tested"
    change = row["against_current"]
    if not change:
        return "tested on other photos"
    return f"{VERDICTS[change['verdict']]} (+{change['gained']} / −{change['lost']} photos)"


def table(rows: list[dict]) -> list[str]:
    """One line per model. Labels are plain text (see load), so they can't break the table."""
    out = [
        (
            "| Model | Recognised | Never trained on | Partial | Old camera | Zoomed | Wrong matches "
            "| Scan time, p50 | Size | Against ArtLens Logic |"
        ),
        "|---|--:|--:|--:|--:|--:|--:|--:|--:|---|",
    ]
    for row in rows:
        result = row["evaluation"]
        shares = ["—"] * 5
        if result:
            views = result["views"]
            unseen = result["unseen"]
            shares = [
                f"{result['right'] / result['photos']:.1%}",
                f"{unseen['right']} of {unseen['photos']}" if unseen["photos"] else "—",
            ] + [
                f"{views[v]['right'] / views[v]['photos']:.1%}" if v in views else "—"
                for v in ("partial", "oldcam", "zoomed")
            ]
        time = f"{row['timing']['p50_ms']:,.0f} ms" if row["timing"] else "not measured yet"
        out.append(
            f"| {row['label']} | {' | '.join(shares)} | {result['wrong'] if result else '—'} | {time} "
            f"| {'no model' if row['no_model'] else f'{row["size_bytes"] / 1e6:.1f} MB'} | {_verdict(row)} |"
        )
    return out


def _columns(rows: list[dict], title: str, summary: str, cells: dict, text: Callable[[float], str], step: float) -> str:
    """Columns from zero, one per model, for each photo type: small gaps stay honest.

    `cells` maps (model name, photo type) to a value, `text` writes it and `step` is the grid's."""
    width, height, left, right, top, bottom = 720, 316, 44, 12, 78, 34
    views = [v for v in VIEWS if any((row["name"], v) in cells for row, _ in rows)]
    y_max = step * 4
    slot, bar, gap = (width - left - right) / len(views), 16, 2

    def y(value: float) -> float:
        return top + (height - top - bottom) * (1 - value / y_max)

    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{html.escape(summary)}" font-family="sans-serif" font-size="12">'
        ),
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="20" font-size="14" fill="#111">{title}</text>',
    ]
    for i in range(5):
        value = step * i
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="#e5e5e5"/>')
        out.append(f'<text x="{left - 6}" y="{y(value) + 4:.1f}" text-anchor="end" fill="#555">{text(value)}</text>')
    group = len(rows) * bar + (len(rows) - 1) * gap
    for column, view in enumerate(views):
        start = left + slot * column + (slot - group) / 2
        for position, (row, _) in enumerate(rows):
            value = cells.get((row["name"], view))
            if value is None:
                continue
            x, tip = start + position * (bar + gap), y(value)
            if value:
                r = min(4.0, y(0) - tip)
                out.append(
                    f'<path d="M{x:.1f},{y(0):.1f}V{tip + r:.1f}q0,{-r:.1f} {r:.1f},{-r:.1f}h{bar - 2 * r:.1f}'
                    f'q{r:.1f},0 {r:.1f},{r:.1f}V{y(0):.1f}z" fill="{COLORS[position]}"/>'
                )
            label = text(value)
            out.append(
                f'<text x="{x + bar / 2:.1f}" y="{tip - 4:.1f}" text-anchor="middle" '
                f'font-size="{10 if len(label) < 4 else 8}" fill="#333">{label}</text>'
            )
        out.append(
            f'<text x="{left + slot * (column + 0.5):.1f}" y="{height - bottom + 18}" text-anchor="middle" '
            f'fill="#555">{VIEW_LABELS[view]}</text>'
        )
    x, line = left, 32
    for position, (row, _) in enumerate(rows):
        wide = 15 + 7 * len(row["label"])
        if x > left and x + wide > width - right:  # the names go on below
            x, line = left, line + 17
        out.append(f'<rect x="{x}" y="{line}" width="10" height="10" rx="2" fill="{COLORS[position]}"/>')
        out.append(f'<text x="{x + 15}" y="{line + 9}" fill="#333">{html.escape(row["label"])}</text>')
        x += wide + 18
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _charted(rows: list[dict], part: str) -> list[tuple[dict, int]]:
    """The models with this part. One colour each, never reused: past five the current and the newest stay."""
    have = [(row, i) for i, row in enumerate(rows) if row[part]]
    return have if len(have) <= len(COLORS) else [have[0], *have[1 - len(COLORS) :]]


def missed_chart(rows: list[dict]) -> str | None:
    """Photos each model missed, per photo type."""
    tested = _charted(rows, "evaluation")
    if not tested:
        return None
    missed = {
        (row["name"], v): cell["photos"] - cell["right"]
        for row, _ in tested
        for v, cell in row["evaluation"]["views"].items()
    }
    summary = "; ".join(f"{row['label']}: {sum(missed.get((row['name'], v), 0) for v in VIEWS)}" for row, _ in tested)
    step = max(1, math.ceil(max(missed.values()) / 4 / 5) * 5)
    title = "Photos missed, by photo type (lower is better)"
    return _columns(tested, title, f"Photos missed by each model. {summary}", missed, str, step)


def _seconds(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value / 1000:.{digits}f} s"


def average_chart(rows: list[dict]) -> str | None:
    """Average seconds per scan of each model, per photo type."""
    timed = _charted(rows, "timing")
    if not timed:
        return None
    cells = {(row["name"], v): ms / 1000 for row, _ in timed for v, ms in row["timing"]["average"]["views"].items()}
    summary = "; ".join(f"{row['label']}: {_seconds(row['timing']['mean_ms'])}" for row, _ in timed)
    step = max(1, math.ceil(max(cells.values()) / 4 / 0.05)) * 0.05
    title = "Average seconds per scan, by photo type (lower is better)"
    return _columns(timed, title, f"Average scan time of each model. {summary}", cells, "{:.2f}".format, step)


def average_table(rows: list[dict]) -> list[str]:
    """Average seconds per scan: one line per timed model, then per photo type."""
    timed = [row for row in rows if row["timing"]]
    if not timed:
        return []
    views = [v for v in VIEWS if any(v in row["timing"]["average"]["views"] for row in timed)]
    out = [
        "| Average time per scan | All photos | Recognised | Not recognised | "
        + " | ".join(VIEW_LABELS[v] for v in views)
        + " |",
        "|---|" + "--:|" * (3 + len(views)),
    ]
    for row in timed:
        average = row["timing"]["average"]
        times = [row["timing"]["mean_ms"], average["right"], average["other"]]
        times += [average["views"].get(v) for v in views]
        out.append(f"| {row['label']} | {' | '.join(map(_seconds, times))} |")
    return out


def step_table(rows: list[dict]) -> list[str]:
    """Average seconds of each step of a scan, over the scans that ran it."""
    timed = [row for row in rows if row["timing"]]
    steps = list(dict.fromkeys(step for row in timed for step in row["timing"]["average"]["steps"]))
    if not steps:
        return []
    out = [f"| Average time per step | {' | '.join(row['label'] for row in timed)} |", "|---|" + "--:|" * len(timed)]
    for step in steps:
        times = [_seconds(row["timing"]["average"]["steps"].get(step), 3) for row in timed]
        out.append(f"| {STEP_LABELS.get(step, step)} | {' | '.join(times)} |")
    if missing := [label for step, label in STEP_LABELS.items() if step not in steps]:
        out += ["", f"Not measured yet: {', '.join(missing)}."]
    return out


STEPS_NOTE = (
    "Each step is the average of the scans that ran it. Harder photos run more steps, and which photos those are\n"
    "differs per model, so compare the whole scans, not one step. Some steps contain others and don't add up."
)


def _timed_photos(rows: list[dict]) -> str:
    times = next(row["timing"] for row in rows if row["timing"])
    return (
        f"seconds per scan, in a separate run of {times['photos']} photos, {times['unknown']} of them of artworks that "
        'are not in ArtLens and count as "not recognised"; the models took turns on one computer'
    )


def averages(rows: list[dict], picture: str, steps: bool = False) -> list[str]:
    """The average times as their own part of a page: heading, picture and tables. Nothing when not timed."""
    if not (table := average_table(rows)):
        return []
    return [
        f"**Average recognition time** ({_timed_photos(rows)})",
        "",
        f"![Average scan time of each model]({picture})",
        "",
        *table,
        "",
        *([STEPS_NOTE, "", *step_table(rows), ""] if steps else []),
    ]


def section(rows: list[dict]) -> list[str]:
    """The full report's comparison: results, then every training round."""
    if not rows:
        return []
    out = [
        "## Models under test",
        "",
        "Every model answers the same generated test photos. Most of the artworks were also in the training set, as",
        'catalogue images; "Never trained on" counts the ones kept out of it. A gain or loss counts as "no clear',
        'difference" when luck alone would explain it at least 1 time in 20.',
        "Scan times are shown only when all models were timed in one session on the same machine.",
        "Compare them only with each other. The p50 depends mostly on how many photos the quick check answers, and",
        "that check is tuned for the model in use, so look at the average times below as well.",
        "",
        *(["![Photos missed by each model](models.svg)", ""] if missed_chart(rows) else []),
        *table(rows),
        "",
        *averages(rows, "model-times.svg", steps=True),
    ]
    trained = [row for row in rows if row["training"]["rounds"]]
    if trained:
        out += [
            "**Training rounds** (loss: lower is better; compare it only between models with the same settings)",
            "",
            "| Model | Base | Settings | Loss per round | Time |",
            "|---|---|---|---|--:|",
        ]
        for row in trained:
            rounds = row["training"]["rounds"]
            out.append(
                f"| {row['label']} | {row['training']['base']} | `{row['training']['options']}` "
                f"| {' → '.join(f'{r["loss"]:.3f}' for r in rounds)} "
                f"| {sum(r['seconds'] for r in rounds) / 3600:.1f} h |"
            )
        out.append("")
    return out


# ---------- the dashboard, before the merge ----------


def dashboard_result(rows: list[dict], name: str) -> dict:
    """What the dashboard shows of a model's test before it is merged (#434), from the `payload` rows:
    counts only. The same `at` is how the page knows the result was merged, and `baseline_at` that the
    verdict is against the results the page shows for the model in use."""
    row = next(r for r in rows if r["name"] == name)
    result, change = row["evaluation"], row["against_current"]
    counts = ("at", "photos", "right", "sure", "wrong", "unknown_photos", "unknown_wrong")
    return {
        "kind": "model",
        "name": row["name"],
        **{key: result[key] for key in counts},
        "unseen_photos": result["unseen"]["photos"],
        "unseen_right": result["unseen"]["right"],
        "verdict": change["verdict"] if change else None,
        "baseline_at": next(r for r in rows if r["in_use"])["evaluation"]["at"] if change else None,
    }


def send(name: str, folder: Path) -> None:
    """Send this model's new evaluation, if the environment says where to. Never fails the run."""
    sys.path.insert(0, str(ROOT / "ai"))  # this script also runs without the project installed
    try:
        from artlens_ai import send_result
    finally:
        sys.path.pop(0)
    send_result.send(lambda: dashboard_result(payload(load(folder)), name))


# ---------- main ----------


def main(argv: list[str] | None = None, folder: Path = MODELS_DIR) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="short name, like dinov3-strong")
    parser.add_argument("--label", help="name shown to people")
    parser.add_argument("--model", type=Path, help="the ONNX file")
    parser.add_argument("--no-model", action="store_true", help="ArtLens tested with no AI model at all")
    parser.add_argument("--run", type=Path, help="the Kaggle run folder: */run.txt and *.log")
    parser.add_argument("--eval", type=Path, help="a saved artlens_ai.eval run")
    parser.add_argument("--holdout", type=Path, help="the pack's holdout.json (needed with --eval)")
    parser.add_argument("--timing", type=Path, help="a saved eval run made for timing (needs --session)")
    parser.add_argument("--session", help="the timing session's name, the same for every model in it")
    parser.add_argument("--in-use", action="store_true", help="this is the model ArtLens runs now")
    args = parser.parse_args(argv)
    if bool(args.timing) != bool(args.session):
        parser.error("--timing and --session go together")
    if args.eval and not args.holdout:
        parser.error("--eval needs --holdout")
    if args.no_model and (args.model or args.run or args.in_use):
        parser.error("--no-model has no file or training, and is never the model in use")
    path = folder / f"{args.name}.json"
    try:
        if not NAME.fullmatch(args.name):
            raise ModelError("the name may hold only small letters, digits and dashes")
        model = (
            json.loads(path.read_text()) if path.exists() else {"name": args.name, "added": date.today().isoformat()}
        )
        if args.label:
            model["label"] = args.label
        if args.in_use:
            model["in_use"] = True
        if args.model:
            data = args.model.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if model.get("sha256") not in (None, digest):
                # A different model: the old one's results must never be shown as this one's.
                model = {k: v for k, v in model.items() if k not in ("training", "evaluation", "timing")}
            model |= {"sha256": digest, "size_bytes": len(data)}
        if args.no_model:
            if "sha256" in model:
                raise ModelError("this name already belongs to a model")
            model |= {"no_model": True, "size_bytes": 0}
        elif args.model and model.pop("no_model", False):
            raise ModelError("this name already belongs to the entry without a model")
        if args.run:
            model["training"] = training(args.run)
        for run in filter(None, (args.eval, args.timing)):
            _check_ai(run, bool(model.get("no_model")))
        if args.eval:
            held_out = set(json.loads(args.holdout.read_text())["held_out"])
            model["evaluation"] = evaluation(args.eval, held_out)
        if args.timing:
            model["timing"] = timing(args.timing, args.session)
        if not TEXT.fullmatch(model.get("label", "")) or "size_bytes" not in model:
            raise ModelError("a new model needs --label (plain text) and --model or --no-model")
    except (ModelError, OSError, KeyError, json.JSONDecodeError) as error:
        print(f"{args.name}: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    if args.in_use:
        for other in folder.glob("*.json"):
            old = json.loads(other.read_text())
            if other != path and old.pop("in_use", None):
                other.write_text(json.dumps(old, indent=1) + "\n")
    path.write_text(json.dumps(model, indent=1) + "\n")
    print(f"{path.name} written")
    if args.eval:
        send(args.name, folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
