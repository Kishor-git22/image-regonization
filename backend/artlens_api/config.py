from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, then from .env. A missing required value stops startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # No shared API key: each app install gets its own, stored hashed (artlens_ai.api_keys).

    # No database owner credentials: the API only ever connects as its own limited roles.
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433

    # The API only reads the catalog, so it connects as a role that cannot write. The health
    # check uses it too.
    api_postgres_user: str = "artlens_api"
    api_postgres_password: SecretStr

    # The role artwork uploads write through: it can add artists and artworks, nothing else.
    # Left empty, uploads are switched off. See setup_api_user.
    gallery_postgres_user: str = "artlens_gallery"
    gallery_postgres_password: SecretStr | None = None

    valkey_password: SecretStr
    # The Valkey user the API connects as: only the rate-limit and pHash keys, and only the
    # commands it uses (see infra/docker-compose.yml). Never the admin `default` user.
    valkey_api_user: str = "artlens_api"
    valkey_api_password: SecretStr
    valkey_host: str = "127.0.0.1"
    valkey_port: int = 6380

    qdrant_url: str = "http://127.0.0.1:6333"

    # Feature switch: reduced result images (`?w=` on the image endpoint). See thumbnails.py.
    small_images_enabled: bool = True

    # The interactive API docs (/docs, /redoc, /openapi.json). Off: they list every endpoint to
    # anyone. Turn on with API_DOCS=true for local development only.
    api_docs: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
