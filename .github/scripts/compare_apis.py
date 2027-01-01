"""Send the same photos to two running APIs and compare their answers and times (#531).

    uv run python .github/scripts/compare_apis.py --first http://127.0.0.1:8001 --second http://127.0.0.1:8002

For the API run directly and the API's container on one machine, with the same databases and `data`
folder. The photos are generated from the catalogue, ten of each of the seven view types, and are the
same in every run. Needs a scan key in ARTLENS_API_KEY, in the environment or .env.

Prints a table for docs/container.md. Ends with an error if a match differs, or a scan failed.
"""

import argparse
import statistics
import sys
import time

from network_timing import _api_key

PHOTOS = 70
SEED = 909
# Both APIs count one key's scans together, 60 a minute: two scans every 2.2 s stay under that.
PAUSE_SECONDS = 2.2
# The first scans load models and files, so they are not timed.
WARM_UP = 2


def photos(count: int) -> list[tuple[str, str, bytes]]:
    """(artwork, view type, photo) for each photo to send."""
    from artlens_ai import eval as evaluation
    from artlens_ai.settings import Settings

    return evaluation.synthetic_queries(Settings(), count, SEED)


def answer(body: dict) -> dict:
    """The part of a scan's answer a visitor acts on."""
    return {
        "status": body["status"],
        "artwork": (body.get("artwork") or {}).get("id"),
        "candidates": [each["id"] for each in body.get("candidates") or []],
        "nearest": (body.get("nearest") or {}).get("id"),
        "confidence": body.get("confidence"),
    }


def ask(client, api: str, photo: bytes) -> tuple[dict, float]:
    started = time.perf_counter()
    response = client.post(f"{api}/v1/scan", files={"image": ("scan.jpg", photo, "image/jpeg")})
    took = (time.perf_counter() - started) * 1000
    if response.status_code != 200:
        raise SystemExit(f"{api} answered {response.status_code}; nothing was compared")
    return answer(response.json()), took


def compare(client, apis: tuple[str, str], queries: list, pause: float = PAUSE_SECONDS) -> dict:
    """Both APIs' answers and times for the same photos. They take turns going first."""
    answers: tuple[list, list] = ([], [])
    times: tuple[list, list] = ([], [])
    for number, (_, _, photo) in enumerate(queries):
        if number:
            time.sleep(pause)
        for side in (0, 1) if number % 2 else (1, 0):
            got, took = ask(client, apis[side], photo)
            answers[side].append(got)
            times[side].append(took)
    pairs = list(zip(queries, *answers, strict=True))
    return {
        "photos": len(queries),
        "matches": [sum(each["status"] == "match" for each in side) for side in answers],
        "differing": [(query[0], query[1], first, second) for query, first, second in pairs if first != second],
        "matches_differ": any(
            "match" in (first["status"], second["status"])
            and (first["status"], first["artwork"]) != (second["status"], second["artwork"])
            for _, first, second in pairs
        ),
        "times": [side[WARM_UP:] or side for side in times],
    }


def slowest_5_percent(times: list[float]) -> float:
    return sorted(times)[min(len(times) - 1, int(len(times) * 0.95))]


def report(result: dict) -> str:
    first, second = result["times"]
    lines = [
        f"{result['photos']} generated photos; {result['photos'] - len(result['differing'])} answers the same.",
        "",
        "| | First | Second |",
        "|---|--:|--:|",
        f"| Matches | {result['matches'][0]} | {result['matches'][1]} |",
        f"| Median scan | {statistics.median(first):.0f} ms | {statistics.median(second):.0f} ms |",
        f"| Slowest 5% | {slowest_5_percent(first):.0f} ms | {slowest_5_percent(second):.0f} ms |",
    ]
    lines += [""] * bool(result["differing"])
    lines += [f"- {artwork} ({view}): {one} / {two}" for artwork, view, one, two in result["differing"]]
    lines += ["", "A MATCH DIFFERS" if result["matches_differ"] else "All matches are the same."]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--first", required=True, help="an API's address, for example http://127.0.0.1:8001")
    parser.add_argument("--second", required=True, help="the other API's address")
    parser.add_argument("--photos", type=int, default=PHOTOS)
    arguments = parser.parse_args()
    import httpx

    key = _api_key()
    queries = photos(arguments.photos)
    with httpx.Client(headers={"X-API-Key": key}, timeout=60) as client:
        result = compare(client, (arguments.first.rstrip("/"), arguments.second.rstrip("/")), queries)
    print(report(result))
    sys.exit(1 if result["matches_differ"] else 0)


if __name__ == "__main__":
    main()
