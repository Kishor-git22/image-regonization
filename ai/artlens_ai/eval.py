"""Measure the matcher: recall, false matches and latency, broken down by view type.

Two sources of queries:

  --synthetic 200   views generated from the indexed images. Available now, always
                    optimistic, and good enough to catch a regression.
  --testset         real phone photos in data/testset/, named
                    <artwork_id>__<viewtype>__<n>.jpg, or none__unknown__<n>.jpg for
                    an artwork that is deliberately not in the index.

Only the real photos give an honest number.
"""

import argparse
import csv
import json
import logging
import random
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import cv2

from artlens_ai import duplicates, index, search, views
from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

UNKNOWN = "none"
KPI_FILE = Path(__file__).resolve().parents[2] / "docs" / "kpi" / "recognition.csv"
KPI_FIELDS = [
    "at", "date", "stage", "what_changed", "indexed_artworks", "queries", "match_inliers", "recall_overall",
    "recall_full", "recall_angled", "recall_screen", "recall_partial", "recall_zoomed",
    "not_sure_rate", "false_matches", "p50_ms", "p95_ms", "evidence",
]  # fmt: skip


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))
    return round(ordered[position], 1)


def synthetic_queries(settings: Settings, count: int, seed: int) -> list[tuple[str, str, bytes]]:
    """Build (artwork_id, view type, jpeg bytes) from indexed artworks."""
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
        view_type = views.VIEW_TYPES[number % len(views.VIEW_TYPES)]
        view = views.make(image, view_type, seed + number)
        ok, encoded = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if ok:
            queries.append((artwork_id, view_type, encoded.tobytes()))
    return queries


def testset_queries(settings: Settings) -> list[tuple[str, str, bytes]]:
    """Read labelled phone photos. The label comes from the file name."""
    folder = settings.data_dir / "testset"
    queries = []
    for path in sorted(folder.glob("*.jpg")):
        parts = path.stem.split("__")
        if len(parts) < 2:
            logger.warning("skipping %s: expected <artwork_id>__<viewtype>__<n>.jpg", path.name)
            continue
        queries.append((parts[0], parts[1], path.read_bytes()))
    return queries


def evaluate(queries: list[tuple[str, str, bytes]], settings: Settings, groups: dict[str, str] | None = None) -> dict:
    """Run every query and summarise by view type.

    `groups` maps artwork id -> duplicate group (loaded from the catalog when not given).
    Matching another record of the same artwork counts as correct, and is reported
    separately as a duplicate record so it stays visible.
    """
    if groups is None:
        groups = duplicates.load_groups(settings)

    def same_artwork(found: str | None, expected: str) -> bool:
        return found == expected or (found in groups and groups.get(found) == groups.get(expected))

    client = index.qdrant(settings)
    cache = index.valkey(settings)
    by_view: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    latencies: dict[str, list[float]] = defaultdict(list)
    wrong_matches = []

    for expected_id, view_type, image_bytes in queries:
        started = time.perf_counter()
        try:
            result = search.search(image_bytes, settings, client, cache)
        except Exception as exc:  # noqa: BLE001 - a failed query is a result, not a crash
            logger.warning("query for %s failed: %s", expected_id, type(exc).__name__)
            by_view[view_type]["error"] += 1
            continue
        latencies[view_type].append((time.perf_counter() - started) * 1000)
        bucket = by_view[view_type]
        bucket["queries"] += 1
        known = expected_id != UNKNOWN

        if not known:
            # For an artwork that is not indexed, anything other than no_match is a mistake.
            bucket["unknown"] += 1
            if result.status == "match":
                bucket["false_match"] += 1
                wrong_matches.append({"expected": expected_id, "got": result.artwork_id, "view": view_type})
            elif result.status == "candidates":
                bucket["false_candidates"] += 1
            else:
                bucket["correct_refusal"] += 1
            continue

        shortlist = [candidate.artwork_id for candidate in result.candidates]
        if result.status == "match":
            if same_artwork(result.artwork_id, expected_id):
                bucket["hit_1"] += 1
                bucket["hit_5"] += 1
                if result.artwork_id != expected_id:
                    bucket["duplicate_record"] += 1
            else:
                bucket["false_match"] += 1
                wrong_matches.append({"expected": expected_id, "got": result.artwork_id, "view": view_type})
        elif result.status == "candidates":
            if any(same_artwork(found, expected_id) for found in shortlist[:1]):
                bucket["hit_1"] += 1
            if any(same_artwork(found, expected_id) for found in shortlist):
                bucket["hit_5"] += 1
                bucket["as_candidate"] += 1
            else:
                bucket["missed"] += 1
        else:
            bucket["missed"] += 1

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
    known_queries = sum(1 for expected, _, _ in queries if expected != UNKNOWN)
    hits = sum(bucket["hit_1"] for bucket in by_view.values())
    false_matches = sum(bucket["hit_1"] * 0 + bucket["false_match"] for bucket in by_view.values())
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "thresholds": {"match_inliers": search.MATCH_INLIERS, "candidate_inliers": search.CANDIDATE_INLIERS},
        "totals": {
            "queries": len(queries),
            "recall_1": round(hits / known_queries, 3) if known_queries else None,
            "false_matches": false_matches,
            "duplicate_records": sum(bucket["duplicate_record"] for bucket in by_view.values()),
            "p50_ms": _percentile(all_latencies, 0.5),
            "p95_ms": _percentile(all_latencies, 0.95),
        },
        "by_view": summary,
        "wrong_matches": wrong_matches[:20],
    }


def report(result: dict) -> str:
    totals = result["totals"]
    headline = (
        f"queries {totals['queries']}  recall@1 {totals['recall_1']}  "
        f"false matches {totals['false_matches']}  "
        f"p50 {totals['p50_ms']} ms  p95 {totals['p95_ms']} ms"
    )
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
            for view in ("full", "angled", "screen", "partial", "zoomed")
        },
        "not_sure_rate": round(not_sure / known, 3) if known else "",
        "false_matches": totals["false_matches"],
        "p50_ms": totals["p50_ms"],
        "p95_ms": totals["p95_ms"],
        "evidence": f"saved eval run ({result.get('source', 'unknown')})",
    }


def append_kpi(row: dict, path: Path = KPI_FILE) -> None:
    """Add a row to the KPI recognition history; the daily KPI job charts it once it reaches main."""
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=KPI_FIELDS, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--synthetic", type=int, metavar="N", help="generate N synthetic views")
    group.add_argument("--testset", action="store_true", help="use real photos from data/testset/")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--kpi", metavar="STAGE", help="also add this run to docs/kpi/recognition.csv under this name")
    parser.add_argument("--kpi-note", default="", help="one line on what changed, for the KPI report")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()

    if arguments.testset:
        queries = testset_queries(settings)
        label = "testset"
        if not queries:
            raise SystemExit(f"no photos in {settings.data_dir / 'testset'}")
    else:
        queries = synthetic_queries(settings, arguments.synthetic, arguments.seed)
        label = f"synthetic-{arguments.synthetic}"

    result = evaluate(queries, settings) | {"source": label}
    print(report(result))
    out = settings.data_dir / "eval" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{label}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(f"\nwritten to {out}")
    if arguments.kpi:
        indexed = index.qdrant(settings).count(index.WORDS_COLLECTION, exact=True).count
        append_kpi(kpi_row(result, arguments.kpi, arguments.kpi_note, indexed))
        print(f"added to {KPI_FILE}")


if __name__ == "__main__":
    main()
