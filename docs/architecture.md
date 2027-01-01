# Architecture

## System

![Diagram: the phone app and the website call the API, where recognition runs. The API uses Qdrant, PostgreSQL, Valkey and the data folder, which the ingest and indexing commands fill with museum images.](diagrams/system.svg)

| Part | Port | Holds |
|---|---|---|
| FastAPI | 8000 | the API, with `artlens_ai` in the same process |
| Qdrant | 6333 | vectors and visual words |
| PostgreSQL | 5433 | artworks, artists |
| Valkey | 6380 | pHash buckets, rate limits |
| `data/` | – | images, keypoints, vocabulary, the ArtLens-1 model |

Ingest and indexing are commands, not services. The diagrams are drawn in `docs/diagrams/*.html`; the `.svg` files are exported from them.

One repository and one backend process. `backend/` (the API) imports `ai/` (recognition) directly, as two packages in one uv workspace. Docker runs only the data services; Python runs natively so it can use the Mac's GPU.

## Ingest

```mermaid
flowchart TD
    A["Museum data file<br>(Met CSV, AIC bulk file)"] --> B["Keep only flat CC0 works<br>with an image"]
    B --> C[("PostgreSQL record<br>(licence, credit line, source link)")]
    C --> D["Download the image<br>(museum hosts only, size-capped, decode-checked)"]
    D --> E["build_index:<br>fingerprint and keypoints"]
    E --> F[Vocabulary]
    F --> G[("Visual words and ArtLens-1<br>vectors in Qdrant")]
```

## Scan

See [ai/README.md](../ai/README.md#how-a-scan-is-decided): ArtLens-1 and pHash fast paths, a shortlist from visual words and ArtLens-1, SIFT + RANSAC proof, then `match`, `candidates` or `no_match`.

Who talks to whom during one scan:

```mermaid
sequenceDiagram
    participant App as App or website
    participant API as API, with recognition
    participant Valkey
    participant Qdrant
    participant Postgres as PostgreSQL
    App->>API: photo and scan key
    API->>Postgres: is the key valid?
    API->>Valkey: under the scan limit?
    API->>Qdrant: ArtLens-1: closest artworks
    opt ArtLens-1 is not very sure
        API->>Valkey: an exact copy (pHash)?
        opt no exact copy
            API->>Qdrant: shortlist from visual words and ArtLens-1
            API->>API: count the points that agree
        end
    end
    API->>Postgres: title, artist and credit line
    API-->>App: match, candidates or no_match
```

## Data model

The tables in PostgreSQL and how they are linked. An artwork without an artist or an event is normal: events are only for artworks that a gallery uploads.

```mermaid
erDiagram
    artists |o--o{ artworks : made
    galleries ||--o{ events : holds
    events |o--o{ artworks : shows
    galleries |o--o{ api_keys : "may upload with"
    artworks {
        text id PK
        bigint artist_id FK
        bigint event_id FK
        text title
        text licence
    }
    team_keys {
        bigint id PK
        text key_hash
    }
    result_keys {
        bigint id PK
        text key_hash
    }
```

**PostgreSQL**
- `artworks`: id, source, source_id, title, artist_id, date_display, medium, dimensions, classification, description, description_licence, credit_line, source_url, image_url, image_path, licence, ingested_at, duplicate_group, part_of. `licence` must be `CC0`, enforced by the database. `duplicate_group` links records of the same artwork. `part_of` links a record that shows only a part of a work to the whole.
- `artists`: id, name, birth_year, death_year, nationality, bio, wikidata_url. Unique per name and life dates.

**Qdrant**
- `artworks`: one point per artwork; `skeleton` (576) and `palette` (32) vectors. The fallback shortlist.
- `artwork_words`: one point per artwork; a sparse tf-idf `words` vector. The shortlist.

**Valkey**
- `phash:{band}:{bits}`: sets of artwork ids; `phash:value`: each artwork's full hash.
- `rate:{hash of the API key}`: scan counts per minute.

**Disk** (`data/`): `images/`, `keypoints/` (one compressed file per artwork), `vocabulary/words.npz`, `sources/`, `eval/`.

## Image sources

Only works the museum itself marks as public domain are stored; both museums also publish copyrighted works, which the loaders drop.

| Source | Status | Access | Licence |
|---|---|---|---|
| The Metropolitan Museum of Art | In use | Open-access CSV + object API | CC0 |
| Art Institute of Chicago | In use | Bulk data file + IIIF images | CC0 (descriptions CC BY 4.0) |
| National Gallery of Art | Planned | CSV on GitHub + IIIF | To verify when added |
| Rijksmuseum | Planned | API + IIIF | To verify when added |

- Every record keeps its source, licence, credit line and link, and results always show the credit.
- The website shows The Met's pictures from the museum's own server. Chicago's server refuses other websites, so the site uses our small copies from the `artlens-pictures` repository on GitHub Pages.
- AIC description text is CC BY 4.0, so it is stored with its own licence and credited.
- Only flat works (paintings, drawings, prints, photographs): matching relies on the geometry of a flat surface.
- Open Art Images is excluded: it has no bulk API or licence terms.

## Tech stack

| Layer | Used |
|---|---|
| API | Python 3.12, uv, FastAPI, Uvicorn, Pydantic |
| Recognition | OpenCV (SIFT, RANSAC), NumPy, our own visual-word vocabulary, ArtLens-1 (fine-tuned DINOv2-small, run with ONNX Runtime) |
| Data | Qdrant 1.20, PostgreSQL 16, Valkey 8 |
| App and website | Expo with vision-camera; plain HTML, CSS and JavaScript on Vercel |
| Runtime | Docker Compose; the public API on an InstaBox server, development on macOS (Colima); the API also as a container image ([container.md](container.md)) |
| Quality | ruff, pytest, pytest-cov, bandit, pip-audit, Semgrep, Gitleaks, pre-commit |
| CI/CD | GitHub Actions, release-please, Dependabot |

Everything is free and open source, except Mintlify: it hosts the public API docs on its free plan and is not open source. No paid hosting, database, AI API or store account.

## Security baseline

- No secrets in git: `.env` is ignored; only `.env.example` is committed.
- Every endpoint except `/health` (this machine only, plus a token when `HEALTH_TOKEN` is set) and the public `/status`, `/status/scans` (ok or degraded, nothing more) and `/live` (today's totals), and `/v1/register` (only when switched on), needs the API key; scans are rate-limited.
- Uploads are size-, type- and dimension-checked and fully decoded; scan images are never stored, unless the visitor chooses to send one (next point).
- A visitor can choose to send one photo that found no match (#494), only while `PHOTO_CONTRIBUTIONS_ENABLED` is on (it is off by default). It needs a yes for each photo. The photo is saved again without its location and other hidden data, in `data/contributions/`, apart from the catalogue and the nightly backups, with only the day and the artwork's name if given: no key, install or address. It is deleted after 90 days, or earlier with a code that only the visitor has. Only the owner can see the photos: a team key must also be marked for it.
- The API reads the catalog through a read-only database role.
- Data services listen on 127.0.0.1 only, each with its own password.
- Errors are generic; logs never hold images, secrets or personal data.
- Dependencies are locked and audited; CI blocks known vulnerabilities, secrets and insecure patterns.
