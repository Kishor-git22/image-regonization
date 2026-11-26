"""Create, list and revoke the API keys app installs use (one per install).

    uv run python -m artlens_ai.api_keys create --label "Gallery iPad 1"
    uv run python -m artlens_ai.api_keys list
    uv run python -m artlens_ai.api_keys revoke 3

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


def create(connection: psycopg.Connection, label: str) -> tuple[int, str]:
    """Store a new key's hash under `label`; return its id and the key, which is shown only now."""
    label = label.strip()
    if not 1 <= len(label) <= MAX_LABEL:
        raise ValueError(f"the label is 1 to {MAX_LABEL} characters")
    if not label.isprintable():
        raise ValueError("the label can't contain line breaks or control characters")
    key = secrets.token_urlsafe(KEY_BYTES)
    row = connection.execute(
        "INSERT INTO api_keys (label, key_hash) VALUES (%s, %s) RETURNING id", (label, hash_key(key))
    ).fetchone()
    connection.commit()
    # An audit line: the id and label, never the key or its hash.
    logger.info("install access created: id=%s label=%r", row[0], label)
    return row[0], key


def list_keys(connection: psycopg.Connection) -> list[dict]:
    rows = connection.execute("SELECT id, label, created_at, revoked_at FROM api_keys ORDER BY id").fetchall()
    return [{"id": i, "label": label, "created_at": made, "revoked_at": gone} for i, label, made, gone in rows]


def revoke(connection: psycopg.Connection, key_id: int) -> bool:
    """Revoke one key. False if there is no such key or it was already revoked."""
    row = connection.execute(
        "UPDATE api_keys SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING id", (key_id,)
    ).fetchone()
    connection.commit()
    if row is not None:
        logger.info("install access revoked: id=%s", key_id)
    return row is not None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create", help="make a key for one install").add_argument("--label", required=True)
    commands.add_parser("list", help="show every key's id, label and dates (never the key)")
    commands.add_parser("revoke", help="stop one key working").add_argument("id", type=int)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    with connect(Settings()) as connection:
        if arguments.command == "create":
            key_id, key = create(connection, arguments.label)
            print(f"Key {key_id} ({arguments.label.strip()}). Copy it now; it is not shown again:\n{key}")
        elif arguments.command == "list":
            for row in list_keys(connection):
                state = f"revoked {row['revoked_at']:%Y-%m-%d %H:%M}" if row["revoked_at"] else "active"
                print(f"{row['id']:>4}  {row['label']:<40}  created {row['created_at']:%Y-%m-%d}  {state}")
        else:
            print("Revoked." if revoke(connection, arguments.id) else "No active key with that id.")


if __name__ == "__main__":
    main()
