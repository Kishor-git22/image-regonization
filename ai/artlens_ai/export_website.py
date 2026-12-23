"""Write the website's data files from the catalogue and the changelog (#273).

    uv run python -m artlens_ai.export_website                  # into website/data
    uv run python -m artlens_ai.export_website --out some/dir

- catalogue.json: every open-licence (CC0) artwork ArtLens can recognise (it has a stored image
  to match against), from museums whose image servers let other websites show their pictures:
  today The Met only. The Art Institute of Chicago's server refuses to be shown on other sites,
  so its artworks are left out (their images are CC0 too; showing them would need our own
  copies). For each: id, title, artist, year, medium, kind (the filter it belongs to), museum, the
  museum's page and a small picture served by the museum itself. Nothing from gallery uploads,
  no keys, no file paths, no personal data.
- updates.json: the latest app releases, read from CHANGELOG.md.

The site shows these as text only, so nothing here is ever treated as HTML.
"""

import argparse
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
# Museums whose image server lets other websites show its pictures (checked in a browser, #273).
MUSEUMS = {"met": "The Met"}
# The only hosts a picture or museum link may point at: the site's CSP allows these and no other.
IMAGE_HOSTS = {"images.metmuseum.org"}
PAGE_HOSTS = {"www.metmuseum.org"}
OPEN_LICENCE = "CC0"
MAX_TEXT = 300
MAX_UPDATES = 10

QUERY = """
SELECT a.id, a.source, a.title, a.date_display, a.medium, a.source_url, a.image_url, ar.name AS artist
FROM artworks a
LEFT JOIN artists ar ON ar.id = a.artist_id
WHERE a.source = ANY(%s) AND a.licence = %s AND a.event_id IS NULL AND a.image_path IS NOT NULL
ORDER BY a.id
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


def museum_page(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.hostname in PAGE_HOSTS else None


def clean(text: str | None) -> str | None:
    """Plain, single-line text, cut to MAX_TEXT characters. Never HTML: the site inserts it as text."""
    if text is None:
        return None
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return flat[:MAX_TEXT] or None


def artwork_entry(row: dict) -> dict | None:
    picture = thumbnail(row["image_url"])
    title = clean(row["title"])
    if picture is None or title is None or row["source"] not in MUSEUMS:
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
        "image": picture,
    }


def catalogue(rows: list[dict]) -> list[dict]:
    return [entry for entry in map(artwork_entry, rows) if entry is not None]


RELEASE = re.compile(r"^## \[(?P<version>[0-9]+\.[0-9]+\.[0-9]+)\]\([^)]*\) \((?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})\)$")
SECTION = re.compile(r"^### (?P<name>.+)$")
ITEM = re.compile(r"^\* (?P<text>.+)$")
# Links, commit hashes and issue references are left out: the page shows the change itself.
LINK = re.compile(r"\s*\(\[[0-9a-f]{7}\]\([^)]*\)\)|,?\s*closes \[#[0-9]+\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")
SHOWN_SECTIONS = {
    "Features": "new",
    "Bug Fixes": "fix",
    "Performance": "improvement",
    "Performance Improvements": "improvement",
}


def updates(changelog: str, limit: int = MAX_UPDATES) -> list[dict]:
    """The latest releases from a release-please CHANGELOG.md: version, date and what changed."""
    releases: list[dict] = []
    section = None
    for line in changelog.splitlines():
        if match := RELEASE.match(line):
            if len(releases) == limit:
                break
            releases.append({"version": match["version"], "date": match["date"], "changes": []})
            section = None
        elif match := SECTION.match(line):
            section = match["name"].strip()
        elif (match := ITEM.match(line)) and releases and section in SHOWN_SECTIONS:
            text = clean(LINK.sub(lambda m: m.group(1) or "", match["text"]).replace("**", ""))
            if text and text not in {c["text"] for c in releases[-1]["changes"]}:
                releases[-1]["changes"].append({"kind": SHOWN_SECTIONS[section], "text": text})
    return releases


def write(out: Path, name: str, data: list[dict]) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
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
