"""Measure the matcher: recall, false matches and latency, broken down by view type.

Queries are views generated from the indexed images (--synthetic N): full, partial,
angled, cluttered and old-camera views. They are optimistic, so matcher changes are also
spot-checked on a real phone before they are decided.

    uv run python -m artlens_ai.eval --fetch-unknown 200         # once: artworks we do not hold
    uv run python -m artlens_ai.eval --synthetic 1400 --unknown 200
    uv run python -m artlens_ai.eval --synthetic 1000 --unknown 200 --hard   # glare, dim, blur, steep, cut off
    uv run python -m artlens_ai.eval --compare before.json after.json

Views of artworks that are not in the catalog (--unknown N) measure wrong matches the way a
gallery visitor meets them: any match on one is a mistake. Every scan's outcome is saved, so
two runs can be compared photo by photo.
"""

import argparse
import csv
import json
import logging
import math
import random
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import cv2
import httpx

from artlens_ai import duplicates, index, search, send_result, speed, timing, views
from artlens_ai.db import connect
from artlens_ai.images import DownloadError, download_image
from artlens_ai.ingest import IMAGE_DELAY_SECONDS, LOADERS
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

UNKNOWN = "none"
KPI_FILE = Path(__file__).resolve().parents[2] / "docs" / "kpi" / "recognition.csv"
KPI_FIELDS = [
    "at", "date", "stage", "what_changed", "indexed_artworks", "queries", "match_inliers", "recall_overall",
    "recall_full", "recall_angled", "recall_screen", "recall_partial", "recall_zoomed",
    "recall_cluttered", "recall_oldcam", "not_sure_rate", "false_matches", "unknown_queries",
    "false_matches_unknown", "nearest_shown_unknown", "nearest_unknown_rate", "no_match_known",
    "nearest_shown_known", "nearest_right_known", "p50_ms", "p95_ms",
    "answered", "precision", "rejection_rate", "evidence",
]  # fmt: skip
# The hard photos (#377) have their own history, so they never mix with the standard results.
HARD_KPI_FILE = KPI_FILE.with_name("hard-cases.csv")
HARD_KPI_FIELDS = [
    "at", "date", "stage", "what_changed", "indexed_artworks", "queries", "recall_overall",
    *[f"recall_{view}" for view in views.HARD_VIEW_TYPES],
    "answered", "precision", "false_matches", "unknown_queries", "false_matches_unknown", "p50_ms", "p95_ms",
    "evidence",
]  # fmt: skip
# How the app sends a photo: longest side and JPEG quality (mobile/src/config.ts).
APP_LONG_SIDE = 768
APP_JPEG_QUALITY = 60
# #301 target: of the firm answers the app gives, at least this share must be right.
PRECISION_TARGET = 0.99
# Outcomes that count as the right answer when two runs are compared.
RIGHT_OUTCOMES = frozenset({"hit", "correct_refusal"})


def is_known(expected_id: str) -> bool:
    """False for a view of an artwork we do not hold: "none", or "none:<its museum id>"."""
    return expected_id != UNKNOWN and not expected_id.startswith(f"{UNKNOWN}:")


def unknown_dir(settings: Settings) -> Path:
    return settings.data_dir / "eval" / "unknown"


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))
    return round(ordered[position], 1)


# The stages search() times (see artlens_ai.timing), in the order a scan runs them. "crops" runs
# only when the whole photo has no sure match (fewer runs than in reports before Dec 2026), and
# its candidates are then loaded and verified too. "wide", "light", "lowres" and "steep" contain the
# others when they run, so the rows do not add up to the total. "fast" is ArtLens-1's sure-answer check
# (#269): a scan it answers runs none of the stages after it.
STAGES = (
    "decode",
    "embed",
    "fast",
    "fingerprint",
    "phash",
    "words",
    "artlens_crops",
    "load",
    "prefilter",
    "verify",
    "crops",
    "wide",
    "light",
    "lowres",
    "steep",
)


def stage_summary(stage_times: dict[str, list[float]]) -> dict[str, dict[str, float]]:
    """How many queries ran each stage, and its p50, p95 and mean ms over those queries only."""
    return {
        name: {
            "runs": len(values),
            "p50_ms": _percentile(values, 0.5),
            "p95_ms": _percentile(values, 0.95),
            "mean_ms": round(sum(values) / len(values), 1),
        }
        for name, values in stage_times.items()
        if values
    }


def _as_sent(image: "cv2.typing.MatLike") -> "cv2.typing.MatLike":
    """Shrunk to the size the app sends; a smaller picture stays as it is."""
    scale = APP_LONG_SIDE / max(image.shape[:2])
    return image if scale >= 1 else cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def _photo(image: "cv2.typing.MatLike", number: int, seed: int, hard: bool) -> tuple[str, bytes] | None:
    """The `number`th photo of a run, as (view type, jpeg bytes). Hard ones are sent as the app sends them."""
    kinds = views.HARD_VIEW_TYPES if hard else views.VIEW_TYPES
    view_type = kinds[number % len(kinds)]
    if view_type in views.HARD_AT_SENT_SIZE:
        image = _as_sent(image)
    view = views.make(image, view_type, seed + number)
    if hard:
        view = _as_sent(view)
    ok, encoded = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, APP_JPEG_QUALITY if hard else 90])
    return (view_type, encoded.tobytes()) if ok else None


def synthetic_queries(settings: Settings, count: int, seed: int, hard: bool = False) -> list[tuple[str, str, bytes]]:
    """Build (artwork_id, view type, jpeg bytes) from indexed artworks; `hard` ones in hard conditions."""
    client = index.qdrant(settings)
    known = sorted(index.indexed_ids(client))
    if not known:
        raise SystemExit("nothing indexed yet; run build_index first")
    with connect(settings) as connection:
        paths = dict(connection.execute("SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL").fetchall())
    # Reproducible sampling for evaluation; nothing here is a security decision.
    rng = random.Random(seed)  # noqa: S311  # nosec B311
    chosen = rng.sample(known, min(count, len(known)))
    queries = []
    for number, artwork_id in enumerate(chosen):
        path = paths.get(artwork_id)
        if not path:
            continue
        image = cv2.imread(str(settings.data_dir / path), cv2.IMREAD_COLOR)
        if image is None:
            continue
        photo = _photo(image, number, seed, hard)
        if photo:
            queries.append((artwork_id, *photo))
    return queries


def fetch_unknown(settings: Settings, client: httpx.Client, count: int) -> dict[str, int]:
    """Download `count` museum artworks that are not in the catalog, for --unknown.

    They go to data/eval/unknown only: nothing is added to the database or the index.
    """
    folder = unknown_dir(settings)
    with connect(settings) as connection:
        held = {row[0] for row in connection.execute("SELECT id FROM artworks")}
    counts = {"stored": 0, "failed": 0}
    share = math.ceil(count / len(LOADERS))
    for _, load in sorted(LOADERS.items()):
        for artwork in load(client, settings, share, held):
            if counts["stored"] >= count:
                break
            try:
                if download_image(client, artwork.image_url, folder / f"{artwork.source}-{artwork.source_id}.jpg"):
                    time.sleep(IMAGE_DELAY_SECONDS)
                counts["stored"] += 1
            except (httpx.HTTPError, DownloadError) as exc:
                logger.warning("image for %s failed: %s", artwork.id, exc)
                counts["failed"] += 1
    return counts


def unknown_queries(
    settings: Settings, count: int, seed: int, held: set[str], hard: bool = False
) -> list[tuple[str, str, bytes]]:
    """Views of artworks that are not in the catalog, as ("none:<id>", view type, jpeg bytes).

    `held` is every id in the catalog: an image that has since been added is left out.
    """
    files = [path for path in sorted(unknown_dir(settings).glob("*.jpg")) if path.stem.replace("-", ":", 1) not in held]
    if len(files) < count:
        raise SystemExit(f"only {len(files)} unknown artworks in {unknown_dir(settings)}; run --fetch-unknown first")
    # Reproducible sampling for evaluation; nothing here is a security decision.
    rng = random.Random(seed)  # noqa: S311  # nosec B311
    queries = []
    for number, path in enumerate(rng.sample(files, count)):
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            continue
        photo = _photo(image, number, seed, hard)
        if photo:
            queries.append((f"{UNKNOWN}:{path.stem.replace('-', ':', 1)}", *photo))
    return queries


def evaluate(
    queries: list[tuple[str, str, bytes]],
    settings: Settings,
    groups: dict[str, str] | None = None,
    parts: dict[str, str] | None = None,
) -> dict:
    """Run every query and summarise by view type.

    `groups` maps artwork id -> duplicate group, and `parts` artwork id -> the work it is a part of
    (both loaded from the catalog when `groups` is not given). Matching another record of the same
    artwork, or its whole or a part of it, counts as correct, and is reported
    separately as a duplicate record so it stays visible.
    """
    if groups is None:
        groups, parts = duplicates.load_links(settings)
    parts = parts or {}

    def same_artwork(found: str | None, expected: str) -> bool:
        return duplicates.same_work(found, expected, groups, parts)

    client = index.qdrant(settings)
    cache = index.valkey(settings)
    by_view: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    latencies: dict[str, list[float]] = defaultdict(list)
    stage_times: dict[str, list[float]] = defaultdict(list)
    wrong_matches = []
    records = []

    for expected_id, view_type, image_bytes in queries:
        started = time.perf_counter()
        try:
            with timing.collect() as stages:
                result = search.search(image_bytes, settings, client, cache)
        except Exception as exc:  # noqa: BLE001 - a failed query is a result, not a crash
            logger.warning("query for %s failed: %s", expected_id, type(exc).__name__)
            by_view[view_type]["error"] += 1
            records.append({"expected": expected_id, "view": view_type, "outcome": "error"})
            continue
        elapsed = (time.perf_counter() - started) * 1000
        latencies[view_type].append(elapsed)
        for name in STAGES:
            if name in stages:
                stage_times[name].append(stages[name])
        bucket = by_view[view_type]
        bucket["queries"] += 1
        known = is_known(expected_id)
        record = {
            "expected": expected_id,
            "view": view_type,
            "status": result.status,
            "got": result.artwork_id,
            "confidence": result.confidence,
            "inliers": max((candidate.inliers for candidate in result.candidates), default=None),
            "route": result.route,
            "ms": round(elapsed, 1),
        }
        if result.status == "no_match" and result.nearest is not None:
            # The "closest we have, probably a different artwork" card the app would show.
            record["nearest"] = result.nearest.artwork_id
            record["nearest_inliers"] = result.nearest.inliers
        records.append(record)
        shortlist = [candidate.artwork_id for candidate in result.candidates]
        # The artwork the confidence is about: the answer, or the first of the "not sure" choices.
        first = result.artwork_id if result.status == "match" else next(iter(shortlist), None)
        if result.status != "no_match":
            record["first_right"] = known and same_artwork(first, expected_id)

        if not known:
            # For an artwork that is not indexed, anything other than no_match is a mistake.
            bucket["unknown"] += 1
            if result.status == "match":
                bucket["answered"] += 1
                bucket["false_match"] += 1
                bucket["false_match_unknown"] += 1
                record["outcome"] = "false_match"
                wrong_matches.append({"expected": expected_id, "got": result.artwork_id, "view": view_type})
            elif result.status == "candidates":
                bucket["false_candidates"] += 1
                record["outcome"] = "false_candidate"
            else:
                bucket["correct_refusal"] += 1
                record["outcome"] = "correct_refusal"
                # Still a correct refusal, but the app shows a different artwork as the closest.
                bucket["nearest_unknown"] += "nearest" in record
            continue

        if result.status == "match":
            bucket["answered"] += 1
            bucket["answered_known"] += 1
            if same_artwork(result.artwork_id, expected_id):
                bucket["answered_right"] += 1
                bucket["hit_1"] += 1
                bucket["hit_5"] += 1
                record["outcome"] = "hit"
                if result.artwork_id != expected_id:
                    bucket["duplicate_record"] += 1
            else:
                bucket["false_match"] += 1
                record["outcome"] = "false_match"
                wrong_matches.append({"expected": expected_id, "got": result.artwork_id, "view": view_type})
        elif result.status == "candidates":
            if any(same_artwork(found, expected_id) for found in shortlist[:1]):
                bucket["hit_1"] += 1
            if any(same_artwork(found, expected_id) for found in shortlist):
                bucket["hit_5"] += 1
                bucket["as_candidate"] += 1
                record["outcome"] = "candidate"
            else:
                bucket["missed"] += 1
                record["outcome"] = "missed"
        else:
            bucket["missed"] += 1
            # Only a plain no-match can show a nearest; "missed" also counts candidate misses.
            bucket["no_match"] += 1
            record["outcome"] = "missed"
            if "nearest" in record:
                bucket["nearest_known"] += 1
                bucket["nearest_right"] += same_artwork(record["nearest"], expected_id)

    summary = {}
    for view_type, bucket in sorted(by_view.items()):
        total = bucket["queries"]
        known_total = total - bucket["unknown"]
        row = {
            "queries": total,
            "p50_ms": _percentile(latencies[view_type], 0.5),
            "p95_ms": _percentile(latencies[view_type], 0.95),
            "false_matches": bucket["false_match"],
        }
        if known_total:
            row |= {
                "recall_1": round(bucket["hit_1"] / known_total, 3),
                "recall_5": round(bucket["hit_5"] / known_total, 3),
                "shown_as_candidate": bucket["as_candidate"],
                "missed": bucket["missed"],
                "duplicate_records": bucket["duplicate_record"],
            }
        if bucket["unknown"]:
            row |= {
                "unknown_queries": bucket["unknown"],
                "correct_refusals": bucket["correct_refusal"],
                "false_candidates": bucket["false_candidates"],
            }
        summary[view_type] = row

    all_latencies = [value for values in latencies.values() for value in values]
    known_queries = sum(1 for expected, _, _ in queries if is_known(expected))
    hits = sum(bucket["hit_1"] for bucket in by_view.values())
    false_matches = sum(bucket["hit_1"] * 0 + bucket["false_match"] for bucket in by_view.values())
    answered = sum(bucket["answered"] for bucket in by_view.values())
    answered_right = sum(bucket["answered_right"] for bucket in by_view.values())
    # Known artworks given no firm answer: "not sure" candidates, no match, or a failed query.
    rejected = known_queries - sum(bucket["answered_known"] for bucket in by_view.values())
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "thresholds": {"match_inliers": search.MATCH_INLIERS, "candidate_inliers": search.CANDIDATE_INLIERS},
        "totals": {
            "queries": len(queries),
            "recall_1": round(hits / known_queries, 3) if known_queries else None,
            "false_matches": false_matches,
            # Of the firm answers the app gave (known and unknown photos), the share that were right.
            "answered": answered,
            # Rounded down, so a figure just under the 99% target never reads as meeting it.
            "precision": math.floor(answered_right / answered * 1000) / 1000 if answered else None,
            "rejection_rate": round(rejected / known_queries, 3) if known_queries else None,
            "unknown_queries": len(queries) - known_queries,
            "false_matches_unknown": sum(bucket["false_match_unknown"] for bucket in by_view.values()),
            "false_candidates_unknown": sum(bucket["false_candidates"] for bucket in by_view.values()),
            "duplicate_records": sum(bucket["duplicate_record"] for bucket in by_view.values()),
            "nearest_shown_unknown": sum(bucket["nearest_unknown"] for bucket in by_view.values()),
            "nearest_shown_known": sum(bucket["nearest_known"] for bucket in by_view.values()),
            "nearest_right_known": sum(bucket["nearest_right"] for bucket in by_view.values()),
            "no_match_known": sum(bucket["no_match"] for bucket in by_view.values()),
            "p50_ms": _percentile(all_latencies, 0.5),
            "p95_ms": _percentile(all_latencies, 0.95),
        },
        "by_view": summary,
        "stages": stage_summary(stage_times),
        "confidence": confidence_table(records),
        "wrong_matches": wrong_matches[:20],
        "queries": records,
    }


def confidence_table(records: list[dict]) -> list[dict]:
    """What each confidence claimed against what happened: how often its first artwork was right (#381).

    One row per status and confidence, for photos of known and unknown artworks together. A
    "no match" claims nothing, so it has no row.
    """
    seen: dict[tuple[str, float], list[bool]] = defaultdict(list)
    for record in records:
        if "first_right" in record:
            seen[record["status"], record["confidence"]].append(record["first_right"])
    return [
        {
            "status": status,
            "confidence": claimed,
            "photos": len(right),
            "right": sum(right),
            # Rounded down, like the precision, so a share just under its claim never reads as meeting it.
            "share": math.floor(sum(right) / len(right) * 1000) / 1000,
        }
        for (status, claimed), right in sorted(seen.items(), key=lambda item: (item[0][0] != "match", -item[0][1]))
    ]


def compare(before: dict, after: dict) -> dict:
    """The photos whose outcome changed between two saved runs of the same queries."""
    first = {(q["expected"], q["view"]): q for q in before.get("queries", [])}
    second = {(q["expected"], q["view"]): q for q in after.get("queries", [])}
    shared = sorted(first.keys() & second.keys())
    if not shared:
        raise SystemExit("the two runs share no photos (or were saved before per-photo results existed)")
    changes: dict[str, list[dict]] = {"gained": [], "lost": []}
    by_view: dict[str, dict[str, int]] = defaultdict(lambda: {"gained": 0, "lost": 0})
    for key in shared:
        was, now = first[key]["outcome"], second[key]["outcome"]
        if (was in RIGHT_OUTCOMES) == (now in RIGHT_OUTCOMES):
            continue
        kind = "gained" if now in RIGHT_OUTCOMES else "lost"
        changes[kind].append({"expected": key[0], "view": key[1], "before": was, "after": now})
        by_view[key[1]][kind] += 1
    return {
        "shared": len(shared),
        "only_in_one": len(first.keys() ^ second.keys()),
        "by_view": dict(sorted(by_view.items())),
        **changes,
    }


def compare_report(result: dict) -> str:
    lines = [
        f"photos in both runs {result['shared']}  gained {len(result['gained'])}  lost {len(result['lost'])}"
        + (f"  (in one run only: {result['only_in_one']})" if result["only_in_one"] else ""),
        "",
    ]
    lines += [f"{view:10s} gained {row['gained']:3d}  lost {row['lost']:3d}" for view, row in result["by_view"].items()]
    for kind in ("lost", "gained"):
        lines += [""] + [
            f"{kind:6s} {change['view']:10s} {change['expected']}: {change['before']} -> {change['after']}"
            for change in result[kind]
        ]
    return "\n".join(lines)


def report(result: dict) -> str:
    totals = result["totals"]
    headline = (
        f"queries {totals['queries']}  recall@1 {totals['recall_1']}  "
        f"false matches {totals['false_matches']}  "
        f"precision {_dash(totals.get('precision'))} of {totals.get('answered', '-')} answers"
        f"{_target_note(totals.get('precision'))}  "
        f"rejected {_dash(totals.get('rejection_rate'))}  "
        f"p50 {totals['p50_ms']} ms  p95 {totals['p95_ms']} ms"
    )
    if totals.get("unknown_queries"):
        headline += (
            f"\nnot in the catalog {totals['unknown_queries']}  wrongly matched {totals['false_matches_unknown']}"
            f"  wrongly offered {totals.get('false_candidates_unknown', 0)}"
        )
    if "nearest_shown_known" in totals:
        parts = []
        if totals.get("unknown_queries"):
            parts.append(
                f"unknown {totals['nearest_shown_unknown']} of {totals['unknown_queries']}"
                " (not in the catalog, so a different work)"
            )
        parts.append(
            f"known no-matches {totals['nearest_shown_known']} of {totals.get('no_match_known', 0)},"
            f" {totals['nearest_right_known']} right"
        )
        headline += "\nnearest shown: " + "; ".join(parts)
    lines = [
        headline,
        "",
        f"{'view':10s} {'n':>5s} {'recall@1':>9s} {'recall@5':>9s} {'false':>6s} {'p50 ms':>8s} {'p95 ms':>8s}",
    ]
    for view_type, row in result["by_view"].items():
        lines.append(
            f"{view_type:10s} {row['queries']:5d} "
            f"{row.get('recall_1', '-')!s:>9s} {row.get('recall_5', '-')!s:>9s} "
            f"{row['false_matches']:6d} {row['p50_ms']:8.1f} {row['p95_ms']:8.1f}"
        )
    if result.get("confidence"):
        lines += ["", f"{'answer':10s} {'confidence':>10s} {'photos':>7s} {'right':>6s} {'share':>6s}"]
        lines += [
            f"{row['status']:10s} {row['confidence']:10.3f} {row['photos']:7d} {row['right']:6d} {row['share']:6.3f}"
            for row in result["confidence"]
        ]
    if result.get("stages"):
        lines += ["", f"{'stage':12s} {'runs':>5s} {'p50 ms':>8s} {'p95 ms':>8s} {'mean ms':>8s}"]
        lines += [
            f"{name:12s} {row.get('runs', '-')!s:>5s} {row['p50_ms']:8.1f} {row['p95_ms']:8.1f} {row['mean_ms']:8.1f}"
            for name, row in result["stages"].items()
        ]
        lines.append(
            "times are over the queries that ran the stage; the light retry adds to the first pass's "
            "stages, and failed queries are left out"
        )
    return "\n".join(lines)


def kpi_row(result: dict, stage: str, what_changed: str, indexed: int) -> dict:
    """One row of docs/kpi/recognition.csv from an evaluation result."""
    totals, by_view = result["totals"], result["by_view"]
    known = sum(row["queries"] - row.get("unknown_queries", 0) for row in by_view.values())
    not_sure = sum(row.get("shown_as_candidate", 0) for row in by_view.values())
    at = datetime.fromisoformat(result["generated_at"])
    return {
        "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": at.date().isoformat(),
        "stage": stage,
        "what_changed": what_changed,
        "indexed_artworks": indexed,
        "queries": totals["queries"],
        "match_inliers": result["thresholds"]["match_inliers"],
        "recall_overall": totals["recall_1"],
        **{
            f"recall_{view}": by_view.get(view, {}).get("recall_1", "")
            for view in ("full", "angled", "screen", "partial", "zoomed", "cluttered", "oldcam")
        },
        "not_sure_rate": round(not_sure / known, 3) if known else "",
        "false_matches": totals["false_matches"],
        "unknown_queries": totals.get("unknown_queries", 0) or "",
        "false_matches_unknown": totals["false_matches_unknown"] if totals.get("unknown_queries") else "",
        **_nearest_columns(totals),
        "p50_ms": totals["p50_ms"],
        "p95_ms": totals["p95_ms"],
        "answered": totals.get("answered", ""),
        "precision": _blank_none(totals.get("precision")),
        "rejection_rate": _blank_none(totals.get("rejection_rate")),
        "evidence": f"saved eval run ({result.get('source', 'unknown')})",
    }


def hard_kpi_row(result: dict, stage: str, what_changed: str, indexed: int) -> dict:
    """One row of docs/kpi/hard-cases.csv: the hard photos' precision and recall, kept apart (#377)."""
    by_view = result["by_view"]
    row = kpi_row(result, stage, what_changed, indexed)
    row |= {f"recall_{view}": by_view.get(view, {}).get("recall_1", "") for view in views.HARD_VIEW_TYPES}
    return {name: row[name] for name in HARD_KPI_FIELDS}


def _target_note(precision: float | None) -> str:
    """Whether the precision meets the #301 target, so nobody has to compare by eye."""
    if precision is None:
        return ""
    met = precision >= PRECISION_TARGET
    return f" ({'meets' if met else 'below'} {PRECISION_TARGET:.0%} target)"


def _dash(value: float | None) -> float | str:
    """A figure for the printed report; "-" when it couldn't be worked out (or the run predates it)."""
    return "-" if value is None else value


def _blank_none(value: float | None) -> float | str:
    """A figure for the CSV; empty when it couldn't be worked out (or the run predates it)."""
    return "" if value is None else value


def _nearest_columns(totals: dict) -> dict:
    """The nearest-artwork figures as plain numbers; empty for runs made before they existed."""
    names = (
        "nearest_shown_unknown",
        "nearest_unknown_rate",
        "no_match_known",
        "nearest_shown_known",
        "nearest_right_known",
    )
    if "nearest_shown_known" not in totals:
        return dict.fromkeys(names, "")
    unknown = totals.get("unknown_queries") or 0
    return {
        "nearest_shown_unknown": totals["nearest_shown_unknown"] if unknown else "",
        # A rate, so runs with different numbers of unknown photos can be compared.
        "nearest_unknown_rate": round(totals["nearest_shown_unknown"] / unknown, 3) if unknown else "",
        "no_match_known": totals["no_match_known"],
        "nearest_shown_known": totals["nearest_shown_known"],
        "nearest_right_known": totals["nearest_right_known"],
    }


def speed_row(result: dict, stage: str, what_changed: str = "") -> dict | None:
    """One row of docs/kpi/speed.csv from an evaluation result: matched and missed scans apart.
    None when no query was timed (every one failed)."""
    scans = [
        {"matched": record["status"] == "match", "ms": record["ms"], "stages": {}}
        for record in result.get("queries", [])
        if "ms" in record
    ]
    if not scans:
        return None
    new = speed.row("eval", f"{stage}: {what_changed}" if what_changed else stage, scans, evidence="saved eval run")
    stages = result.get("stages", {})
    new["stages_p50"] = ",".join(f"{name}:{round(stages[name]['p50_ms'])}" for name in speed.ordered(stages))
    return new


def dashboard_result(row: dict, queries: list[dict]) -> dict:
    """What the dashboard shows of a run before it is merged (#434), from its recognition.csv row: figures
    only, never the run's name or notes. The same `at` is how the page knows the run was merged. A run in
    which photos failed says more about the test computer than about ArtLens, so it is not shown."""
    failed = sum(query.get("outcome") == "error" for query in queries)
    if failed:
        raise send_result.NotSent(f"{failed} of {len(queries)} test photos failed with an error")
    return {
        "kind": "test",
        "source": "eval",
        "at": row["at"],
        "scans": row["queries"],
        "p50_ms": row["p50_ms"],
        "p95_ms": row["p95_ms"],
        "recall": row["recall_overall"],
        "wrong": row["false_matches"],
        "artworks": row["indexed_artworks"],
    }


def append_kpi(row: dict, path: Path = KPI_FILE, fields: list[str] = KPI_FIELDS) -> None:
    """Add a row to the KPI recognition history; the daily KPI job charts it once it reaches main."""
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not new:
        with path.open(newline="") as handle:
            reader = csv.DictReader(handle)
            existing, old_rows = reader.fieldnames or [], list(reader)
        if existing != fields:
            # A column was added since the file was written: rewrite it with the new header,
            # leaving the new columns empty in older rows.
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(old_rows)
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--synthetic", type=int, metavar="N", help="generate N synthetic views")
    parser.add_argument("--unknown", type=int, metavar="N", default=0, help="add N views of artworks we do not hold")
    parser.add_argument("--fetch-unknown", type=int, metavar="N", help="download N artworks we do not hold, then stop")
    parser.add_argument("--compare", nargs=2, type=Path, metavar="RUN", help="list what changed between two saved runs")
    parser.add_argument(
        "--hard",
        action="store_true",
        help="photos with glare, dim light, blur, a steep angle or cut off, as sent by the app",
    )
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--kpi",
        metavar="STAGE",
        help="also add this run to docs/kpi (recognition.csv and speed.csv, or hard-cases.csv with --hard)",
    )
    parser.add_argument("--kpi-note", default="", help="one line on what changed, for the KPI report")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if arguments.compare:
        before, after = (json.loads(path.read_text()) for path in arguments.compare)
        print(compare_report(compare(before, after)))
        return
    settings = Settings()
    if arguments.fetch_unknown:
        headers = {"User-Agent": settings.ingest_user_agent, "AIC-User-Agent": settings.ingest_user_agent}
        transport = httpx.HTTPTransport(retries=3)
        with httpx.Client(headers=headers, timeout=60, follow_redirects=False, transport=transport) as client:
            print(f"{fetch_unknown(settings, client, arguments.fetch_unknown)} in {unknown_dir(settings)}")
        return
    if not arguments.synthetic:
        parser.error("one of --synthetic, --fetch-unknown or --compare is needed")

    queries = synthetic_queries(settings, arguments.synthetic, arguments.seed, hard=arguments.hard)
    label = f"{'hard' if arguments.hard else 'synthetic'}-{arguments.synthetic}"
    if arguments.unknown:
        with connect(settings) as connection:
            held = {row[0] for row in connection.execute("SELECT id FROM artworks")}
        queries += unknown_queries(settings, arguments.unknown, arguments.seed, held, hard=arguments.hard)
        label += f"-unknown-{arguments.unknown}"

    result = evaluate(queries, settings) | {"source": f"{label}, seed {arguments.seed}" if arguments.hard else label}
    print(report(result))
    out = settings.data_dir / "eval" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(f"\nwritten to {out}")
    if arguments.kpi:
        indexed = index.qdrant(settings).count(index.WORDS_COLLECTION, exact=True).count
        if arguments.hard:
            row = hard_kpi_row(result, arguments.kpi, arguments.kpi_note, indexed)
            append_kpi(row, HARD_KPI_FILE, HARD_KPI_FIELDS)
            print(f"added to {HARD_KPI_FILE}")
            return
        row = kpi_row(result, arguments.kpi, arguments.kpi_note, indexed)
        append_kpi(row)
        print(f"added to {KPI_FILE}")
        timed = speed_row(result, arguments.kpi, arguments.kpi_note)
        if timed is not None:
            speed.append(timed)
            print(f"added to {speed.SPEED_FILE}")
        send_result.send(lambda: dashboard_result(row, result["queries"]))


if __name__ == "__main__":
    main()
