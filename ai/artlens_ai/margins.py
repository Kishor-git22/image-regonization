"""Measure how sure ArtLens-1 is when its first pick is right, wrong, or the painting is unknown (#267).

Read-only: nothing about how scans are answered changes. For each eval view (the same views as
eval.py, per seed) it records ArtLens-1's top-1 cosine similarity, the best *different* artwork's
similarity (another record of the same artwork is not a rival), and the margin between them. It
then finds the loosest (similarity, margin) pair that lets no wrong pick and no unknown painting
through on any seed, and how many known scans clear it: the coverage a fast path (#269) would get.

    uv run python -m artlens_ai.margins --seeds 41 13 29 --validate 53 --synthetic 200 --unknown 150

Each seed gets its own unknown paintings (none repeats across seeds), so they are separate tests.
The pairs are chosen on --seeds only; --validate seeds are a fresh check they never saw, and only
that check is evidence: a pair chosen and reported on the same views always looks safe there.
"""

import argparse
import json
import logging
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from artlens_ai import duplicates, embedding, index, search
from artlens_ai import eval as evaluation
from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

# How many nearest artworks to read: enough to find a rival past several records of one artwork.
NEIGHBOURS = 10
SIMILARITY_GRID = [round(0.30 + 0.01 * step, 2) for step in range(70)]  # 0.30 .. 0.99
MARGIN_GRID = [round(0.005 * step, 3) for step in range(61)]  # 0.000 .. 0.300
RIGHT, WRONG, UNKNOWN = "right", "wrong", "unknown"


@dataclass(frozen=True)
class Pick:
    seed: int
    expected: str
    view: str
    top: str | None
    similarity: float
    rival: float | None  # None: no different artwork among the nearest NEIGHBOURS
    outcome: str  # right, wrong or unknown

    @property
    def margin(self) -> float:
        """Top-1 minus the best different artwork; 0 when there is none to compare with."""
        return 0.0 if self.rival is None else round(self.similarity - self.rival, 6)


def group_of(artwork_id: str, groups: dict[str, str]) -> str:
    """The artwork itself: its duplicate group when it has one, else its id."""
    return groups.get(artwork_id, artwork_id)


def percent(share: float | None) -> str:
    """A share as a percentage; a dash when there were no known views."""
    return "–" if share is None else f"{share:.0%}"


def read_pick(seed: int, expected: str, view: str, nearest: list[tuple[str, float]], groups: dict[str, str]) -> Pick:
    """One view's pick from ArtLens-1's nearest artworks (best first)."""
    known = evaluation.is_known(expected)
    if not nearest:
        # No pick at all: never cleared, and a known view counts as not found right.
        return Pick(seed, expected, view, None, 0.0, None, WRONG if known else UNKNOWN)
    top, similarity = nearest[0]
    rival = next(
        (score for artwork_id, score in nearest[1:] if group_of(artwork_id, groups) != group_of(top, groups)), None
    )
    if not known:
        outcome = UNKNOWN
    elif group_of(top, groups) == group_of(expected, groups):
        outcome = RIGHT
    else:
        outcome = WRONG
    return Pick(seed, expected, view, top, similarity, rival, outcome)


def clears(pick: Pick, similarity: float, margin: float) -> bool:
    """Whether a fast path would trust this pick. Never without a rival: its margin is unknown."""
    return pick.top is not None and pick.rival is not None and pick.similarity >= similarity and pick.margin >= margin


def choose(picks: list[Pick]) -> dict | None:
    """The loosest (similarity, margin) pair that lets no wrong or unknown pick through, on every seed.

    Loosest = most right picks cleared; ties go to the higher similarity, then the higher margin
    (the safer of two equally useful pairs). None when no pair in the grid is safe and clears any.
    """
    best = None
    for similarity in SIMILARITY_GRID:
        for margin in MARGIN_GRID:
            cleared = [pick for pick in picks if clears(pick, similarity, margin)]
            if any(pick.outcome != RIGHT for pick in cleared):
                continue
            key = (len(cleared), similarity, margin)
            if cleared and (best is None or key > best[0]):
                best = (key, similarity, margin)
    if best is None:
        return None
    return {"similarity": best[1], "margin": best[2]}


def coverage(picks: list[Pick], similarity: float, margin: float) -> dict:
    """Share of known views a fast path would answer, overall and per view type."""
    by_view: dict[str, list[Pick]] = defaultdict(list)
    for pick in picks:
        if pick.outcome != UNKNOWN:
            by_view[pick.view].append(pick)

    def share(group: list[Pick]) -> dict:
        cleared = sum(clears(pick, similarity, margin) for pick in group)
        return {"known": len(group), "cleared": cleared, "share": round(cleared / len(group), 3) if group else None}

    known = [pick for group in by_view.values() for pick in group]
    return {"overall": share(known), "by_view": {view: share(group) for view, group in sorted(by_view.items())}}


def outcome_stats(picks: list[Pick]) -> dict:
    """Per outcome: count, and the similarity and margin spread (min, median, max)."""

    def spread(values: list[float]) -> dict:
        ordered = sorted(values)
        return {
            "min": round(ordered[0], 4),
            "median": round(ordered[len(ordered) // 2], 4),
            "max": round(ordered[-1], 4),
        }

    stats = {}
    for outcome in (RIGHT, WRONG, UNKNOWN):
        group = [pick for pick in picks if pick.outcome == outcome and pick.rival is not None]
        stats[outcome] = {"count": len(group)}
        if group:
            stats[outcome] |= {
                "similarity": spread([pick.similarity for pick in group]),
                "margin": spread([pick.margin for pick in group]),
            }
    return stats


def cross_check(picks: list[Pick]) -> dict:
    """Leave one seed out: choose on the other seeds, then count what leaks on the one left out.

    A pair that only holds on the data it was chosen from is too tight to ship.
    """
    seeds = sorted({pick.seed for pick in picks})
    checks = {}
    for held in seeds:
        chosen = choose([pick for pick in picks if pick.seed != held])
        left_out = [pick for pick in picks if pick.seed == held]
        if chosen is None:
            checks[str(held)] = {"thresholds": None}
            continue
        leaks = [pick for pick in left_out if pick.outcome != RIGHT and clears(pick, **chosen)]
        checks[str(held)] = {
            "thresholds": chosen,
            "leaks": [
                {"outcome": p.outcome, "view": p.view, "similarity": p.similarity, "margin": p.margin} for p in leaks
            ],
            "coverage": coverage(left_out, **chosen)["overall"],
        }
    return checks


def validate(picks: list[Pick], pairs: list[dict]) -> list[dict]:
    """Pairs fixed in advance, checked on views that played no part in choosing them.

    `bound` is the rule of three: with 0 of N let through, the true rate is below 3/N (95%).
    """
    known = [pick for pick in picks if pick.outcome != UNKNOWN]
    unknown = [pick for pick in picks if pick.outcome == UNKNOWN]
    wrong = [pick for pick in known if pick.outcome == WRONG]
    checks = []
    for pair in pairs:
        leaks = [pick for pick in picks if pick.outcome != RIGHT and clears(pick, **pair)]
        tested = len(wrong) + len(unknown)
        checks.append(
            {
                "pair": pair,
                "leaks": [
                    {"outcome": p.outcome, "view": p.view, "similarity": p.similarity, "margin": p.margin}
                    for p in leaks
                ],
                "wrong_or_unknown_tested": tested,
                "bound": round(3 / tested, 4) if tested and not leaks else None,
                "coverage": coverage(picks, **pair),
            }
        )
    return checks


def summarise(picks: list[Pick]) -> dict:
    seeds = sorted({pick.seed for pick in picks})
    chosen = choose(picks)
    result: dict = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seeds": seeds,
        "outcomes": outcome_stats(picks),
        "by_seed": {str(seed): outcome_stats([pick for pick in picks if pick.seed == seed]) for seed in seeds},
        "thresholds": chosen,
        "cross_check": cross_check(picks) if len(seeds) > 1 else {},
    }
    if chosen:
        result["coverage"] = coverage(picks, **chosen)
        result["coverage_by_seed"] = {
            str(seed): coverage([pick for pick in picks if pick.seed == seed], **chosen) for seed in seeds
        }
    return result


def report(result: dict) -> str:
    lines = [f"ArtLens-1 first picks, seeds {', '.join(map(str, result['seeds']))}", ""]
    lines.append("| Outcome | Views | Similarity min / median / max | Margin min / median / max |")
    lines.append("|---|---|---|---|")
    for outcome, stats in result["outcomes"].items():
        if stats["count"]:
            sim, mar = stats["similarity"], stats["margin"]
            lines.append(
                f"| {outcome} | {stats['count']} | {sim['min']} / {sim['median']} / {sim['max']} "
                f"| {mar['min']} / {mar['median']} / {mar['max']} |"
            )
        else:
            lines.append(f"| {outcome} | 0 | – | – |")
    lines.append("")
    if not result["thresholds"]:
        lines.append("No (similarity, margin) pair lets right picks through without a wrong or unknown one.")
        return "\n".join(lines)
    chosen = result["thresholds"]
    pair = f"similarity >= {chosen['similarity']}, margin >= {chosen['margin']}"
    lines.append(f"Safe pair (0 wrong, 0 unknown on every seed): {pair}")
    lines.append("")
    lines.append("| Seed | Known views cleared |")
    lines.append("|---|---|")
    for seed, cover in result["coverage_by_seed"].items():
        overall = cover["overall"]
        lines.append(f"| {seed} | {overall['cleared']} / {overall['known']} ({percent(overall['share'])}) |")
    lines.append("")
    if result["cross_check"]:
        lines.append("Leave one seed out (choose on the others, test on this one):")
        lines.append("")
        lines.append("| Seed left out | Pair chosen | Wrong or unknown let through | Known views cleared |")
        lines.append("|---|---|---|---|")
        for seed, check in result["cross_check"].items():
            if check["thresholds"] is None:
                lines.append(f"| {seed} | none | – | – |")
                continue
            pair, cover = check["thresholds"], check["coverage"]
            lines.append(
                f"| {seed} | {pair['similarity']} / {pair['margin']} | {len(check['leaks'])} "
                f"| {cover['cleared']} / {cover['known']} |"
            )
        lines.append("")
    lines.append("| View | Known views cleared (all seeds) |")
    lines.append("|---|---|")
    for view, cover in result["coverage"]["by_view"].items():
        lines.append(f"| {view} | {cover['cleared']} / {cover['known']} ({percent(cover['share'])}) |")
    return "\n".join(lines)


def validation_report(checks: list[dict], seeds: list[int]) -> str:
    lines = [f"Fresh check on seed(s) {', '.join(map(str, seeds))} (pairs fixed before these views were seen):", ""]
    lines.append(
        "| Pair (similarity / margin) | Wrong or unknown let through | Known views cleared | 95% bound on leaks |"
    )
    lines.append("|---|---|---|---|")
    for check in checks:
        pair, overall = check["pair"], check["coverage"]["overall"]
        bound = f"< {check['bound']:.1%}" if check["bound"] is not None else "–"
        lines.append(
            f"| {pair['similarity']} / {pair['margin']} | {len(check['leaks'])} of {check['wrong_or_unknown_tested']} "
            f"| {overall['cleared']} / {overall['known']} | {bound} |"
        )
    lines.append("")
    for check in checks:
        pair = check["pair"]
        views = ", ".join(f"{v} {c['cleared']}/{c['known']}" for v, c in check["coverage"]["by_view"].items())
        lines.append(f"- {pair['similarity']} / {pair['margin']} by view: {views}")
    return "\n".join(lines)


def collect(settings: Settings, seeds: list[int], synthetic: int, unknown: int) -> list[Pick]:
    """Every view's pick, prepared exactly as a scan prepares the photo before ArtLens-1.

    Each seed draws its unknown paintings from those no earlier seed used, so no painting is
    counted twice; a seed gets fewer than `unknown` when the folder runs short.
    """
    if not embedding.available(settings):
        raise SystemExit("ArtLens-1 is not loaded; see embedding.py")
    client = index.qdrant(settings)
    groups = duplicates.load_groups(settings)
    with connect(settings) as connection:
        held = {row[0] for row in connection.execute("SELECT id FROM artworks")}
    unknown_ids = {path.stem.replace("-", ":", 1) for path in evaluation.unknown_dir(settings).glob("*.jpg")}
    used: set[str] = set()
    picks = []
    for seed in seeds:
        queries = evaluation.synthetic_queries(settings, synthetic, seed)
        left = len(unknown_ids - held - used)
        if unknown and left < unknown:
            logger.warning("seed %d: only %d unknown paintings left of the %d asked for", seed, left, unknown)
        if unknown and left:
            drawn = evaluation.unknown_queries(settings, min(unknown, left), seed, held | used)
            used |= {expected.split(":", 1)[1] for expected, _, _ in drawn}
            queries += drawn
        for expected, view, image_bytes in queries:
            vector = embedding.embed(settings, search.decode(image_bytes))
            nearest = index.search_embeddings(client, vector, NEIGHBOURS)
            picks.append(read_pick(seed, expected, view, nearest, groups))
        logger.info("seed %d: %d views", seed, len(queries))
    return picks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, nargs="+", default=[41, 13, 29], help="seeds the pairs are chosen on")
    parser.add_argument("--validate", type=int, nargs="*", default=[53], help="fresh seeds, only for checking")
    parser.add_argument(
        "--pair",
        type=float,
        nargs=2,
        default=[0.80, 0.15],
        metavar=("SIMILARITY", "MARGIN"),
        help="a buffered pair to check",
    )
    parser.add_argument("--synthetic", type=int, default=200, metavar="N", help="views of catalogue artworks per seed")
    parser.add_argument("--unknown", type=int, default=200, metavar="N", help="views of unknown paintings per seed")
    arguments = parser.parse_args()
    every_seed = arguments.seeds + arguments.validate
    if len(set(every_seed)) != len(every_seed):
        parser.error("each seed may appear once, and a --validate seed must not be in --seeds")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    settings = Settings()
    every = collect(settings, arguments.seeds + arguments.validate, arguments.synthetic, arguments.unknown)
    picks = [pick for pick in every if pick.seed in arguments.seeds]
    fresh = [pick for pick in every if pick.seed in arguments.validate]
    result = summarise(picks)
    buffered = {"similarity": arguments.pair[0], "margin": arguments.pair[1]}
    pairs = [pair for pair in (result["thresholds"], buffered) if pair]
    result |= {
        "validate_seeds": arguments.validate,
        "validation": validate(fresh, pairs) if fresh else [],
        "picks": [asdict(pick) | {"margin": pick.margin} for pick in every],
    }
    # Saved before the report, so a report problem never loses the measurement.
    out: Path = settings.data_dir / "eval" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-margins.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(report(result))
    if fresh:
        print()
        print(validation_report(result["validation"], arguments.validate))
    print(f"\nwritten to {out}")


if __name__ == "__main__":
    main()
