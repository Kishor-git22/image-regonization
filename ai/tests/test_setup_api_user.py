"""Privileges for the database roles are built only from an allow-list, never from strings."""

import pytest
from artlens_ai.setup_api_user import ALLOWED_PRIVILEGES, GALLERY_GRANTS, privileges_sql


def test_the_gallery_role_is_only_given_allowed_privileges():
    for privileges in GALLERY_GRANTS.values():
        assert set(privileges) <= ALLOWED_PRIVILEGES
    assert "UPDATE" not in ALLOWED_PRIVILEGES and "DELETE" not in ALLOWED_PRIVILEGES


def test_allowed_privileges_become_sql():
    assert privileges_sql(("SELECT", "INSERT")).as_string(None) == "SELECT, INSERT"


@pytest.mark.parametrize(
    "privileges",
    [(), ("UPDATE",), ("SELECT", "DELETE"), ("ALL",), ("SELECT; DROP TABLE artworks",), ("select",)],
)
def test_anything_else_is_refused(privileges):
    with pytest.raises(ValueError):
        privileges_sql(privileges)


class RecordingConnection:
    """Stands in for a database connection: records each statement as the SQL it would run."""

    def __init__(self, existing_roles=()):
        self.existing_roles = set(existing_roles)
        self.statements: list[str] = []
        self._last = None
        self.autocommit = False

    def execute(self, query, params=None):
        if isinstance(query, str):  # the pg_roles lookup
            self._last = params[0] if params and params[0] in self.existing_roles else None
            return self
        self.statements.append(query.as_string(None))
        return self

    def fetchone(self):
        return (1,) if self._last else None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_a_new_role_is_created_and_an_existing_one_altered():
    from artlens_ai.setup_api_user import _login_role

    fresh = RecordingConnection()
    _login_role(fresh, "artlens_api", "secret")
    assert fresh.statements == ["""CREATE ROLE "artlens_api" WITH LOGIN PASSWORD 'secret'"""]

    known = RecordingConnection(existing_roles={"artlens_api"})
    _login_role(known, "artlens_api", "secret")
    assert known.statements == ["""ALTER ROLE "artlens_api" WITH LOGIN PASSWORD 'secret'"""]


def test_a_password_with_quotes_is_a_quoted_literal_never_sql():
    from artlens_ai.setup_api_user import _login_role

    connection = RecordingConnection()
    _login_role(connection, "artlens_api", "pa'ss; DROP")
    assert connection.statements == ["""CREATE ROLE "artlens_api" WITH LOGIN PASSWORD 'pa''ss; DROP'"""]


def test_run_revokes_then_grants_each_gallery_table_exactly_its_privileges(monkeypatch):
    from artlens_ai import setup_api_user
    from artlens_ai.settings import Settings

    connection = RecordingConnection()
    monkeypatch.setattr(setup_api_user, "connect", lambda _settings: connection)
    monkeypatch.setattr(setup_api_user, "migrate", lambda _connection: [])
    settings = Settings(
        _env_file=None,
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        api_postgres_password="a",
        gallery_postgres_password="g",
        valkey_password="v",
        qdrant_api_key="q",
    )
    setup_api_user.run(settings)
    gallery = f'"{settings.gallery_postgres_user}"'
    gallery_grants = [s for s in connection.statements if s.startswith("GRANT") and s.endswith(f"TO {gallery}")]
    gallery_grants = [s for s in gallery_grants if " ON DATABASE " not in s and " ON SCHEMA " not in s]
    assert gallery_grants == [
        f'GRANT {", ".join(privileges)} ON "{table}" TO {gallery}' for table, privileges in GALLERY_GRANTS.items()
    ]
    for table in GALLERY_GRANTS:
        revoke = connection.statements.index(f'REVOKE ALL ON "{table}" FROM {gallery}')
        grant = next(
            i
            for i, s in enumerate(connection.statements)
            if s.startswith("GRANT") and f'ON "{table}" TO {gallery}' in s
        )
        assert revoke < grant


def test_the_api_role_can_only_add_an_install_key_label_and_hash(monkeypatch):
    """#272: self-registration writes through the API role. Only label and key_hash: never
    gallery_id (no upload keys), never UPDATE or DELETE (no changing or revoking keys)."""
    from artlens_ai import setup_api_user
    from artlens_ai.settings import Settings

    connection = RecordingConnection()
    monkeypatch.setattr(setup_api_user, "connect", lambda _settings: connection)
    monkeypatch.setattr(setup_api_user, "migrate", lambda _connection: [])
    settings = Settings(
        _env_file=None,
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        api_postgres_password="a",
        valkey_password="v",
        qdrant_api_key="q",
    )
    setup_api_user.run(settings)
    api = f'"{settings.api_postgres_user}"'
    table_grants = [
        s
        for s in connection.statements
        if s.startswith("GRANT") and s.endswith(f"TO {api}") and " ON DATABASE " not in s and " ON SCHEMA " not in s
    ]
    writes = [s for s in table_grants if not s.startswith("GRANT SELECT ")]
    assert writes == [f'GRANT INSERT ("label", "key_hash") ON api_keys TO {api}']
    assert all("gallery_id" not in s and "UPDATE" not in s and "DELETE" not in s for s in connection.statements)
