# Data services

Qdrant, PostgreSQL and Valkey run in Docker from `docker-compose.yml`. The Python code runs natively, outside Docker, so it can use the Mac's GPU.

```bash
make up      # start and wait until healthy
make down    # stop; data is kept in Docker volumes
```

Both read `.env` from the repository root.

| Service | Image | Port (127.0.0.1 only) | Holds |
|---|---|---|---|
| Qdrant | `qdrant/qdrant:v1.20.0` | 6333 | Vectors: `artworks`, `artwork_words` |
| PostgreSQL | `postgres:16-alpine` | 5433 | Catalog: `artworks`, `artists` |
| Valkey | `valkey/valkey:8-alpine` | 6380 | pHash buckets, scan rate limits |

Ports 5433 and 6380 avoid clashing with a Postgres or Redis already running on the Mac. Nothing is reachable from the network.

## Settings (`.env`)

Copy `.env.example` to `.env` and fill every empty value. Generate each secret with `openssl rand -hex 32`. Never commit `.env`; it is git-ignored.

App installs don't use a setting: each gets its own API key, stored hashed and revocable. Create one with `uv run python -m artlens_ai.api_keys create --label "My iPhone"` (shown once; paste it into the app's Settings). A gallery that adds its artworks gets an **upload key**: `... create --label "Gallery ABC iPad" --gallery 1` (the gallery's id); only such a key can upload, and only to that gallery's events, list them with `... list`, and stop one with `... revoke <id>` (it stops working within 60 s; restart the API to cut it off at once). After `artlens_ai.migrate`, re-run `artlens_ai.setup_api_user` so the API role can read new tables such as `api_keys`; until then the API answers 503.

| Variable | Used for |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` | Owner account, used by ingest and migrations |
| `API_POSTGRES_USER`, `API_POSTGRES_PASSWORD` | Read-only role the API uses; create it with `uv run python -m artlens_ai.setup_api_user` |
| `VALKEY_PASSWORD`, `VALKEY_PORT` | Valkey |
| `QDRANT_API_KEY`, `QDRANT_PORT` | Qdrant |
| `DATA_DIR` | Where images, keypoints and the vocabulary live (default `data`) |
| `INGEST_USER_AGENT` | Sent to museum servers to identify the ingest; no personal details |

## After a reboot

Start the Docker runtime first (`colima start`, or `brew services start colima` once to make it automatic), then `make up`.

## Planned

Caddy for HTTPS, launchd to auto-start the API, Tailscale for phones away from home, nightly backups. Not built yet.
