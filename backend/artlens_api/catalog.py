"""Read artwork and artist records for the scan response."""

import psycopg
from psycopg.rows import dict_row

ARTWORK_QUERY = """
SELECT a.id, a.title, a.date_display, a.medium, a.dimensions, a.classification,
       a.description, a.description_licence, a.credit_line, a.source, a.source_url,
       a.licence, a.image_path, a.duplicate_group,
       ar.name AS artist_name, ar.birth_year, ar.death_year, ar.nationality, ar.bio
FROM artworks a
LEFT JOIN artists ar ON ar.id = a.artist_id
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


GROUP_QUERY = ARTWORK_QUERY.replace("WHERE a.id = ANY(%s)", "WHERE a.duplicate_group = ANY(%s) ORDER BY a.id")


def group_members(connection: psycopg.Connection, groups: list[str]) -> dict[str, list[dict]]:
    """Every record in the given duplicate groups, keyed by group."""
    if not groups:
        return {}
    members: dict[str, list[dict]] = {}
    with connection.cursor(row_factory=dict_row) as cursor:
        for row in cursor.execute(GROUP_QUERY, (groups,)).fetchall():
            members.setdefault(row["duplicate_group"], []).append(row)
    return members


def artwork_payload(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "date": row["date_display"],
        "medium": row["medium"],
        "dimensions": row["dimensions"],
        "image_url": f"/v1/artworks/{row['id']}/image",
        "source": MUSEUMS.get(row["source"], row["source"]),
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
