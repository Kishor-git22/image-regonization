from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, then from .env. A missing required value stops the run."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433

    # The read-only role the API uses. Created by setup_api_user.
    api_postgres_user: str = "artlens_api"
    api_postgres_password: SecretStr

    # The role artwork uploads write through: it can add artists and artworks, nothing else.
    # Left empty, uploads are switched off. See setup_api_user.
    gallery_postgres_user: str = "artlens_gallery"
    gallery_postgres_password: SecretStr | None = None

    valkey_password: SecretStr
    valkey_host: str = "127.0.0.1"
    valkey_port: int = 6380

    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr

    data_dir: Path = Path("data")
    ingest_user_agent: str = "artlens-ingest"
