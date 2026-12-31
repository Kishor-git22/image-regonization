from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, then from .env. A missing required value stops the run."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The database owner: needed by migrations and the catalog tools, never by the API.
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None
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

    # ArtLens-1 crop vectors in the shortlist, for zoomed and partial photos (#268). false: whole
    # image only, as before, without rebuilding anything.
    crop_embeddings: bool = True

    # ArtLens-1 answers a scan on its own when it is very sure (#269). false: every scan is proven
    # by SIFT + RANSAC, as before.
    fast_path: bool = True

    # One more try for a photo taken from far to the side, when nothing else was a sure match
    # (#377). Needs ArtLens-1. false: no extra try, so a miss is a little faster.
    steep_angle: bool = True
