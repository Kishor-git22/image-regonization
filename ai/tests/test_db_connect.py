"""Owner connections need the owner's credentials; other roles don't."""

import pytest
from artlens_ai import db
from artlens_ai.settings import Settings
from pydantic import SecretStr


def settings(**owner):
    return Settings(
        _env_file=None, postgres_db="d", api_postgres_password="a", valkey_password="v", qdrant_api_key="q", **owner
    )


def test_settings_load_without_the_owner_credentials():
    loaded = settings()
    assert loaded.postgres_user is None
    assert loaded.postgres_password is None


@pytest.mark.parametrize("owner", [{}, {"postgres_user": "owner"}, {"postgres_password": "p"}])
def test_an_owner_connection_without_its_credentials_fails_clearly(monkeypatch, owner):
    monkeypatch.setattr(db.psycopg, "connect", lambda **_: pytest.fail("tried to connect"))
    with pytest.raises(db.OwnerCredentialsMissing, match="POSTGRES_PASSWORD"):
        db.connect(settings(**owner))


def test_another_role_connects_without_the_owner_credentials(monkeypatch):
    used = {}
    monkeypatch.setattr(db.psycopg, "connect", lambda **kwargs: used.update(kwargs))
    db.connect(settings(), user="artlens_api", password=SecretStr("a"))
    assert (used["user"], used["password"]) == ("artlens_api", "a")


def test_the_owner_connects_when_its_credentials_are_set(monkeypatch):
    used = {}
    monkeypatch.setattr(db.psycopg, "connect", lambda **kwargs: used.update(kwargs))
    db.connect(settings(postgres_user="owner", postgres_password="p"))
    assert (used["user"], used["password"]) == ("owner", "p")
