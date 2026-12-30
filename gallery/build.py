"""Build a local web page of every catalogue artwork, to show on a screen and scan with the phone.

    uv run python -m artlens_ai.gallery

Writes data/gallery/index.html and a small thumbnail per artwork under data/gallery/thumbs.
Serve the data folder on this machine only (see `make gallery`) and open /gallery/.
Safe to re-run: thumbnails that already exist are kept.
"""

import argparse
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from artlens_ai.db import connect
from artlens_ai.settings import Settings
from PIL import Image

logger = logging.getLogger(__name__)

THUMB_SIZE = 320
THUMB_QUALITY = 80
TEMPLATE = Path(__file__).parent / "gallery.html"
DATA_PLACEHOLDER = "/*__ARTWORKS__*/[]"


@dataclass(frozen=True)
class Artwork:
    id: str
    source: str
    title: str
    artist: str
    date: str
    image_path: str | None


def fetch_artworks(connection) -> list[Artwork]:
    rows = connection.execute(
        "SELECT a.id, a.source, a.title, coalesce(p.name, ''), coalesce(a.date_display, ''), a.image_path "
        "FROM artworks a LEFT JOIN artists p ON p.id = a.artist_id ORDER BY a.source, a.id"
    ).fetchall()
    return [Artwork(*row) for row in rows]


def make_thumbnail(source: Path, target: Path) -> bool:
    """Write a small JPEG of source to target. False when the source is missing, unreadable or another format."""
    if target.exists():
        return True
    if not source.is_file():
        return False
    try:
        with Image.open(source, formats=("JPEG", "PNG")) as image:
            image.draft("RGB", (THUMB_SIZE * 2, THUMB_SIZE * 2))
            image.thumbnail((THUMB_SIZE, THUMB_SIZE))
            target.parent.mkdir(parents=True, exist_ok=True)
            image.convert("RGB").save(target, "JPEG", quality=THUMB_QUALITY)
    except OSError as error:
        logger.warning("Could not thumbnail %s: %s", source, error)
        return False
    return True


def entry(artwork: Artwork, data_dir: Path) -> dict:
    """The page's record for one artwork. Paths are relative to the served data folder."""
    image = artwork.image_path
    thumb = f"gallery/thumbs/{artwork.id.replace(':', '/')}.jpg"
    available = bool(image) and make_thumbnail(data_dir / image, data_dir / thumb)
    return {
        "id": artwork.id,
        "source": artwork.source,
        "title": artwork.title,
        "artist": artwork.artist,
        "date": artwork.date,
        "image": image if available else None,
        "thumb": thumb if available else None,
    }


def render(entries: list[dict]) -> str:
    """Embed the records as JSON. '<' is escaped so no title can close the script tag."""
    data = json.dumps(entries, ensure_ascii=False).replace("<", "\\u003c")
    return TEMPLATE.read_text().replace(DATA_PLACEHOLDER, data)


def build(settings: Settings) -> dict[str, int]:
    with connect(settings) as connection:
        artworks = fetch_artworks(connection)
    entries = []
    for number, artwork in enumerate(artworks, 1):
        entries.append(entry(artwork, settings.data_dir))
        if number % 1000 == 0:
            logger.info("%d / %d artworks", number, len(artworks))
    out = settings.data_dir / "gallery" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(entries))
    missing = sum(1 for item in entries if item["image"] is None)
    return {"artworks": len(entries), "missing": missing}


def main() -> None:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    counts = build(Settings())
    logger.info("Wrote the gallery: %(artworks)d artworks, %(missing)d without an image", counts)


if __name__ == "__main__":
    main()
