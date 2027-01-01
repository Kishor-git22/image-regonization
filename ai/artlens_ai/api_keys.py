"""Create, list and revoke the API keys app installs use (one per install).

    uv run python -m artlens_ai.api_keys create --label "My iPhone"
    uv run python -m artlens_ai.api_keys create --label "Gallery ABC iPad" --gallery 1
    uv run python -m artlens_ai.api_keys list
    uv run python -m artlens_ai.api_keys revoke 3
    uv run python -m artlens_ai.api_keys team create --label "Priya"
    uv run python -m artlens_ai.api_keys team create --label "Owner" --reviews-photos
    uv run python -m artlens_ai.api_keys team list
    uv run python -m artlens_ai.api_keys team revoke 2
    uv run python -m artlens_ai.api_keys results create --label "Test Mac"
    uv run python -m artlens_ai.api_keys results list
    uv run python -m artlens_ai.api_keys results revoke 1

A key made with --gallery belongs to that gallery and is the only kind that can upload
artworks, and only to that gallery's events. Every other key can scan but never upload.

A team key (#304) is for one team member and opens only the /v1/team/* endpoints. It lives in its
own table, so it can never scan or upload, and no install key can open the team endpoints. Only a
key made with --reviews-photos can see, sort and delete the photos visitors chose to send (#494).

A results key (#434) is for the computer that runs the tests. It can only send test results to the
dashboard (POST /v1/results). It has its own table too, so no other key can send results.

A new key is printed once and never stored: only its SHA-256 hash is. That is enough here
because each key is 256 random bits, not a password a person chose.
"""

import argparse
import hashlib
import logging
import secrets

import psycopg

from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

KEY_BYTES = 32
MAX_LABEL = 100


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _clean_label(label: str) -> str:
    label = label.strip()
    if not 1 <= len(label) <= MAX_LABEL:
        raise ValueError(f"the label is 1 to {MAX_LABEL} characters")
    if not label.isprintable():
        raise ValueError("the label can't contain line breaks or control characters")
    return label


def create(connection: psycopg.Connection, label: str, gallery_id: int | None = None) -> tuple[int, str]:
    """Store a new key's hash under `label`, for `gallery_id` if given (an upload key); return its
    id and the key, which is shown only now."""
    label = _clean_label(label)
    if gallery_id is not None and (
        gallery_id < 1 or connection.execute("SELECT 1 FROM galleries WHERE id = %s", (gallery_id,)).fetchone() is None
    ):
        raise ValueError(f"there is no gallery {gallery_id}")
    key = secrets.token_urlsafe(KEY_BYTES)
    row = connection.execute(
        "INSERT INTO api_keys (label, key_hash, gallery_id) VALUES (%s, %s, %s) RETURNING id",
        (label, hash_key(key), gallery_id),
    ).fetchone()
    connection.commit()
    # An audit line: the id, label and gallery, never the key or its hash.
    logger.info("install access created: id=%s label=%r gallery=%s", row[0], label, gallery_id)
    return row[0], key


def list_keys(connection: psycopg.Connection) -> list[dict]:
    rows = connection.execute(
        "SELECT id, label, gallery_id, created_at, revoked_at FROM api_keys ORDER BY id"
    ).fetchall()
    return [
        {"id": i, "label": label, "gallery_id": gallery, "created_at": made, "revoked_at": gone}
        for i, label, gallery, made, gone in rows
    ]


def revoke(connection: psycopg.Connection, key_id: int) -> bool:
    """Revoke one key. False if there is no such key or it was already revoked."""
    row = connection.execute(
        "UPDATE api_keys SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING id", (key_id,)
    ).fetchone()
    connection.commit()
    if row is not None:
        logger.info("install access revoked: id=%s", key_id)
    return row is not None


def create_team_key(connection: psycopg.Connection, label: str, reviews_photos: bool = False) -> tuple[int, str]:
    """Store a new team key's hash under `label` (a person's name), able to open visitors' photos
    only with `reviews_photos`; return its id and the key, which is shown only now."""
    label = _clean_label(label)
    key = secrets.token_urlsafe(KEY_BYTES)
    row = connection.execute(
        "INSERT INTO team_keys (label, key_hash, reviews_photos) VALUES (%s, %s, %s) RETURNING id",
        (label, hash_key(key), reviews_photos),
    ).fetchone()
    connection.commit()
    logger.info("team access created: id=%s label=%r reviews_photos=%s", row[0], label, reviews_photos)
    return row[0], key


def list_team_keys(connection: psycopg.Connection) -> list[dict]:
    rows = connection.execute(
        "SELECT id, label, reviews_photos, created_at, revoked_at FROM team_keys ORDER BY id"
    ).fetchall()
    return [
        {"id": i, "label": label, "reviews_photos": photos, "created_at": made, "revoked_at": gone}
        for i, label, photos, made, gone in rows
    ]


def revoke_team_key(connection: psycopg.Connection, key_id: int) -> bool:
    """Revoke one team key. False if there is no such key or it was already revoked."""
    row = connection.execute(
        "UPDATE team_keys SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING id", (key_id,)
    ).fetchone()
    connection.commit()
    if row is not None:
        logger.info("team access revoked: id=%s", key_id)
    return row is not None


def create_result_key(connection: psycopg.Connection, label: str) -> tuple[int, str]:
    """Store a new results key's hash under `label`; return its id and the key, which is shown only now."""
    label = _clean_label(label)
    key = secrets.token_urlsafe(KEY_BYTES)
    row = connection.execute(
        "INSERT INTO result_keys (label, key_hash) VALUES (%s, %s) RETURNING id", (label, hash_key(key))
    ).fetchone()
    connection.commit()
    logger.info("results access created: id=%s label=%r", row[0], label)
    return row[0], key


def list_result_keys(connection: psycopg.Connection) -> list[dict]:
    rows = connection.execute("SELECT id, label, created_at, revoked_at FROM result_keys ORDER BY id").fetchall()
    return [{"id": i, "label": label, "created_at": made, "revoked_at": gone} for i, label, made, gone in rows]


def revoke_result_key(connection: psycopg.Connection, key_id: int) -> bool:
    """Revoke one results key. False if there is no such key or it was already revoked."""
    row = connection.execute(
        "UPDATE result_keys SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING id", (key_id,)
    ).fetchone()
    connection.commit()
    if row is not None:
        logger.info("results access revoked: id=%s", key_id)
    return row is not None


def _results(connection: psycopg.Connection, arguments: argparse.Namespace) -> None:
    if arguments.results_command == "create":
        try:
            key_id, key = create_result_key(connection, arguments.label)
        except ValueError as exc:
            raise SystemExit(f"Not created: {exc}.") from exc
        print(f"Results key {key_id} ({arguments.label.strip()}). Copy it now; it is not shown again:\n{key}")
    elif arguments.results_command == "list":
        for row in list_result_keys(connection):
            state = f"revoked {row['revoked_at']:%Y-%m-%d %H:%M}" if row["revoked_at"] else "active"
            print(f"{row['id']:>4}  {row['label']:<40}  created {row['created_at']:%Y-%m-%d}  {state}")
    else:
        print("Revoked." if revoke_result_key(connection, arguments.id) else "No active results key with that id.")


def _team(connection: psycopg.Connection, arguments: argparse.Namespace) -> None:
    if arguments.team_command == "create":
        try:
            key_id, key = create_team_key(connection, arguments.label, arguments.reviews_photos)
        except ValueError as exc:
            raise SystemExit(f"Not created: {exc}.") from exc
        print(f"Team key {key_id} ({arguments.label.strip()}). Copy it now; it is not shown again:\n{key}")
    elif arguments.team_command == "list":
        for row in list_team_keys(connection):
            state = f"revoked {row['revoked_at']:%Y-%m-%d %H:%M}" if row["revoked_at"] else "active"
            photos = "  reviews photos" if row["reviews_photos"] else ""
            print(f"{row['id']:>4}  {row['label']:<40}  created {row['created_at']:%Y-%m-%d}  {state}{photos}")
    else:
        print("Revoked." if revoke_team_key(connection, arguments.id) else "No active team key with that id.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="make a key for one install")
    make.add_argument("--label", required=True)
    make.add_argument("--gallery", type=int, help="the gallery id this upload key belongs to")
    commands.add_parser("list", help="show every key's id, label and dates (never the key)")
    commands.add_parser("revoke", help="stop one key working").add_argument("id", type=int)
    team = commands.add_parser("team", help="keys for team members (the team endpoints)")
    team_commands = team.add_subparsers(dest="team_command", required=True)
    make_team = team_commands.add_parser("create", help="make a key for one team member")
    make_team.add_argument("--label", required=True)
    make_team.add_argument(
        "--reviews-photos", action="store_true", help="this key can also see the photos visitors chose to send"
    )
    team_commands.add_parser("list", help="show every team key's id, label and dates (never the key)")
    team_commands.add_parser("revoke", help="stop one team key working").add_argument("id", type=int)
    results = commands.add_parser("results", help="keys for sending test results to the dashboard")
    results_commands = results.add_subparsers(dest="results_command", required=True)
    results_commands.add_parser("create", help="make a key for one test computer").add_argument(
        "--label", required=True
    )
    results_commands.add_parser("list", help="show every results key's id, label and dates (never the key)")
    results_commands.add_parser("revoke", help="stop one results key working").add_argument("id", type=int)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    with connect(Settings()) as connection:
        if arguments.command == "team":
            _team(connection, arguments)
        elif arguments.command == "results":
            _results(connection, arguments)
        elif arguments.command == "create":
            try:
                key_id, key = create(connection, arguments.label, arguments.gallery)
            except ValueError as exc:
                raise SystemExit(f"Not created: {exc}.") from exc
            kind = f"upload key for gallery {arguments.gallery}" if arguments.gallery else "scan key"
            print(f"Key {key_id} ({arguments.label.strip()}, {kind}). Copy it now; it is not shown again:\n{key}")
        elif arguments.command == "list":
            for row in list_keys(connection):
                state = f"revoked {row['revoked_at']:%Y-%m-%d %H:%M}" if row["revoked_at"] else "active"
                gallery = f"gallery {row['gallery_id']}" if row["gallery_id"] else "scan only"
                print(
                    f"{row['id']:>4}  {row['label']:<40}  {gallery:<12}  created {row['created_at']:%Y-%m-%d}  {state}"
                )
        else:
            print("Revoked." if revoke(connection, arguments.id) else "No active key with that id.")


if __name__ == "__main__":
    main()
