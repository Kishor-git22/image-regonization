import ipaddress
import re
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

HEALTH_TOKEN_MIN_LENGTH = 32
# https://<key>@<host>/<project id>: the shape Sentry-compatible services hand out.
GLITCHTIP_DSN = re.compile(
    r"https://[A-Za-z0-9]+@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(?::[0-9]{1,5})?/[0-9]+"
)
ENVIRONMENT_NAME = re.compile(r"[a-z0-9_-]{1,32}")
# Docker's default network on this machine: where Prometheus runs in a container on Linux. No wider:
# other 172.x addresses can be a company's or a cloud's own network.
DOCKER_NETWORK = ipaddress.ip_network("172.17.0.0/16")


CORS_ORIGIN = re.compile(
    r"https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:(?P<port>[0-9]{1,5}))?"
)


class Settings(BaseSettings):
    """Read from the environment, then from .env. A missing required value stops startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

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

    # POST /v1/register: a new app install gets its own scan key with nothing to type (#272).
    # Off unless switched on: it hands out keys without a login, so only where it's wanted.
    registration_enabled: bool = False

    # Visitors may send a photo that found no match (#494). Off until the owner turns it on: every
    # privacy text must describe it first. Deleting a photo, by code or by age, works either way.
    photo_contributions_enabled: bool = False

    # InstaBox behind our own server (#711): answers scans and browsing from a copy, and saves nothing
    # (standby.py). A copy older than this many hours answers nothing either.
    standby: bool = False
    standby_max_age_hours: int = Field(default=168, ge=1, le=720)

    # Websites whose pages may call the API from a browser (CORS), comma-separated exact origins,
    # e.g. https://artlens.dev for the website's dashboard and team pages. Empty: none.
    cors_origins: str = ""

    # The interactive API docs (/docs, /redoc, /openapi.json). Off: they list every endpoint to
    # anyone. Turn on with API_DOCS=true for local development only.
    api_docs: bool = False

    # /health also needs this in an X-Health-Token header when set (#263). Set it wherever a proxy
    # could make outside callers look local (InstaBox). Unset: /health is local-only, as before.
    health_token: SecretStr | None = None

    # Unhandled errors go to GlitchTip when set (#386); empty: nothing is sent. Only https DSNs.
    glitchtip_dsn: SecretStr | None = None
    glitchtip_environment: str = "production"
    # API worker processes (uvicorn --workers): the daily error cap is shared between them.
    api_workers: int = Field(default=1, ge=1, le=64)

    # Prometheus metrics on a private port of their own (#532, see metrics.py). 0: off. The address is
    # this machine's, or on Linux Docker's (172.17.0.1) so a Prometheus container can read it.
    metrics_port: int = Field(default=0, ge=0, le=65535)
    metrics_host: str = "127.0.0.1"

    # When GET /status/scans answers 503, so an uptime monitor sends an email (#374): of the newest scans
    # in these hours (at most 50), more than this share missed, or the slowest 5% took the server longer
    # than this. With fewer scans than the minimum it stays 200. Why these numbers: infra/README.md.
    scan_alert_hours: int = Field(default=24, ge=1, le=168)
    scan_alert_min_scans: int = Field(default=20, ge=5, le=50)
    scan_alert_miss_rate: float = Field(default=0.5, gt=0, le=1)
    scan_alert_p95_ms: int = Field(default=2000, ge=100)

    @field_validator("cors_origins")
    @classmethod
    def _cors_origins_exact_https(cls, value: str) -> str:
        """Only exact https origins: no wildcard, path, port-less http or trailing slash."""
        for origin in filter(None, (part.strip() for part in value.split(","))):
            match = CORS_ORIGIN.fullmatch(origin)
            if not match or (match["port"] is not None and not 1 <= int(match["port"]) <= 65535):
                raise ValueError("CORS_ORIGINS must be exact https origins, e.g. https://example.org")
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [part.strip() for part in self.cors_origins.split(",") if part.strip()]

    @field_validator("glitchtip_dsn", mode="before")
    @classmethod
    def _glitchtip_dsn_https(cls, value: object) -> object:
        if value in (None, ""):
            return None
        text = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        # The message never contains the value: a DSN holds a key.
        if not GLITCHTIP_DSN.fullmatch(text):
            raise ValueError("GLITCHTIP_DSN must be an https DSN, e.g. https://<key>@app.glitchtip.com/<project>")
        return value

    @field_validator("glitchtip_environment")
    @classmethod
    def _glitchtip_environment_plain(cls, value: str) -> str:
        if not ENVIRONMENT_NAME.fullmatch(value):
            raise ValueError("GLITCHTIP_ENVIRONMENT must be 1-32 of a-z, 0-9, _ and -")
        return value

    @field_validator("metrics_port", mode="before")
    @classmethod
    def _metrics_port_empty_is_off(cls, value: object) -> object:
        return 0 if value == "" else value

    @field_validator("metrics_host")
    @classmethod
    def _metrics_host_private(cls, value: str) -> str:
        """Only an address nobody outside this machine can reach, never 0.0.0.0 or the network's."""
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            address = None
        if address is None or not (address.is_loopback or (address.version == 4 and address in DOCKER_NETWORK)):
            raise ValueError("METRICS_HOST must be 127.0.0.1 or Docker's own address, e.g. 172.17.0.1")
        return value

    @field_validator("health_token", mode="before")
    @classmethod
    def _health_token_strong(cls, value: object) -> object:
        if value in (None, ""):
            return None
        text = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        # The messages never contain the value.
        if text != text.strip():
            raise ValueError("HEALTH_TOKEN must not start or end with spaces")
        if len(text) < HEALTH_TOKEN_MIN_LENGTH:
            raise ValueError(f"HEALTH_TOKEN must be at least {HEALTH_TOKEN_MIN_LENGTH} characters")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
