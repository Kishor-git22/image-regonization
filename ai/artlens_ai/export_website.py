"""Write the website's data files from the catalogue and the changelog (#273).

    uv run python -m artlens_ai.export_website                  # into website/data
    uv run python -m artlens_ai.export_website --out some/dir

- catalogue.json: every open-licence (CC0) artwork ArtLens can recognise (it has a stored image
  to match against). For each: id, title, artist, year, medium, kind (the filter it belongs to),
  museum, the museum's page and a small picture. The Met serves its pictures itself. The Art
  Institute of Chicago's server refuses to be shown on other sites, so its pictures are our own
  small copies (CC0 too), made by website_pictures.py and served by GitHub Pages (#559). Nothing
  from gallery uploads, no keys, no file paths, no personal data.
- updates.json: the latest app releases, read from CHANGELOG.md. The KPI workflow rebuilds this one
  with every report, so it stays fresh without anyone running this.

The site shows these as text only, so nothing here is ever treated as HTML.
"""

import argparse
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

from artlens_ai.db import connect
from artlens_ai.release_notes import as_json, clean, updates
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
MUSEUMS = {"met": "The Met", "aic": "Art Institute of Chicago"}
# Museums whose pictures we serve as our own small copies, from the artlens-pictures repository (#559).
COPIED = {"aic"}
COPIES_URL = "https://kishor-git22.github.io/artlens-pictures/"
# The only hosts a museum's own picture or page may point at. The site's CSP allows these and COPIES_URL.
IMAGE_HOSTS = {"images.metmuseum.org"}
PAGE_HOSTS = {"www.metmuseum.org", "www.artic.edu"}
OPEN_LICENCE = "CC0"

# A mixed but steady order, so the page shows both museums from the start.
QUERY = """
SELECT a.id, a.source, a.title, a.date_display, a.medium, a.source_url, a.image_url, ar.name AS artist
FROM artworks a
LEFT JOIN artists ar ON ar.id = a.artist_id
WHERE a.source = ANY(%s) AND a.licence = %s AND a.event_id IS NULL AND a.image_path IS NOT NULL
ORDER BY md5(a.id)
"""


# The website's filters: the museum words its mediums in hundreds of ways, so each work gets one short kind.
# The first of these that matches wins: how a picture was printed or photographed says more than its ink.
KINDS_FIRST = (
    (
        "Photographs",
        r"photo|albumen|daguerreotype|gelatin silver|salted paper|platinum print|carbon print|negative|cyanotype",
    ),
    ("Prints", r"etching|engraving|woodblock|woodcut|lithograph(?!ic crayon)|drypoint|mezzotint|aquatint|\bprint"),
)
# Of these, the one named first in the medium: "Tempera and oil on wood" is tempera.
KINDS_PAINT = (
    ("Oil", r"\boils?\b"),
    ("Tempera", r"\btempera"),
    ("Fresco", r"\bfresco"),
    ("Pastel", r"\bpastel"),
    ("Watercolour", r"watercolou?r|gouache"),
    ("Distemper", r"\bdistemper"),
    ("Lacquer", r"(?<!ribs and )\blacquers?\b(?! box)"),  # the paint, not a lacquered screen, box or fan
)
# Only when no paint is named: "Ink and opaque watercolor on paper" is watercolour.
KINDS_LAST = (("Drawings", r"chalk|graphite|charcoal|cont[eé]\b|metalpoint|silverpoint"), ("Ink", r"\binks?\b"))
OTHER_KIND = "Other"


def kind(medium: str | None) -> str:
    """The website filter an artwork belongs to, from the museum's description of its medium."""
    words = (medium or "").lower()
    # "Oil on beech, with letterpress-printed paper labels" is still an oil painting.
    painted = re.search(r"\boils?\b|\btempera", words)
    for name, pattern in KINDS_FIRST:
        found = re.search(pattern, words)
        if found and not (painted and painted.start() < found.start()):
            return name
    paints = [(found.start(), name) for name, pattern in KINDS_PAINT if (found := re.search(pattern, words))]
    if paints:
        return min(paints)[1]
    return next((name for name, pattern in KINDS_LAST if re.search(pattern, words)), OTHER_KIND)


def thumbnail(image_url: str | None) -> str | None:
    """A smaller copy of the picture on the museum's own server, or None if it isn't one we know."""
    if not image_url or urlsplit(image_url).scheme != "https" or urlsplit(image_url).hostname not in IMAGE_HOSTS:
        return None
    return image_url.replace("/original/", "/web-large/", 1)


def copy_path(artwork_id: str) -> str | None:
    """Where an artwork's small copy lives in the pictures repository: "aic:27992" is aic/27992.webp."""
    source, _, number = artwork_id.partition(":")
    return f"{source}/{number}.webp" if source in COPIED and re.fullmatch(r"[0-9]+", number) else None


def picture(row: dict) -> str | None:
    """The small picture the website shows: our own copy, or the museum's."""
    if row["source"] not in COPIED:
        return thumbnail(row["image_url"])
    path = copy_path(row["id"])
    return COPIES_URL + path if path else None


def museum_page(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.hostname in PAGE_HOSTS else None


def artwork_entry(row: dict) -> dict | None:
    image = picture(row)
    title = clean(row["title"])
    if image is None or title is None or row["source"] not in MUSEUMS:
        return None
    return {
        "id": row["id"],
        "title": title,
        "artist": clean(row["artist"]),
        "date": clean(row["date_display"]),
        "medium": clean(row["medium"]),
        "kind": kind(row["medium"]),
        "museum": MUSEUMS[row["source"]],
        "page": museum_page(row["source_url"]),
        "image": image,
    }


def catalogue(rows: list[dict]) -> list[dict]:
    return [entry for entry in map(artwork_entry, rows) if entry is not None]


def write(out: Path, name: str, data: list[dict]) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    path.write_text(as_json(data), encoding="utf-8")
    return path


def run(settings: Settings, out: Path) -> tuple[int, int]:
    with connect(settings) as connection:
        cursor = connection.execute(QUERY, (list(MUSEUMS), OPEN_LICENCE))
        columns = [column.name for column in cursor.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    artworks = catalogue(rows)
    releases = updates((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    write(out, "catalogue.json", artworks)
    write(out, "updates.json", releases)
    logger.info(
        "website data: %d artworks (%d left out), %d releases", len(artworks), len(rows) - len(artworks), len(releases)
    )
    return len(artworks), len(releases)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "website" / "data")
    run(Settings(), parser.parse_args().out)


if __name__ == "__main__":
    main()
