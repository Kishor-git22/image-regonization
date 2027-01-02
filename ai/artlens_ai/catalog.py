import re
from dataclasses import dataclass

import psycopg

LICENCE_CC0 = "CC0"
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class Artist:
    name: str
    birth_year: int | None = None
    death_year: int | None = None
    nationality: str | None = None
    bio: str | None = None
    wikidata_url: str | None = None

    @property
    def key(self) -> tuple[str, int | None, int | None]:
        """What makes an artist's row unique in the catalog."""
        return self.name, self.birth_year, self.death_year


@dataclass(frozen=True)
class Artwork:
    source: str
    source_id: str
    title: str
    source_url: str
    image_url: str
    licence: str
    artist: Artist | None = None
    date_display: str | None = None
    medium: str | None = None
    dimensions: str | None = None
    classification: str | None = None
    description: str | None = None
    description_licence: str | None = None
    credit_line: str | None = None

    def __post_init__(self) -> None:
        # source_id becomes part of a file name, so it must not be able to leave the image folder.
        if not SAFE_ID.fullmatch(self.source_id):
            raise ValueError(f"unsafe source_id: {self.source_id!r}")

    @property
    def id(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def image_path(self) -> str:
        """Where the image is kept, relative to the data folder."""
        return f"images/{self.source}/{self.source_id}.jpg"


def upsert(connection: psycopg.Connection, artwork: Artwork) -> None:
    """Insert the artwork and its artist, or refresh them if they are already stored."""
    artist_id = None
    if artwork.artist:
        artist = artwork.artist
        artist_id = connection.execute(
            """
            INSERT INTO artists (name, birth_year, death_year, nationality, bio, wikidata_url)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (name, birth_year, death_year) DO UPDATE SET
                nationality = COALESCE(EXCLUDED.nationality, artists.nationality),
                bio = COALESCE(EXCLUDED.bio, artists.bio),
                wikidata_url = COALESCE(EXCLUDED.wikidata_url, artists.wikidata_url)
            RETURNING id
            """,
            (artist.name, artist.birth_year, artist.death_year, artist.nationality, artist.bio, artist.wikidata_url),
        ).fetchone()[0]
    connection.execute(
        """
        INSERT INTO artworks (
            id, source, source_id, title, artist_id, date_display, medium, dimensions, classification,
            description, description_licence, credit_line, source_url, image_url, licence
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            title = EXCLUDED.title, artist_id = EXCLUDED.artist_id, date_display = EXCLUDED.date_display,
            medium = EXCLUDED.medium, dimensions = EXCLUDED.dimensions,
            classification = EXCLUDED.classification, description = EXCLUDED.description,
            description_licence = EXCLUDED.description_licence, credit_line = EXCLUDED.credit_line,
            source_url = EXCLUDED.source_url, image_url = EXCLUDED.image_url, licence = EXCLUDED.licence
        """,
        (
            artwork.id, artwork.source, artwork.source_id, artwork.title, artist_id, artwork.date_display,
            artwork.medium, artwork.dimensions, artwork.classification, artwork.description,
            artwork.description_licence, artwork.credit_line, artwork.source_url, artwork.image_url,
            artwork.licence,
        ),
    )  # fmt: skip
