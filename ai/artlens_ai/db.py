from pathlib import Path

import psycopg
from pydantic import SecretStr

from artlens_ai.settings import Settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(
    settings: Settings,
    dbname: str | None = None,
    user: str | None = None,
    password: SecretStr | None = None,
) -> psycopg.Connection:
    """Connect as the owner by default, or as another role when one is given."""
    return psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        user=user or settings.postgres_user,
        password=(password or settings.postgres_password).get_secret_value(),
        dbname=dbname or settings.postgres_db,
        connect_timeout=5,
    )


def migrate(connection: psycopg.Connection) -> list[str]:
    """Apply each numbered SQL file once, in order. Returns the names applied by this call."""
    # shortcut: forward-only numbered SQL files; move to Alembic if rollbacks or branches are needed.
    applied_now = []
    with connection.transaction():
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in connection.execute("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            connection.execute(path.read_text())
            connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied_now.append(path.name)
    return applied_now
