from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, then from .env. A missing required value stops startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: SecretStr = Field(min_length=32)

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433

    # The API only reads the catalog, so it connects as a role that cannot write.
    api_postgres_user: str = "artlens_api"
    api_postgres_password: SecretStr

    valkey_password: SecretStr
    valkey_host: str = "127.0.0.1"
    valkey_port: int = 6380

    qdrant_url: str = "http://127.0.0.1:6333"


@lru_cache
def get_settings() -> Settings:
    return Settings()
