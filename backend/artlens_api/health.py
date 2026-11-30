import httpx
import psycopg
import redis

from artlens_api.config import Settings

TIMEOUT_SECONDS = 2
# What a failed check raises. Anything else is a bug and should surface as a 500.
CHECK_ERRORS = (psycopg.Error, redis.RedisError, httpx.HTTPError, OSError)


def check_postgres(settings: Settings) -> None:
    with psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        user=settings.api_postgres_user,
        password=settings.api_postgres_password.get_secret_value(),
        dbname=settings.postgres_db,
        connect_timeout=TIMEOUT_SECONDS,
    ) as connection:
        connection.execute("SELECT 1")


def check_valkey(settings: Settings) -> None:
    with redis.Redis(
        host=settings.valkey_host,
        port=settings.valkey_port,
        username=settings.valkey_api_user,
        password=settings.valkey_api_password.get_secret_value(),
        socket_timeout=TIMEOUT_SECONDS,
        socket_connect_timeout=TIMEOUT_SECONDS,
    ) as client:
        client.ping()


def check_qdrant(settings: Settings) -> None:
    httpx.get(f"{settings.qdrant_url}/readyz", timeout=TIMEOUT_SECONDS).raise_for_status()


CHECKS = {"postgres": check_postgres, "valkey": check_valkey, "qdrant": check_qdrant}
