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
