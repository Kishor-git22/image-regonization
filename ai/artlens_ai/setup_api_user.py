"""Create the read-only database role the API uses.

    uv run python -m artlens_ai.setup_api_user

The API only ever reads the catalog, so it gets a role that cannot write. Ingest keeps
the owner account. Safe to re-run: it refreshes the password and the grants.
"""

import logging

from psycopg import sql

from artlens_ai.db import connect, migrate
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

READABLE_TABLES = ("artworks", "artists", "galleries", "events")


def run(settings: Settings) -> None:
    role = settings.api_postgres_user
    password = settings.api_postgres_password.get_secret_value()
    # Identifiers cannot be bound as parameters, so they are quoted by the driver instead.
    role_name = sql.Identifier(role)
    # The grants name tables that only exist once migrated, so a fresh database is
    # migrated first. Already-applied migrations are skipped, so this is safe to repeat.
    with connect(settings) as connection:
        migrate(connection)
    with connect(settings) as connection:
        connection.autocommit = True
        exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        if exists:
            connection.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(role_name, password))
        else:
            connection.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(role_name, password))
        connection.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(settings.postgres_db), role_name)
        )
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_name))
        for table in READABLE_TABLES:
            connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), role_name))
        # Nothing else, now or later: no INSERT, UPDATE, DELETE or TRUNCATE anywhere.
        connection.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {}").format(role_name)
        )
    logger.info("role %s can read %s and nothing else", role, ", ".join(READABLE_TABLES))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(Settings())


if __name__ == "__main__":
    main()
