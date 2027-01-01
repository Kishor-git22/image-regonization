"""Create the database roles the API uses.

    uv run python -m artlens_ai.setup_api_user

- The API role: scans and the galleries map only ever read. Its one write: a new app install's
  key (POST /v1/register), and only the label and hash columns, so it can never make a
  gallery upload key, change a key or revoke one.
- The gallery role, when GALLERY_POSTGRES_PASSWORD is set: artwork uploads to gallery
  events. It can add artists and artworks, and cannot change or delete anything.

Ingest keeps the owner account. Safe to re-run: it refreshes the passwords and the grants.
"""

import logging

from psycopg import sql

from artlens_ai.db import connect, migrate
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

# api_keys: to check the key each request sends (only hashes are stored there).
READABLE_TABLES = ("artworks", "artists", "galleries", "events", "api_keys", "team_keys", "result_keys")

# The API role's only write: these columns of api_keys, for a self-registered install's key.
# gallery_id is left out on purpose: such keys can never upload.
API_KEY_INSERT_COLUMNS = ("label", "key_hash")

# Table -> privileges for the gallery role: it only ever adds.
GALLERY_GRANTS = {
    "galleries": ("SELECT",),
    "events": ("SELECT",),
    "artists": ("SELECT", "INSERT"),
    "artworks": ("SELECT", "INSERT"),
}
# The only privileges a role here may be given. Keywords can't be bound as parameters, so each
# is checked against this list before it becomes SQL.
ALLOWED_PRIVILEGES = frozenset({"SELECT", "INSERT"})


def privileges_sql(privileges: tuple[str, ...]) -> sql.Composed:
    """`SELECT, INSERT` as SQL, refusing anything not in ALLOWED_PRIVILEGES."""
    unknown = [p for p in privileges if p not in ALLOWED_PRIVILEGES]
    if not privileges or unknown:
        raise ValueError(f"privileges must be among {sorted(ALLOWED_PRIVILEGES)}, got {list(privileges)}")
    return sql.SQL(", ").join(sql.SQL(p) for p in privileges)


def _login_role(connection, role: str, password: str) -> sql.Identifier:
    role_name = sql.Identifier(role)
    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    statement = "ALTER ROLE {} WITH LOGIN PASSWORD {}" if exists else "CREATE ROLE {} WITH LOGIN PASSWORD {}"
    connection.execute(sql.SQL(statement).format(role_name, sql.Literal(password)))
    return role_name


def _base_grants(connection, settings: Settings, role_name: sql.Identifier) -> None:
    connection.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(settings.postgres_db), role_name)
    )
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role_name))
    # Nothing on tables created later unless granted here.
    connection.execute(
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {}").format(role_name)
    )


def run(settings: Settings) -> None:
    # The grants name tables that only exist once migrated, so a fresh database is
    # migrated first. Already-applied migrations are skipped, so this is safe to repeat.
    with connect(settings) as connection:
        migrate(connection)
    with connect(settings) as connection:
        connection.autocommit = True
        role = settings.api_postgres_user
        # Identifiers cannot be bound as parameters, so they are quoted by the driver instead.
        role_name = _login_role(connection, role, settings.api_postgres_password.get_secret_value())
        _base_grants(connection, settings, role_name)
        for table in READABLE_TABLES:
            connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), role_name))
        connection.execute(
            sql.SQL("GRANT INSERT ({}) ON api_keys TO {}").format(
                sql.SQL(", ").join(sql.Identifier(column) for column in API_KEY_INSERT_COLUMNS), role_name
            )
        )
        logger.info(
            "role %s can read %s, and add an install's key (%s) and nothing else",
            role,
            ", ".join(READABLE_TABLES),
            ", ".join(API_KEY_INSERT_COLUMNS),
        )

        if settings.gallery_postgres_password is None:
            logger.info("GALLERY_POSTGRES_PASSWORD is not set: no gallery role, uploads stay off")
            return
        gallery = settings.gallery_postgres_user
        gallery_name = _login_role(connection, gallery, settings.gallery_postgres_password.get_secret_value())
        _base_grants(connection, settings, gallery_name)
        for table, privileges in GALLERY_GRANTS.items():
            connection.execute(sql.SQL("REVOKE ALL ON {} FROM {}").format(sql.Identifier(table), gallery_name))
            connection.execute(
                sql.SQL("GRANT {} ON {} TO {}").format(privileges_sql(privileges), sql.Identifier(table), gallery_name)
            )
        logger.info("role %s can add artists and artworks and change nothing", gallery)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(Settings())


if __name__ == "__main__":
    main()
