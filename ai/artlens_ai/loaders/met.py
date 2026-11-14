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
    for object_id in candidate_ids(csv_path):
        if produced >= limit:
            return
        if f"met:{object_id}" in skip_ids:
            continue
        time.sleep(REQUEST_DELAY_SECONDS)
        try:
            response = client.get(OBJECT_URL.format(object_id))
            response.raise_for_status()
        except httpx.HTTPError as exc:
            # One missing or failing record must not stop a long ingest; the next run retries it.
            logger.warning("met object %s skipped: %s", object_id, type(exc).__name__)
            continue
        artwork = parse(response.json())
        if artwork:
            produced += 1
            yield artwork
