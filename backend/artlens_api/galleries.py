"""Read galleries and their events for the app's map."""

import psycopg

GALLERIES_QUERY = """
SELECT g.id, g.name, g.city, g.latitude, g.longitude,
       EXISTS (SELECT 1 FROM events e WHERE e.gallery_id = g.id AND e.ends_on >= CURRENT_DATE) AS has_events
FROM galleries g
ORDER BY g.name
"""

GALLERY_QUERY = "SELECT id, name, city, latitude, longitude FROM galleries WHERE id = %s"

EVENTS_QUERY = """
SELECT e.id, e.name, e.description, e.starts_on, e.ends_on,
       (SELECT count(*) FROM artworks a WHERE a.event_id = e.id) AS artwork_count
FROM events e
WHERE e.gallery_id = %s
ORDER BY e.starts_on, e.id
"""


def gallery_payload(row: tuple) -> dict:
    gallery_id, name, city, latitude, longitude = row[:5]
    return {"id": gallery_id, "name": name, "city": city, "latitude": latitude, "longitude": longitude}


def list_galleries(connection: psycopg.Connection) -> list[dict]:
    """Every gallery; `has_events` marks those with an event running now or later."""
    rows = connection.execute(GALLERIES_QUERY).fetchall()
    return [gallery_payload(row) | {"has_events": bool(row[5])} for row in rows]


def gallery_events(connection: psycopg.Connection, gallery_id: int) -> dict | None:
    """The gallery and all its events, oldest first. None when there is no such gallery."""
    gallery = connection.execute(GALLERY_QUERY, (gallery_id,)).fetchone()
    if gallery is None:
        return None
    events = [
        {
            "id": event_id,
            "name": name,
            "description": description,
            "starts_on": starts_on.isoformat(),
            "ends_on": ends_on.isoformat(),
            "artwork_count": artwork_count,
        }
        for event_id, name, description, starts_on, ends_on, artwork_count in connection.execute(
            EVENTS_QUERY, (gallery_id,)
        ).fetchall()
    ]
    return {"gallery": gallery_payload(gallery), "events": events}
