"""Read artwork and artist records for the scan response."""

import psycopg
from psycopg.rows import dict_row

ARTWORK_QUERY = """
SELECT a.id, a.title, a.date_display, a.medium, a.dimensions, a.classification,
       a.description, a.description_licence, a.credit_line, a.source, a.source_url,
       a.licence, a.image_path, a.duplicate_group, a.part_of, a.palette, a.skeleton_path, a.price,
       ar.name AS artist_name, ar.birth_year, ar.death_year, ar.nationality, ar.bio,
       e.name AS event_name, e.starts_on AS event_starts_on, e.ends_on AS event_ends_on,
       g.name AS gallery_name, g.city AS gallery_city
FROM artworks a
LEFT JOIN artists ar ON ar.id = a.artist_id
LEFT JOIN events e ON e.id = a.event_id
LEFT JOIN galleries g ON g.id = e.gallery_id
WHERE a.id = ANY(%s)
"""

MUSEUMS = {"met": "The Metropolitan Museum of Art", "aic": "Art Institute of Chicago"}


def _life(row: dict) -> str | None:
    birth, death = row["birth_year"], row["death_year"]
    return f"{birth}–{death}" if birth and death else str(birth) if birth else None


def fetch(connection: psycopg.Connection, artwork_ids: list[str]) -> dict[str, dict]:
    """Records for the given ids, keyed by id. Unknown ids are simply absent."""
    if not artwork_ids:
        return {}
    with connection.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(ARTWORK_QUERY, (artwork_ids,)).fetchall()
    return {row["id"]: row for row in rows}


# The other records of an artwork: the same picture, its parts, and the whole it is a part of. Never
# another part of that whole, which shows something else.
RELATED_QUERY = ARTWORK_QUERY.replace(
    "WHERE a.id = ANY(%s)",
    """WHERE a.id <> %(id)s
  AND (a.id = ANY(%(works)s) OR a.duplicate_group = ANY(%(works)s) OR a.part_of = %(work)s)
ORDER BY a.id""",
)


def related(connection: psycopg.Connection, row: dict) -> list[dict]:
    """Every other record of the artwork in `row`, of its parts and of the whole it is a part of."""
    work = row.get("duplicate_group") or row["id"]
    works = [work, row["part_of"]] if row.get("part_of") else [work]
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(RELATED_QUERY, {"id": row["id"], "work": work, "works": works}).fetchall()


def _gallery_extras(row: dict) -> dict:
    """For an artwork uploaded to a gallery event: where it is shown, its colours and its drawing."""
    if row.get("source") != "gallery":
        return {}
    event = None
    if row.get("event_name"):
        event = {
            "name": row["event_name"],
            "gallery": row["gallery_name"],
            "city": row["gallery_city"],
            "starts_on": row["event_starts_on"].isoformat(),
            "ends_on": row["event_ends_on"].isoformat(),
        }
    return {
        "event": event,
        "price": row.get("price"),
        "palette": row.get("palette") or [],
        "skeleton_url": f"/v1/artworks/{row['id']}/skeleton" if row.get("skeleton_path") else None,
    }


def artwork_payload(row: dict) -> dict:
    return _gallery_extras(row) | {
        "id": row["id"],
        "title": row["title"],
        "date": row["date_display"],
        "medium": row["medium"],
        "dimensions": row["dimensions"],
        "image_url": f"/v1/artworks/{row['id']}/image",
        "source": row.get("gallery_name") or MUSEUMS.get(row["source"], row["source"]),
        "source_url": row["source_url"],
        "licence": row["licence"],
        "credit_line": row["credit_line"],
    }


def artist_payload(row: dict) -> dict | None:
    if not row["artist_name"]:
        return None
    return {
        "name": row["artist_name"],
        "life": _life(row),
        "nationality": row["nationality"],
        "bio": row["bio"],
    }


def about(row: dict) -> str | None:
    """The museum's own text, never anything generated.

    Returned as plain text with its licence noted, so the app can credit the museum.
    """
    if not row["description"]:
        return None
    if row["description_licence"] == "CC BY 4.0":
        return f"{row['description']}\n\nText: {MUSEUMS.get(row['source'], row['source'])} (CC BY 4.0)"
    return row["description"]
