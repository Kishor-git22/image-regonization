"""Compare the ArtLens-1 models under test (#429): one file per model in docs/kpi/models/.

    python .github/scripts/model_kpi.py dinov3-strong --label "DINOv3 strong" \\
        --model data/kaggle/runs/dinov3-strong/dinov3-strong/artlens-1.onnx \\
        --run data/kaggle/runs/dinov3-strong \\
        --eval data/eval/20261222-120000-synthetic-1400-unknown-200.json \\
        --holdout data/kaggle/artlens-train/holdout.json

Run it on the machine that holds the model and the saved evaluation, then commit the JSON file.
kpi_report.py reads those files for the README, docs/kpi/README.md and website/data/kpi.json.
A later run for the same model updates only the parts it is given.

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
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "docs" / "kpi" / "models"
VIEWS = ("full", "angled", "screen", "cluttered", "partial", "oldcam", "zoomed")
VIEW_LABELS = {
    "full": "Full", "angled": "Angled", "screen": "Screen", "cluttered": "Cluttered",
    "partial": "Partial", "oldcam": "Old camera", "zoomed": "Zoomed",
}  # fmt: skip
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
TEXT = re.compile(r"[\w .,:()+-]{1,80}")
EPOCH = re.compile(
    r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d),\d+ epoch (\d+): InfoNCE ([\d.]+), TCM [^,]+, (\d+) steps, (\d+) s"
)
# Recognised, as in the KPIs: a firm right match, or the right artwork offered as "is it this one?".
RIGHT = ("hit", "candidate")
CHANCE = 0.05  # a difference at least this likely by luck alone is not called real
# Checked for colour-blind readers against white; a model keeps its colour on every chart.
COLORS = ("#8a4b16", "#2a78d6", "#0f8f62", "#7c3aed")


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
    return {
        "session": session,
        "photo_set": _photo_set(known),
        "p50_ms": saved["totals"]["p50_ms"],
        "p95_ms": saved["totals"]["p95_ms"],
        "views": views,
        "steps": {name: stage["p50_ms"] for name, stage in saved["stages"].items()},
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
    sessions = {(t["session"], t["photo_set"]) if (t := m.get("timing")) else None for m in tested}
    timed = len(tested) > 1 and len(sessions) == 1 and None not in sessions
    out = []
    for model in models:
        result, trained, times = model.get("evaluation"), model.get("training") or {}, model.get("timing")
        out.append(
            {
                "name": model["name"],
                "label": model["label"],
                "in_use": bool(model.get("in_use")),
                "size_bytes": model["size_bytes"],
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
                "timing": {k: times[k] for k in ("p50_ms", "p95_ms", "views", "steps")} if timed and times else None,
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
            "| Scan time, p50 | Size | Against the current model |"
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
            f"| {row['size_bytes'] / 1e6:.1f} MB | {_verdict(row)} |"
        )
    return out


def missed_chart(rows: list[dict]) -> str | None:
    """Photos each model missed, per photo type: columns from zero, so small gaps stay honest."""
    # One colour each, never reused: past four models the chart keeps the current and the newest.
    tested = [(row, i) for i, row in enumerate(rows) if row["evaluation"]]
    tested = tested if len(tested) <= len(COLORS) else [tested[0], *tested[1 - len(COLORS) :]]
    if not tested:
        return None
    width, height, left, right, top, bottom = 720, 300, 44, 12, 62, 34
    views = [v for v in VIEWS if any(v in row["evaluation"]["views"] for row, _ in tested)]
    missed = {
        (row["name"], v): cell["photos"] - cell["right"]
        for row, _ in tested
        for v in views
        if (cell := row["evaluation"]["views"].get(v))
    }
    step = max(1, math.ceil(max(missed.values()) / 4 / 5) * 5)
    y_max = step * 4
    slot, bar, gap = (width - left - right) / len(views), 16, 2

    def y(value: float) -> float:
        return top + (height - top - bottom) * (1 - value / y_max)

    summary = "; ".join(f"{row['label']}: {sum(missed.get((row['name'], v), 0) for v in views)}" for row, _ in tested)
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{html.escape(f"Photos missed by each model. {summary}")}" '
            'font-family="sans-serif" font-size="12">'
        ),
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{left}" y="20" font-size="14" fill="#111">Photos missed, by photo type (lower is better)</text>',
    ]
    for i in range(5):
        value = step * i
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="#e5e5e5"/>')
        out.append(f'<text x="{left - 6}" y="{y(value) + 4:.1f}" text-anchor="end" fill="#555">{value}</text>')
    group = len(tested) * bar + (len(tested) - 1) * gap
    for column, view in enumerate(views):
        start = left + slot * column + (slot - group) / 2
        for position, (row, _) in enumerate(tested):
            value = missed.get((row["name"], view))
            if value is None:
                continue
            x, tip = start + position * (bar + gap), y(value)
            if value:
                r = min(4.0, y(0) - tip)
                out.append(
                    f'<path d="M{x:.1f},{y(0):.1f}V{tip + r:.1f}q0,{-r:.1f} {r:.1f},{-r:.1f}h{bar - 2 * r:.1f}'
                    f'q{r:.1f},0 {r:.1f},{r:.1f}V{y(0):.1f}z" fill="{COLORS[position]}"/>'
                )
            out.append(
                f'<text x="{x + bar / 2:.1f}" y="{tip - 4:.1f}" text-anchor="middle" font-size="10" '
                f'fill="#333">{value}</text>'
            )
        out.append(
            f'<text x="{left + slot * (column + 0.5):.1f}" y="{height - bottom + 18}" text-anchor="middle" '
            f'fill="#555">{VIEW_LABELS[view]}</text>'
        )
    x = left
    for position, (row, _) in enumerate(tested):
        out.append(f'<rect x="{x}" y="32" width="10" height="10" rx="2" fill="{COLORS[position]}"/>')
        out.append(f'<text x="{x + 15}" y="41" fill="#333">{html.escape(row["label"])}</text>')
        x += 15 + 7 * len(row["label"]) + 18
    out.append("</svg>")
    return "\n".join(out) + "\n"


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
        "",
        *(["![Photos missed by each model](models.svg)", ""] if missed_chart(rows) else []),
        *table(rows),
        "",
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


# ---------- main ----------


def main(argv: list[str] | None = None, folder: Path = MODELS_DIR) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="short name, like dinov3-strong")
    parser.add_argument("--label", help="name shown to people")
    parser.add_argument("--model", type=Path, help="the ONNX file")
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
        if args.run:
            model["training"] = training(args.run)
        if args.eval:
            held_out = set(json.loads(args.holdout.read_text())["held_out"])
            model["evaluation"] = evaluation(args.eval, held_out)
        if args.timing:
            model["timing"] = timing(args.timing, args.session)
        if not TEXT.fullmatch(model.get("label", "")) or "size_bytes" not in model:
            raise ModelError("a new model needs --label (plain text) and --model")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
