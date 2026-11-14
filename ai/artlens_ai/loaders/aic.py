"""Art Institute of Chicago: records come from the museum's published bulk file."""

import json
import re
import tarfile
from collections.abc import Iterator
from pathlib import Path

import httpx

from artlens_ai.catalog import LICENCE_CC0, Artist, Artwork
from artlens_ai.images import fetch
from artlens_ai.settings import Settings

DUMP_URL = "https://artic-api-data.s3.amazonaws.com/artic-api-data.tar.bz2"
DUMP_HOSTS = frozenset({"artic-api-data.s3.amazonaws.com"})
MAX_DUMP_BYTES = 1024**3
MAX_RECORD_BYTES = 1024 * 1024
# Flat works only, most recognisable first.
FLAT_TYPES = ["Painting", "Drawing and Watercolor", "Print", "Photograph"]
# The largest width the museum's image server gives for public-domain works (it refuses 2000).
# 843 is its everyday size, but at 843 px a close-up of a detail has too few pixels to match.
IMAGE_WIDTH = 1686
LIFE_YEARS = re.compile(r"(\d{4})\s*[-–]\s*(\d{4})")


def parse(record: dict) -> Artwork | None:
    """Return the artwork only if it is flat, has an image and is released as public domain."""
    if record.get("is_public_domain") is not True or record.get("copyright_notice"):
        return None
    if record.get("artwork_type_title") not in FLAT_TYPES or not record.get("image_id"):
        return None
    artist = None
    if record.get("artist_title"):
        lines = (record.get("artist_display") or "").split("\n")
        bio = lines[-1].strip() if len(lines) > 1 else None
        years = LIFE_YEARS.search(bio or "")
        artist = Artist(
            name=record["artist_title"],
            birth_year=int(years[1]) if years else None,
            death_year=int(years[2]) if years else None,
            bio=bio,
        )
    description = record.get("short_description") or record.get("description")
    # The image server refuses to upscale, so a narrower original is requested at its own width.
    original_width = (record.get("thumbnail") or {}).get("width")
    width = min(IMAGE_WIDTH, original_width) if isinstance(original_width, int) and original_width > 0 else IMAGE_WIDTH
    return Artwork(
        source="aic",
        source_id=str(record["id"]),
        title=record.get("title") or "Untitled",
        source_url=f"https://www.artic.edu/artworks/{record['id']}",
        image_url=f"https://www.artic.edu/iiif/2/{record['image_id']}/full/{width},/0/default.jpg",
        licence=LICENCE_CC0,
        artist=artist,
        date_display=record.get("date_display"),
        medium=record.get("medium_display"),
        dimensions=record.get("dimensions"),
        classification=record["artwork_type_title"],
        description=description,
        # The museum licenses its description text as CC BY 4.0: free to use, with credit.
        description_licence="CC BY 4.0" if description else None,
        credit_line=record.get("credit_line"),
    )


def read_dump(dump: Path) -> list[tuple[bool, Artwork]]:
    """Read every usable artwork from the bulk file, in memory, without unpacking it to disk."""
    found = []
    with tarfile.open(dump, "r|bz2") as archive:
        for member in archive:
            if not (member.isfile() and "/json/artworks/" in member.name and member.name.endswith(".json")):
                continue
            if member.size > MAX_RECORD_BYTES:
                continue
            record = json.load(archive.extractfile(member))
            artwork = parse(record)
            if artwork:
                found.append((bool(record.get("is_boosted")), artwork))
    return found


def load(client: httpx.Client, settings: Settings, limit: int, skip_ids: set[str]) -> Iterator[Artwork]:
    dump = settings.data_dir / "sources" / "artic-api-data.tar.bz2"
    fetch(client, DUMP_URL, dump, DUMP_HOSTS, MAX_DUMP_BYTES)
    # Museum highlights first, then by type, so a small ingest holds the works people know.
    ranked = sorted(read_dump(dump), key=lambda item: (not item[0], FLAT_TYPES.index(item[1].classification)))
    wanted = (artwork for _, artwork in ranked if artwork.id not in skip_ids)
    for _, artwork in zip(range(limit), wanted, strict=False):
        yield artwork
