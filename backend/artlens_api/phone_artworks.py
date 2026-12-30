"""Write every museum artwork's details to one file, so the phone can show a match without signal (#271).

    uv run python -m artlens_api.phone_artworks --out data/models/artlens-artworks.json

Run it where the catalogue database is, then give the file to `artlens_ai.phone_release`. Each entry
is what `/v1/scan` answers for a match on that artwork, cut down to what the app shows. Gallery
uploads are never included. It only reads the database, as the API's own read-only role.
"""

import argparse
import json
import logging
from pathlib import Path

import psycopg
from artlens_ai import db, train
from artlens_ai.settings import Settings

from artlens_api import catalog

logger = logging.getLogger(__name__)

FORMAT = 1
IDS = "SELECT id FROM artworks WHERE source = ANY(%s) AND event_id IS NULL ORDER BY id"
# What mobile/src/api.ts reads. Everything else would only make the download bigger.
ARTWORK_FIELDS = ("id", "title", "date", "medium", "image_url", "source", "source_url", "credit_line")
ARTIST_FIELDS = ("name", "life")


def _artwork(row: dict) -> dict:
    payload = catalog.artwork_payload(row)
    return {field: payload[field] for field in ARTWORK_FIELDS if payload[field]}


def _artist(row: dict) -> dict | None:
    payload = catalog.artist_payload(row)
    return payload and {field: payload[field] for field in ARTIST_FIELDS if payload[field]}


def collect(connection: psycopg.Connection) -> dict[str, dict]:
    """Every museum artwork's match, keyed by id."""
    ids = [row[0] for row in connection.execute(IDS, (list(catalog.MUSEUMS),)).fetchall()]
    # In id order throughout, as a scan lists duplicates, so the same catalogue always gives the same file.
    rows = dict(sorted(catalog.fetch(connection, ids).items()))
    groups: dict[str, list[dict]] = {}
    for row in rows.values():
        if row["duplicate_group"]:
            groups.setdefault(row["duplicate_group"], []).append(row)
    return {
        artwork_id: {
            "artwork": _artwork(row),
            "artist": _artist(row),
            "duplicates": [_artwork(other) for other in groups.get(row["duplicate_group"], []) if other is not row],
        }
        for artwork_id, row in rows.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="the file to write, in the data folder")
    arguments = parser.parse_args()
    try:
        out = train.confine(arguments.out)
    except ValueError as exc:
        parser.error(str(exc))
    if out.exists():
        parser.error(f"{out} exists already; move it away first")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    settings = Settings()
    with db.connect(settings, user=settings.api_postgres_user, password=settings.api_postgres_password) as connection:
        artworks = collect(connection)
    if not artworks:
        raise SystemExit("not written: the catalogue has no museum artworks")
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    body = json.dumps({"format": FORMAT, "artworks": artworks}, ensure_ascii=False, separators=(",", ":"))
    partial.write_text(body, encoding="utf-8")
    partial.rename(out)
    logger.info("wrote %s: %d artworks, %.1f MB", out, len(artworks), out.stat().st_size / 1e6)


if __name__ == "__main__":
    main()
