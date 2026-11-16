"""The Met: the open-access CSV picks the works, and the object API supplies each image link."""

import csv
import logging
import re
import time
from collections.abc import Iterator
from pathlib import Path

import httpx

from artlens_ai.catalog import LICENCE_CC0, Artist, Artwork
from artlens_ai.images import fetch
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

CSV_URL = "https://media.githubusercontent.com/media/metmuseum/openaccess/master/MetObjects.csv"
CSV_HOSTS = frozenset({"media.githubusercontent.com"})
MAX_CSV_BYTES = 1024**3
OBJECT_URL = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{}"
# The Met allows 80 requests a second. This stays far below it.
REQUEST_DELAY_SECONDS = 0.2
# The Met's API sits behind bot protection (Imperva): after about 80 quick requests it answers
# 403 for a while, usually under a minute (measured 16 Nov 2026). On 14 Nov the loader kept
# asking during the block, so it never lifted: about 13,000 refusals in an hour. So on a refusal
# the loader pauses and retries the same object, and stops only if the Met keeps refusing.
REFUSAL_STATUSES = frozenset({403, 429})
REFUSAL_PAUSE_SECONDS = 60
MAX_PAUSES_IN_A_ROW = 3
# Other errors (server errors, network) in a row. A 404 is the Met answering that an object is
# gone, so it is skipped and never counts: it must not stop every later run at the same place.
MAX_FAILURES_IN_A_ROW = 20
# Flat works only, most recognisable first.
FLAT_TYPES = ["Paintings", "Drawings", "Prints", "Photographs"]
YEAR = re.compile(r"\d{4}")


def _year(value: str | None) -> int | None:
    match = YEAR.match(value or "")
    return int(match[0]) if match else None


def candidate_ids(csv_path: Path) -> list[str]:
    """Object IDs of flat, public-domain works: highlights first, then by type."""
    ranked = []
    with csv_path.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            kind = row["Classification"].split("|")[0]
            if row["Is Public Domain"] == "True" and kind in FLAT_TYPES:
                ranked.append((row["Is Highlight"] != "True", FLAT_TYPES.index(kind), row["Object ID"]))
    return [object_id for _, _, object_id in sorted(ranked)]


def parse(record: dict) -> Artwork | None:
    """Return the artwork only if the API itself confirms public domain and gives an image."""
    if record.get("isPublicDomain") is not True or not record.get("primaryImageSmall"):
        return None
    artist = None
    if record.get("artistDisplayName"):
        artist = Artist(
            name=record["artistDisplayName"],
            birth_year=_year(record.get("artistBeginDate")),
            death_year=_year(record.get("artistEndDate")),
            nationality=record.get("artistNationality") or None,
            bio=record.get("artistDisplayBio") or None,
            wikidata_url=record.get("artistWikidata_URL") or None,
        )
    return Artwork(
        source="met",
        source_id=str(record["objectID"]),
        title=record.get("title") or "Untitled",
        source_url=record.get("objectURL") or f"https://www.metmuseum.org/art/collection/search/{record['objectID']}",
        # The full image when there is one: close-ups need the detail. Stored at most 2000 px.
        image_url=record.get("primaryImage") or record["primaryImageSmall"],
        licence=LICENCE_CC0,
        artist=artist,
        date_display=record.get("objectDate") or None,
        medium=record.get("medium") or None,
        dimensions=record.get("dimensions") or None,
        classification=record.get("classification") or None,
        credit_line=record.get("creditLine") or None,
    )


def load(client: httpx.Client, settings: Settings, limit: int, skip_ids: set[str]) -> Iterator[Artwork]:
    csv_path = settings.data_dir / "sources" / "MetObjects.csv"
    fetch(client, CSV_URL, csv_path, CSV_HOSTS, MAX_CSV_BYTES)
    produced = 0
    failures_in_a_row = 0
    pauses_in_a_row = 0
    for object_id in candidate_ids(csv_path):
        if produced >= limit:
            return
        if f"met:{object_id}" in skip_ids:
            continue
        while True:
            time.sleep(REQUEST_DELAY_SECONDS)
            outcome, value = _get_record(client, object_id)
            if outcome != "refused":
                break
            if pauses_in_a_row >= MAX_PAUSES_IN_A_ROW:
                logger.error(
                    "the Met is still refusing requests (%s) after %d pauses of %d s; stopping, try again later",
                    _reason(value),
                    pauses_in_a_row,
                    REFUSAL_PAUSE_SECONDS,
                )
                return
            pauses_in_a_row += 1
            logger.warning(
                "the Met refused met object %s (%s); pausing %d s", object_id, _reason(value), REFUSAL_PAUSE_SECONDS
            )
            time.sleep(REFUSAL_PAUSE_SECONDS)
        pauses_in_a_row = 0
        if outcome == "failed":
            # One failing record must not stop a long ingest; the next run retries it.
            failures_in_a_row += 1
            logger.warning("met object %s skipped: %s", object_id, _reason(value))
            if failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                logger.error(
                    "the Met failed %d requests in a row (last: %s); stopping, try again later",
                    failures_in_a_row,
                    _reason(value),
                )
                return
            continue
        failures_in_a_row = 0
        if outcome == "missing":
            logger.info("met object %s is not in the API (HTTP 404); skipped", object_id)
            continue
        artwork = parse(value)
        if artwork:
            produced += 1
            yield artwork


def _get_record(client: httpx.Client, object_id: str) -> tuple[str, object]:
    """("ok", record), ("missing", None), ("refused", error) or ("failed", error)."""
    try:
        response = client.get(OBJECT_URL.format(object_id))
        if response.status_code == 404:
            return "missing", None
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return ("refused" if exc.response.status_code in REFUSAL_STATUSES else "failed"), exc
    except httpx.HTTPError as exc:
        return "failed", exc
    try:
        return "ok", response.json()
    except ValueError as exc:
        # Bot protection can answer 200 with an HTML page instead of the record: a refusal. Any
        # other unreadable body is a broken record, skipped so it cannot stop every later run.
        is_page = response.headers.get("content-type", "").startswith("text/html")
        return ("refused" if is_page else "failed"), exc


def _reason(exc: Exception) -> str:
    """The HTTP status when there is one (403, 429, 503...), so a refusal can be told from a gap."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, ValueError):
        return "an answer that is not JSON"
    return type(exc).__name__
