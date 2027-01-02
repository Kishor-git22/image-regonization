"""Correct the stored descriptions and artists of the Art Institute of Chicago's works.

    uv run python -m artlens_ai.refresh_text            # count what would change, change nothing
    uv run python -m artlens_ai.refresh_text --apply    # change it

An ingest skips works it already has, so a fix in how the museum's text is read never reaches
them. This reads the museum's bulk file again and updates only the description and the artist.
Images, the search index and works from other sources are never touched. Everything happens in
one transaction: a run that stops part-way changes nothing. Safe to re-run.
"""

import argparse
import logging

import httpx
import psycopg

from artlens_ai.catalog import Artist
from artlens_ai.db import connect
from artlens_ai.loaders import aic
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

STORED = """
SELECT id, description, description_licence, artist_id FROM artworks WHERE source = 'aic' ORDER BY id
"""
# An artist who also has works from another source keeps the words already stored.
FIND_ARTIST = """
SELECT id, bio, EXISTS (SELECT 1 FROM artworks WHERE artist_id = artists.id AND source <> 'aic')
FROM artists WHERE name = %s AND birth_year IS NOT DISTINCT FROM %s AND death_year IS NOT DISTINCT FROM %s
"""
ADD_ARTIST = "INSERT INTO artists (name, birth_year, death_year, bio) VALUES (%s, %s, %s, %s) RETURNING id"


def _store_artist(connection: psycopg.Connection, artist: Artist) -> tuple[int, bool]:
    """The id of the artist's row, and whether the bio of a row already there was corrected."""
    row = connection.execute(FIND_ARTIST, artist.key).fetchone()
    if row is None:
        return connection.execute(ADD_ARTIST, (*artist.key, artist.bio)).fetchone()[0], False
    artist_id, bio, shared = row
    if shared or bio == artist.bio:
        return artist_id, False
    connection.execute("UPDATE artists SET bio = %s WHERE id = %s", (artist.bio, artist_id))
    return artist_id, True


def run(settings: Settings, client: httpx.Client, apply: bool) -> dict[str, int]:
    fresh = {artwork.id: artwork for _, artwork in aic.read_dump(aic.dump_file(client, settings))}
    counts = dict.fromkeys(
        ("stored", "not in the file", "descriptions", "artists", "bios", "unused artists removed"), 0
    )
    with connect(settings) as connection:
        artist_ids: dict[tuple, int] = {}
        replaced = set()
        for artwork_id, description, licence, artist_id in connection.execute(STORED).fetchall():
            counts["stored"] += 1
            artwork = fresh.get(artwork_id)
            if artwork is None:
                counts["not in the file"] += 1
                continue
            if (artwork.description, artwork.description_licence) != (description, licence):
                connection.execute(
                    "UPDATE artworks SET description = %s, description_licence = %s WHERE id = %s",
                    (artwork.description, artwork.description_licence, artwork_id),
                )
                counts["descriptions"] += 1
            artist = artwork.artist
            if artist and artist.key not in artist_ids:
                artist_ids[artist.key], corrected = _store_artist(connection, artist)
                counts["bios"] += corrected
            new_id = artist_ids[artist.key] if artist else None
            if new_id != artist_id:
                connection.execute("UPDATE artworks SET artist_id = %s WHERE id = %s", (new_id, artwork_id))
                replaced.add(artist_id)
                counts["artists"] += 1
        counts["unused artists removed"] = connection.execute(
            "DELETE FROM artists WHERE id = ANY(%s)"
            " AND NOT EXISTS (SELECT 1 FROM artworks WHERE artist_id = artists.id)",
            (list(replaced - {None}),),
        ).rowcount
        if not apply:
            connection.rollback()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="store the corrections (default: only count them)")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    with httpx.Client(headers={"User-Agent": settings.ingest_user_agent}, timeout=60, follow_redirects=False) as client:
        counts = run(settings, client, arguments.apply)
    logger.info("%s: %s", "changed" if arguments.apply else "would change, nothing stored", counts)


if __name__ == "__main__":
    main()
