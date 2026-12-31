# ArtLens API

The FastAPI service the phone app talks to. It validates the upload, asks the matcher in [`ai/`](../ai/README.md) which artwork the photo shows, and returns the catalog record.

```bash
uv run uvicorn artlens_api.main:app --port 8000      # from the repository root
```

Rate limits count each caller by its connection address (an IPv6 caller by its /64). Behind a reverse proxy on this machine, uvicorn must trust only that proxy, so add `--forwarded-allow-ips 127.0.0.1`, never `'*'`: otherwise every caller shares one limit, or a forged `X-Forwarded-For` picks its own.

## Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/health` | this machine only, plus `X-Health-Token` when `HEALTH_TOKEN` is set | Reports whether Postgres, Valkey and Qdrant are reachable, and ArtLens-1's status (`model` loaded or missing, `vectors` of `artworks` indexed, `in_use`). Not cached: each call also checks the model file and runs two exact counts in Qdrant. 200 when all services are up, 503 otherwise. Other callers, and a missing or wrong token, get 404 |
| GET | `/status` | anyone | For uptime monitors: `{"status": "ok"}` (200) or `{"status": "degraded"}` (503), nothing more. The checks run at most once every 30 s in each API worker, however many requests arrive |
| GET | `/status/scans` | anyone | For a second uptime monitor (#374): the same two answers, for the scans instead of the services. Degraded when, of the newest 50 scans in the last 24 h, more than half found no match or the slowest 5% took the server over 2 s. Ok with fewer than 20 scans, or when the log can't be read. Worked out at most once every 30 s. Limits: `SCAN_ALERT_*` in `.env`; why these: [infra/README.md](../infra/README.md#scan-alerts-better-stack-free) |
| GET | `/live` | anyone | Today's totals for the website's dashboard: `scans` answered, `match_rate`, `p50_ms`, `p95_ms`, `errors` and the `model` in use. Nothing about a single scan, phone or address. The rate and times are `null` below `min_scans` (20). `errors` are failed scans from callers with a valid key, plus server errors. If the activity log fills up within a day, the day's oldest scans drop out. Worked out at most once every 30 s, however many requests arrive; 503 when the figures can't be read |
| GET | `/updates` | anyone | What is new before a merge (#434), for the dashboard: `checks` (the newest finished CI run on main, only `passed` or `failed`, and when), `release` (the latest, tag and day) and `results` (test results of the last 30 days sent to `/v1/results`). `checks` and `release` come from GitHub's public API without a token, at most once every 5 minutes; while GitHub is down the last good answer stays, or `null` |
| POST | `/v1/results` | `X-Results-Key` | Shows a finished test on the dashboard before it is merged. JSON of at most 8 kB: `kind: test` (speed, and accuracy for generated photos) or `kind: model` (one model's accuracy). Numbers, times and known model names only. 401 for any other key; 409 if newer results are already shown; 422 for unknown fields or impossible values; 30 an hour per key |
| POST | `/v1/register` | `X-Install-Id` (a UUID) | Only when `REGISTRATION_ENABLED=true` (404 otherwise). Gives a new app install its own scan key, `{"api_key": "..."}` (201), shown once. One live key per install: 409 if it already has one, 403 if its key was revoked. Per network 20 an hour, per install 3 an hour, everyone 30 a minute (429 past them); 503 when the rate-limit or key store is down |
| POST | `/v1/scan` | `X-API-Key` | Identify the artwork in a photo |
| GET | `/v1/contributions` | `X-API-Key` | Whether visitors can send a photo that found no match (`open`), and `keep_days` (90) |
| POST | `/v1/contributions` | `X-API-Key` | Only when `PHOTO_CONTRIBUTIONS_ENABLED=true` (404 otherwise). Keeps one photo after the visitor's yes: `image`, `consent=true`, optional `title`. Answers a `code` that deletes it, shown once, and `delete_on` (201). Per key 10 a day, per network 100 a day (429 past them); 503 when the limit store is down or 1,000 photos are stored |
| POST | `/v1/contributions/delete` | `X-API-Key` | Deletes a sent photo with its `code`, also while sending is off. 404 for an unknown code; 20 a minute per key |
| GET | `/v1/team/photos` | `X-Team-Key` that may review photos | The photos visitors sent, oldest first, with counts per reason. `show`: `to_sort` (default), `all` or one reason; `limit` 1–50 (12) after leaving out `skip` (0). An ordinary team key gets 403 |
| GET | `/v1/team/photos/{id}/image` | same | One photo as a JPEG, never cached |
| POST | `/v1/team/photos/{id}/reason` | same | Keeps why it failed: `not_in_catalogue`, `blurry`, `dark`, `glare`, `too_far` or `other` |
| POST | `/v1/team/photos/{id}/delete` | same | Deletes it for good |
| GET | `/v1/artworks/{id}/image` | `X-API-Key` | The stored original image (JPEG). `?w=300`, `600` or `1200` returns a reduced copy, never enlarged; any other width is refused with 422 |

### `POST /v1/scan`

`multipart/form-data`:

| Field | Required | Notes |
|---|---|---|
| `image` | yes | JPEG or PNG, at most 8 MB, each side 64–8000 px |
| `hint` | no | `full`, `partial`, `signature` or `screen` |

Response:

```json
{
  "status": "match",
  "confidence": 0.99,
  "artwork": {
    "id": "met:436535",
    "title": "Wheat Field with Cypresses",
    "date": "1889",
    "medium": "Oil on canvas",
    "dimensions": "73.2 × 93.4 cm",
    "image_url": "/v1/artworks/met:436535/image",
    "source": "The Metropolitan Museum of Art",
    "source_url": "https://www.metmuseum.org/art/collection/search/436535",
    "licence": "CC0",
    "credit_line": "Purchase, The Annenberg Foundation Gift, 1993"
  },
  "artist": { "name": "Vincent van Gogh", "life": "1853–1890", "nationality": "Dutch", "bio": "Dutch, Zundert 1853–1890 Auvers-sur-Oise" },
  "match_region": [[0, 0], [512, 0], [512, 410], [0, 410]],
  "candidates": [],
  "about": null,
  "duplicates": []
}
```

- `status` is `match`, `candidates` (up to 3 artworks to choose from, each with its artist) or `no_match`.
- `match_region` is where the photo sits on the original, as four corners.
- `about` is the museum's own description when it has one. AIC text is CC BY 4.0, so it ends with its credit.
- `duplicates` lists other catalog records of the same artwork: the same image held under two records, or another museum's impression of the same print (the Great Wave is at both AIC and the Met). When the match is a part of a larger work, such as one screen of a pair, it lists the whole; when the match is the whole, it lists its parts. One part never lists another. Empty when there are none. Candidates never show the same artwork twice.

### Errors

| Code | When |
|---|---|
| 401 | Missing or wrong `X-API-Key` |
| 404 | Artwork or its image not found |
| 413 | Upload over 8 MB |
| 415 | Not a JPEG or PNG (checked by file signature, not extension) |
| 422 | Undecodable image, sides out of range, or unknown `hint` |
| 429 | More than 60 scans a minute for this key |

Error bodies are generic: no stack traces or internal details.

## Security

- Every endpoint except `/health`, `/status`, `/status/scans`, `/live`, `/updates` and `/v1/register` (when switched on) needs an API key issued to that install (`artlens_ai.api_keys`). Only SHA-256 hashes are stored; a key is checked by its hash, and the answer is cached for 60 s, so a revoked key stops working within a minute (each API worker keeps its own cache; restart the API to cut a key off at once). If the key store is unreachable, requests get 503 (fail closed).
- `/v1/register` (#272) hands out keys without a login, so it is off unless `REGISTRATION_ENABLED=true`. Its keys are scan-only: the API role may insert only `label` and `key_hash` into `api_keys` (never `gallery_id`, never change or revoke a key), set by `setup_api_user`. Each is labelled `auto: <install id>` and can be revoked on its own (`api_keys revoke`); an install has at most one live key (a unique index, migration 008: a second sign-up gets 409), so revoking it cuts the install off, and an install whose key was revoked gets 403 if it signs up again. Limits are counted per network, then per install, then overall, and fail closed; the overall limit being reached is logged as a warning (`registration: the overall limit`), because real first launches are then refused too. The key is never logged.
- Known limits of self-registration: a modified app can send a new install id each time, so revoking stops one install, not a determined person; and keys are never removed, at most 30 a minute (about 43,000 a day under a sustained flood). App Attest (iPhone) and Play Integrity (Android) are the real fix; until then, watch for the warning above, and keys never used can be revoked in bulk.
- Contributed photos (#494) are off unless `PHOTO_CONTRIBUTIONS_ENABLED=true`. Each is saved again as a JPEG without metadata in `data/contributions/<day>-<id>/`, which only the server's own user can open. The id is a hash of the visitor's code, and the code is never stored or logged. These requests are logged without the phone and its address. The API deletes photos after 90 days: at start and every hour, whether or not the switch is on. If one can't be deleted, the log says so each time, and GlitchTip (when set up) once a day. If the API is stopped for long, start it once or delete the old folders by hand. Only a team key made with `--reviews-photos` can see, sort and delete them, on the website's `/team` page: `uv run python -m artlens_ai.api_keys team create --label "Owner" --reviews-photos`. Make one, for the owner. That mark is read from the database for every request, so revoking the key stops it within seconds.
- Test results (#434) need a **results key** (`api_keys results create`), which can do nothing else. Results keys have their own table (migration 012), so a scan, upload or team key never passes, and with no results key made nobody can send. The key is looked up on every request, so a revoked one stops at once. A result holds no free text. Results are kept in `data/results.json`: the newest 20 test runs and the newest test per model, for 30 days. To take a wrong one down, revoke the key and delete that file. A new model must first be added to `MODELS` in `results.py`.
- `/health` answers only callers on this machine (127.0.0.1, ::1). When `HEALTH_TOKEN` is set (at least 32 characters; required on a public host, #263), it also needs that token in an `X-Health-Token` header, compared in constant time, so a proxy that connects from loopback can't expose it. Without `HEALTH_TOKEN`, a request that carries a proxy header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`) is refused too, so a forgotten token fails closed. Every refusal is the same 404. It checks Postgres as the `artlens_api` role (read-only apart from adding an install's key). The API needs no database owner credentials.
- `/status` is public but says only ok or degraded: never which service is down, why, or anything about ArtLens-1. Its answer is cached for 30 s in each API worker process (so with N workers the checks run up to N times per 30 s) and fails closed (a check that crashes makes it degraded).

### Uptime monitor (free)

On a host that sleeps when idle (InstaBox free, #255), a monitor that calls `/status` keeps it awake and emails you when it is down. In [UptimeRobot](https://uptimerobot.com) (free plan): add an HTTP(s) monitor for `https://<public-url>/status`, interval 5 minutes, alert when the status is not 200.
- Rate limits per API key a minute: 60 scans, 600 reads (images, line drawings, galleries, events), plus the upload limits.
- Request bodies are capped (8 MB per scan, about 80 MB per upload batch) whether or not they declare a `Content-Length`: a declared oversized body is refused before it is read, and a chunked one is stopped with 413 as soon as it passes the limit. Uploads are fully decoded before use. Scan images are never stored.
- Every response carries `X-Content-Type-Options: nosniff`; JSON responses also `Cache-Control: no-store`. Artwork images keep their default caching. HTTPS and HSTS come with the reverse proxy (#163, #59).
- Adding artworks to a gallery event (`POST /v1/events/{id}/artworks`) needs that gallery's **upload key** (`api_keys create --gallery <id>`). Any other key gets 403 before its photos are decoded; a revoked gallery key stops uploading at once.
- Rate limit: 60 scans a minute per key, counted in Valkey under a hash of the key. If Valkey is down, uploads are refused (503), and scans, reads and key lookups keep their limits, counted in the API process's memory for that time. With several API workers each counts on its own, so the limit multiplies by the number of workers during an outage.
- The catalog is read through a **read-only** Postgres role (`artlens_api`), which can only `SELECT` from `artworks` and `artists`.
- The image endpoint takes the file path from the database, never from the request, and refuses any path outside the image folder.

## Error tracking (GlitchTip, free)

Unhandled API errors can go to [GlitchTip](https://glitchtip.com) (#386), so a crash is seen without reading the box's logs. It is off until `GLITCHTIP_DSN` is set. All parts (API, website, app) and the one-time check with the real DSN: [docs/error-tracking.md](../docs/error-tracking.md).

1. Create a free GlitchTip account and a Python project. Copy its DSN.
2. On the box, put it in `.env` yourself as `GLITCHTIP_DSN=…` (never in git or chat), then restart the API. Only `https://` DSNs are accepted; a wrong one stops the API at start-up, and the message never shows the value.
3. Check it with `uv run python -m artlens_api.errors --test`: one test error should appear in GlitchTip.

What is sent: only unhandled exceptions (not logged errors, and not expected 5xx answers such as a 503 while Valkey is down), with the error type and message, the stack trace's file, function and line (no source lines), the request's method and path (no host, no query string), and the `Content-Type`, `Content-Length`, `Accept` and `User-Agent` headers. Never sent: API, team or health keys, any other header, cookies, query strings, request bodies or photos, IP addresses, user details, local variables, tags, breadcrumbs, traces or sessions. The SDK is told not to collect them, and `errors.scrub` then rebuilds each event from that allowlist and replaces URL credentials, query strings, long tokens and IP addresses inside error messages with `[redacted]`.

The free plan allows 1,000 events a month, so at most 30 errors a day are sent (about 900 a month), shared between the API workers: set `API_WORKERS` to the number of uvicorn workers (default 1). Each worker counts its own share, and a restart starts a fresh count, so an API that keeps crashing at start-up can send more. Turn it off by emptying `GLITCHTIP_DSN` and restarting.

Repeats are grouped before they are sent: the same error (its type and the file and function it was raised in) goes out at most once an hour, and the next one that does carries `repeats_dropped`, the number held back. Repeats never use up the daily cap, so a bug that fails on every scan still leaves room for other errors.

**Before setting the DSN (privacy, #328):** GlitchTip stores these events outside the box. Read its terms and its [data processing agreement](https://glitchtip.com/legal/data-processing-agreement) (DPA) first; the list above is everything our reports hold. The DPA is part of the terms and applies automatically, with nothing to sign. While `GLITCHTIP_DSN` is empty, nothing is sent. Self-hosting GlitchTip is the alternative if the DPA is not acceptable.

## API docs

`/docs`, `/redoc` and `/openapi.json` are off (404): they list every endpoint to anyone. For local development set `API_DOCS=true` in `.env` and restart the API; never on a server others can reach.

## Activity log

Every request under `/v1/` writes one line to the console and to `data/logs/api.log` (rotated at 5 MB, 3 old files kept):

```
2026-11-12 16:40:02 device=new install=3f2a9c1e-… model="iPhone 13" app=1.0.0 ip=192.168.68.105
2026-11-12 16:40:03 event=scan result=match artwork=met:436535 status=200 ms=342 install=3f2a9c1e-… …
2026-11-12 16:40:09 event=error reason="wrong API key" path=scan status=401 ms=2 key=none install=3f2a9c1e-… …
```

**Client IP addresses.** Each `device=` line records the caller's IP address (personal data). The log rotates at 5 MB with 3 old files kept, so it holds at most about 20 MB: how long that is depends on traffic, not on a date. To remove the addresses, delete `data/logs/api.log*` while the API is stopped. The same lines also go to the console, so wherever the console output is kept holds them too.

- `device=new` appears the first time a phone is seen since the API started.
- `event=scan` gives the result (`match`, `candidates` or `no_match`) and the matched artwork.
- `photo=` on a scan line says what the photo was like, in numbers only, so a failed scan can be explained:

  | Name | Meaning |
  |---|---|
  | `w`, `h` | Width and height in pixels, as received. The app shrinks and compresses the photo before sending it, so this is not the camera's own size |
  | `kb` | File size |
  | `sharp` | How crisp it is, at the size the matcher uses. Low means blurred, or an artwork with little texture. Noise raises it, so a grainy dim photo can look crisp |
  | `light` | How far the light spans, out of 255. Under 150 is dim, flat or washed out, or an artwork that is dark or pale itself |
  | `points` | Details found in the photo as it came |
  | `closest` | The most details that agreed with one artwork, in any try. The retries find their own details, so it can be more than `points`. A look-alike, such as the same mount, can score high and still be refused. 0 means nothing agreed: a poor photo, the right artwork missing from the shortlist, or an artwork ArtLens doesn't have |

  No number explains a failure alone: read them together. A scan ArtLens-1 is very sure about has no `points` or `closest`, because it doesn't need them.
- `event=error` gives a plain reason: wrong API key, photo too large, not a JPEG or PNG, photo unreadable, too many scans, artwork not found, or server error. `key=ok` means the caller's API key had been accepted.

The phone sends its model, app version and a random per-install ID (`X-Device-Model`, `X-App-Version`, `X-Install-Id`). These are labels only and grant no access. They are cut to 48 allow-listed characters, so a header can't forge or split a log line. The photo, the API key and the phone's own name are never logged.

Watch it live with `tail -f data/logs/api.log`.

## Settings

Read from the environment or `.env` at startup. A missing value stops the service. Feature switch: `SMALL_IMAGES_ENABLED` (default `true`; `false` ignores `?w=` and always serves the original). Variables: `POSTGRES_DB`, `POSTGRES_HOST`, `POSTGRES_PORT`, `API_POSTGRES_USER`, `API_POSTGRES_PASSWORD`, `VALKEY_PASSWORD`, `VALKEY_API_USER` (default `artlens_api`), `VALKEY_API_PASSWORD`, `VALKEY_HOST`, `VALKEY_PORT`, `QDRANT_URL`. See [infra/README.md](../infra/README.md).

## Code

| File | Role |
|---|---|
| `artlens_api/main.py` | Routes, upload validation, API key check, response building |
| `artlens_api/keys.py` | Per-install API key lookup by hash, with a short cache |
| `artlens_api/catalog.py` | Reads artwork and artist records; builds the response fields |
| `artlens_api/ratelimit.py` | Per-key scan limit |
| `artlens_api/activity.py` | The activity log |
| `artlens_api/thumbnails.py` | Reduced result images (`?w=`), cached in memory |
| `artlens_api/health.py` | Service reachability checks |
| `artlens_api/config.py` | Settings |

## Tests

```bash
uv run pytest backend/tests                          # no services needed
ARTLENS_INTEGRATION=1 uv run pytest backend/tests    # also the real services
```
