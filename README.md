# ArtLens

[![CI](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml)
[![Release](https://github.com/Kishor-git22/image-regonization/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/releases)
![Images: CC0 open access](https://img.shields.io/badge/images-CC0%20open%20access-blue)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

Point your phone camera at any artwork (full view, angled, zoomed in, partial, on a screen, or just the signature) and ArtLens shows the full original image, where your photo sits on it, and the artist's details.

- **Platforms:** iOS + Android (React Native / Expo dev build)
- **Approach:** image retrieval (embeddings + vector search + geometric verification), not a classifier. New artworks are added without retraining.
- **Honest answers:** every scan returns `match`, `candidates` (pick 1 of 3) or `no_match`. The app never forces a guess.
- **Deployment:** everything runs locally (Mac or home server). GitHub holds code only.
- **Cost:** free and open-source tools only. No paid hosting, database, API or store account.
- **Shape:** one repo and one backend process (a modular monolith).
- **Our own AI:** every model weight is trained by us, from scratch, only on the open museum images. No pretrained model and no outside AI service. See [section 4](#4-tech-stack).

> **Status:** scanning works end to end, with no trained model. **10 088** CC0 works from The Met and AIC are indexed. Measured on 400 synthetic views at that size: **full 99%**, angled 94%, screen photo 88%, partial 64%, zoomed 16%; overall 72%, up from 44% before visual words. 3 wrong answers in 400, two of them duplicate records in the museum's own catalog. p95 77 ms. Zoomed and partial views are the weak spot, and real photos have not been measured yet. The full plan is in [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md).

---

## Contents

1. [How it works](#1-how-it-works)
2. [High-level design (HLD)](#2-high-level-design-hld)
3. [Low-level design (LLD)](#3-low-level-design-lld)
4. [Tech stack](#4-tech-stack)
5. [Image sources](#5-image-sources)
6. [Prerequisites](#6-prerequisites)
7. [Local setup](#7-local-setup)
8. [Running on iOS and Android](#8-running-on-ios-and-android)
9. [Local deployment](#9-local-deployment)
10. [Roadmap](#10-roadmap)
11. [Repository layout](#11-repository-layout-planned)
12. [Licences and security](#12-licences-and-security)

---

## 1. How it works

**At ingest (once per artwork)** the backend builds a *fingerprint* of the artwork from many simulated "phone views":

| Signal | What it captures | Used for | Built? |
|---|---|---|---|
| Skeleton descriptor (576 floats) | Edge strength and direction over an 8x8 grid, from lightness only | Fallback shortlist, used only until a vocabulary exists | ✓ |
| Colour palette (32 floats) | 8 dominant colours in Lab space | Soft tie-breaker only | ✓ |
| pHash (64-bit) | Exact or near-exact digital copies | Millisecond fast path | ✓ |
| SIFT keypoints | Local features | The proof, and the match region | ✓ |
| **Visual words** (4 096-word vocabulary) | Each SIFT keypoint mapped to its nearest learned "word"; an artwork becomes a sparse tf-idf vector of its words | **The shortlist.** A zoomed or cropped photo shares local patches with the artwork, so it shares words | ✓ |
| ArtLens-Net view vectors | Our own model | A possible further shortlist signal | planned |
| ~~Tile vectors~~ | Skeleton of each 2x2 / 4x4 tile | Tried and **rejected**: made partial and angled views worse (see the master plan) | ✗ |
| Signature crop vector | The look of the artist's signature | Signature-only scans | planned |

**At scan time** the phone sends a frame, the server builds the same fingerprint for it, searches, then *proves* the match with keypoint geometry. No single vector is guaranteed to be unique. The SIFT + RANSAC inlier check is what makes the answer exact.

---

## 2. High-level design (HLD)

### System view

```
 ┌──────────── Phone (Expo app) ────────────┐
 │ vision-camera · auto-capture when sharp  │
 │ on-device ArtLens-Net (optional prefilter)│
 │ history kept on the phone only           │
 └──────────────────┬───────────────────────┘
                    │ HTTPS (LAN / Tailscale)
                    ▼
 ┌──────────── Mac / home server ────────────────────────────────┐
 │ Caddy :443 ──► FastAPI :8000  (native, uses Mac GPU via MPS)  │
 │                 ├─► ArtLens-Net (our own model) · SIFT +      │
 │                 │           RANSAC · skeleton · pHash         │
 │                 ├─► Qdrant :6333      (vectors)               │
 │                 ├─► PostgreSQL :5433  (artworks, artists)     │
 │                 ├─► Valkey :6380      (pHash LSH, scan cache) │
 │                 └─► Disk              (images, keypoints)     │
 │ Ingest worker ──► disk images + keypoints, Qdrant, Postgres   │
 └───────────────────────────────────────────────────────────────┘
```

### Ingest flow

```
 Museum APIs/CSV (Met · NGA · AIC · Rijksmuseum)
        │  metadata + licence + IIIF URL
        ▼
 IIIF download 768px ──► local disk ──► PostgreSQL record
        │
        ▼  Multi-view generator
   full · 2x2 crops · 4x4 tiles · zoom 0.6x / 0.35x
   tilt ±12% · rotate 12° · "photo of a screen" (glare, cast, JPEG)
        │
        ▼  Fingerprint
   ┌──────────────┬──────────────┬──────────┬────────┬────────────┐
   │ ArtLens ~27  │ Skeleton 528 │ Palette  │ pHash  │ SIFT       │
   │ view vectors │ edge+orient. │ 8 Lab 32 │ 256bit │ keypoints  │
   └──────┬───────┴──────┬───────┴────┬─────┴───┬────┴─────┬──────┘
          ▼              ▼            ▼         ▼          ▼
   Qdrant views   Qdrant works  Qdrant works  Valkey LSH  disk .npz
        │
        ▼  By-products
   Curator text + artist facts ──► PostgreSQL
   Synthetic views of every artwork ──► ArtLens-Net training set
```

### Scan flow (target p95 < 1.5 s)

```
 Phone camera ─► auto-capture ─► POST /v1/scan (image, edge_vec, hint)
        ▼
 Rectify frame/screen ─► query fingerprint              ~60 ms
        │
        ├─► pHash LSH in Valkey ── hit + verified ──► MATCH  (~5 ms)
        ▼
 SIFT keypoints ─► visual words ─► sparse search in Qdrant (top 50)
        ▼
 SIFT + RANSAC on top 10 ─► inliers + region
        ▼
 ┌─────────┬──────────────┬──────────────────────────────┐
 │ MATCH   │ CANDIDATES   │ NO_MATCH ─► signature path   │
 │         │ (pick 1 of 3)│ signature crop → sig vectors │
 └────┬────┴──────────────┴──────────────────────────────┘
      ▼ only on a verified match
 PostgreSQL record ─► "About this work": the museum's curator text,
                      or a template built from the record
      ▼
 App: full original image · highlighted region · artist · museum credit
```

Timings are design estimates, not measurements.

---

## 3. Low-level design (LLD)

### Modules

The API and the AI code are two Python packages in one uv workspace. The API imports the AI package directly, so there is one backend process and no internal HTTP hop.

**`backend/artlens_api/` (built)**

| Module | Responsibility |
|---|---|
| `main.py` | FastAPI app: `/health`, `/v1/scan`, API-key check, upload validation |
| `config.py` | Settings from the environment. A missing or weak value stops startup |
| `health.py` | Reachability checks for Postgres, Valkey and Qdrant |

**`ai/artlens_ai/` (planned)**

| Module | Responsibility |
|---|---|
| `fingerprint.py` | Multi-view generator, ArtLens-Net embeddings, skeleton descriptor, Lab palette, pHash, SIFT keypoints |
| `index.py` | Qdrant collection setup (named vectors, scalar quantization), upserts, Valkey pHash LSH buckets |
| `search.py` | Query fingerprint, pHash fast path, grouped vector search, RRF fusion, rerank, SIFT + RANSAC verification, status decision |
| `signature.py` | Corner detection, signature-crop embeddings, signature vector search |
| `describer.py` | Curator text lookup, with a template fallback |
| `model/` | ArtLens-Net: architecture, contrastive training loop, exports for the server and the phone |
| `eval.py` | recall@1 / recall@5 and latency per view type on the phone test set |

**`ai/artlens_ai/` (built)**

| Module | Responsibility |
|---|---|
| `fingerprint.py` | pHash, skeleton descriptor, Lab palette, SIFT keypoints |
| `views.py` | Synthetic phone-like views: zoom, tilt, crop, glare, colour cast, screen photo |
| `index.py` | Qdrant collection, pHash buckets in Valkey, keypoints on disk |
| `verify.py` | SIFT matching, RANSAC homography, inlier count and match region |
| `vocabulary.py` | Visual words: RootSIFT, k-means vocabulary, tf-idf weights. Trained on our own artworks |
| `search.py` | The match / candidates / no_match decision |
| `build_index.py` | Fingerprint every stored artwork, train the vocabulary, store every artwork's words. Resumable |
| `eval.py` | Measure recall, false matches and latency per view type |
| `setup_api_user.py` | Create the read-only database role the API uses |
| `ingest.py` | The ingest command. Safe to stop and re-run |
| `loaders/met.py`, `loaders/aic.py` | Read each museum's published data, keeping only flat CC0 works that have an image |
| `catalog.py` | The `Artwork` and `Artist` shapes, and inserts that are safe to repeat |
| `images.py` | Image downloader: host allowlist, size cap, and a decode check before keeping a file |
| `db.py`, `migrations/` | Connection helper and numbered SQL migrations, applied once each |
| `settings.py` | Settings from the environment |

### API: `POST /v1/scan`

Request (`multipart/form-data`, with the `X-API-Key` header):

| Field | Type | Notes |
|---|---|---|
| `image` | JPEG/PNG | Required. Max 8 MB, each side 64–8000 px, checked by magic bytes and a full decode |
| `edge_vec` | float32[] | Optional on-device ArtLens-Net vector (arrives in Phase 4) |
| `hint` | enum | Optional: `full`, `partial`, `signature`, `screen` |

Response:

```json
{
  "status": "match",
  "confidence": 0.94,
  "artwork": {
    "id": "met:436535",
    "title": "Wheat Field with Cypresses",
    "date": "1889",
    "medium": "Oil on canvas",
    "image_url": "/v1/images/met:436535",
    "source": "The Metropolitan Museum of Art",
    "licence": "CC0"
  },
  "artist": { "name": "Vincent van Gogh", "life": "1853–1890", "bio": "..." },
  "match_region": [[x1, y1], [x2, y2], [x3, y3], [x4, y4]],
  "candidates": [],
  "about": "Curator text or a template (only when status = match)"
}
```

`status` is one of `match`, `candidates` or `no_match`. `candidates` holds up to 3 entries when the status is not `match`.

Errors: `401` missing or wrong API key · `413` over 8 MB · `415` not a JPEG or PNG · `422` undecodable image, bad dimensions or unknown `hint` · `429` more than 60 scans a minute.

`GET /v1/artworks/{id}/image` serves the stored original, and also needs the API key.

### Storage

**Qdrant**

| Collection | Points | Vectors | Built? |
|---|---|---|---|
| `artworks` | 1 per artwork | `skeleton` (576), `palette` (32) | ✓ |
| `artwork_words` | 1 per artwork | `words`: a **sparse** tf-idf vector over the 4 096-word vocabulary. The shortlist | ✓ |
| `signatures` | 0–2 per artwork | `sig` (crop embedding) | planned |

Every point carries `artwork_id` in its payload. Use scalar quantization (int8) at scale.
Keypoints live outside Qdrant, as one compressed file per artwork under `data/keypoints/`.

**PostgreSQL**

- `artworks` (id, source, source_id, title, artist_id, date_display, medium, dimensions, classification, description, description_licence, credit_line, source_url, image_url, image_path, licence, ingested_at). `licence` only accepts `CC0`, so a copyrighted work cannot be stored even by mistake.
- `artists` (id, name, birth_year, death_year, nationality, bio, wikidata_url), unique per name and life dates.
- `scans` (id, created_at, status, top_artwork_id, confidence, latency_ms). No images or user data are stored. Planned for Phase 3.

**Valkey**

- `phash:{band}:{bits}` → set of artwork IDs (LSH buckets)
- `scan:{sha256}` → cached response (TTL 24 h)

### Thresholds to tune

| Name | Value | Evidence |
|---|---|---|
| `MATCH_INLIERS` | 40 | Tuned on 120 synthetic queries at 2 102 artworks: false matches sat at 19 inliers or fewer, true matches at 40 or more. Re-tune as the index grows |
| `CANDIDATE_INLIERS` | 12 | Deliberately low: candidates are a question to the user, not an answer |
| Vocabulary size | 4 096 words | Fewer words cannot tell artworks apart: 64 words found 2 of 6 test artworks, 1 024 found all 6 |
| Skeleton fallback weights | 0.85 skeleton / 0.15 palette | Only used before a vocabulary exists |
| pHash max Hamming distance | 6 / 64 | Catches a re-saved or screenshotted copy, not an ordinary photo |

---

## 4. Tech stack

| Layer | Technology | Role |
|---|---|---|
| **Mobile** | React Native, Expo (dev build) | App shell |
| | react-native-vision-camera | Camera + frame processors |
| | ExecuTorch / Core ML | On-device models |
| | ArtLens-Net (small export) | Optional edge embedding |
| **API** | Python 3.12, uv, FastAPI, Uvicorn, Pydantic | Backend |
| **Vision** | PyTorch (MPS) | Trains and runs our own model |
| | **ArtLens-Net** (ours, trained from scratch) | View embeddings for retrieval |
| | SIFT/ORB + RANSAC (OpenCV) | Geometric verification. Classic geometry, not a trained model |
| | `imagehash` | pHash |
| | ArtLens-Net signature model (ours) | Signature path |
| **Text** | Museum curator text + templates | "About this work" |
| **Data** | Qdrant | Vector search |
| | PostgreSQL 16 | Records |
| | Valkey 8 (BSD-licensed, Redis-compatible) | pHash LSH, scan cache |
| **Ops** | Colima, OrbStack or Docker Desktop, with Docker Compose | Data services |
| | launchd | Auto-start native Python services |
| | Caddy, mkcert, Tailscale | HTTPS + private remote access |
| | GitHub Actions (self-hosted runner) | CI + deploy-on-push |
| | Prometheus, Grafana | Monitoring |
| **Quality** | ruff (lint + format), bandit, pip-audit, pre-commit | One gate, run locally and in CI |
| | GitHub Actions + a self-hosted Mac runner | CI on every push; deploy on `main` |
| **Testing** | pytest, httpx | Backend unit + API tests |
| | Jest, React Native Testing Library | App unit tests |
| | Maestro / Detox | Mobile E2E |

**No existing AI.** ArtLens-Net is a small vision model (about 20–30M parameters) that we train ourselves with contrastive learning: two synthetic views of the same artwork (zoomed, tilted, cropped, photographed off a screen) must land close together, and views of different artworks far apart. The training data is the same CC0 museum images the app indexes, so the weights are entirely ours. Open-source tools such as PyTorch and OpenCV are used to build it, but no pretrained weights and no AI service. Its accuracy is unproven until it is measured on the phone test set in Phase 2.

**Everything is free.** Hosting is your own Mac. Remote access and HTTPS come from Tailscale's free plan. CI runs on a self-hosted GitHub runner. Mobile builds are local Xcode and Gradle builds. The model is trained and run on your own Mac, with no paid AI API. Paid items the plan avoids: cloud servers, managed databases, the Apple Developer Program, Play Console and EAS paid builds.

---

## 5. Image sources

Only works a museum has itself released as public domain are stored. The Met marks these `isPublicDomain` and AIC marks them `is_public_domain`; both also publish works still in copyright, which the loaders drop. Records and images are CC0, so they are free for any use, commercial included.

| Source | Size | Access | Licence |
|---|---|---|---|
| The Metropolitan Museum of Art | 492k+ open-access images | CSV (ids) + REST API (image links) | CC0 |
| National Gallery of Art | 60k+ images | CSV on GitHub (`NationalGalleryOfArt/opendata`) + IIIF | CC0 |
| Art Institute of Chicago | 50k+ images | Public API + IIIF | CC0 |
| Rijksmuseum | Large public-domain set | API + IIIF | Public domain / CC0 |

- **Alternative fifth source:** Smithsonian Open Access (CC0).
- **Excluded:** Open Art Images. It's a search engine with no bulk API or licence terms, so it isn't scraped. ArtLens pulls from the original museums instead.
- Every row stores `source`, `licence`, `credit_line` and `source_url`, so the app always credits the museum.
- AIC's description text is CC BY 4.0 rather than CC0, so it is stored with its own licence field and shown as "Text: Art Institute of Chicago".
- Images are fetched at up to 843 px wide (about 230 MB per 1000 works), one request every 0.2 s, and AIC requests carry the identifying header its docs ask for. No personal details are sent.
- **Flat works only for now:** paintings, drawings, prints and photographs. Matching relies on the geometry of a flat surface, so sculpture and objects are left out.

---

## 6. Prerequisites

| Tool | Version |
|---|---|
| macOS on Apple silicon | 32 GB+ RAM recommended at full scale |
| Free SSD | ~100 GB (MVP), ~200 GB (600k works) |
| Python + uv | 3.12 |
| Node + pnpm | 22 LTS |
| Colima (free, open source), OrbStack or Docker Desktop | latest |
| Xcode + CocoaPods | 16+ |
| Android Studio, SDK 35, JDK 17, `adb` | latest |
| Apple ID | Free is fine for your own iPhone. The developer program (USD 99/yr) is only for TestFlight |
| Physical iPhone | The iOS Simulator has no camera. A free Apple ID build expires after 7 days; re-run it from Xcode |
| Physical Android phone (or the emulator) | Enable USB debugging. No account needed |

```bash
brew install uv node pnpm cocoapods caddy mkcert
brew install colima docker docker-compose   # then follow brew's note to enable `docker compose`
colima start
brew install --cask android-studio
```

---

## 7. Local setup

```bash
git clone <this-repo> artlens && cd artlens
cp .env.example .env                 # fill in every empty value; never commit .env

# 1. Data services: qdrant:6333 · postgres:5433 · valkey:6380, all on 127.0.0.1 only
docker compose --env-file .env -f infra/docker-compose.yml up -d

# 2. Backend (native, so it can use the Mac GPU)
uv sync --all-packages
uv run uvicorn artlens_api.main:app --host 127.0.0.1 --port 8000

# 3. Check: every service should report "up"
curl http://localhost:8000/health

# 4. Tests
uv run pytest
ARTLENS_INTEGRATION=1 uv run pytest  # also checks the real data services

# 5. Create the read-only role the API reads the catalog with
uv run python -m artlens_ai.setup_api_user

# 6. Ingest museum works (downloads each museum's data file on the first run)
uv run python -m artlens_ai.ingest --source met --limit 200
uv run python -m artlens_ai.ingest --source aic --limit 200

# 7. Build the search index, then measure it
uv run python -m artlens_ai.build_index   # add --rebuild-vocabulary to retrain the words
uv run python -m artlens_ai.eval --synthetic 200
```

- Postgres and Valkey use ports 5433 and 6380 so they don't clash with copies already running on the Mac.
- Use `--host 0.0.0.0` only while testing from a phone on your own Wi-Fi. Every scan still needs the API key.
- `--limit` is how many **new** works to add. Running it again adds the next 200; a stored work is never duplicated.
- The first run of each source downloads that museum's data file into `data/sources/`: 341 MB for The Met, 130 MB for AIC. Later runs reuse it.
- Images land in `data/images/<source>/<id>.jpg`, about 230 MB per 1000 works. Everything stays inside this folder and is git-ignored.
- Ingest is safe to stop and re-run. A work whose image fails keeps no image path and is retried next time.
- Indexing runs at about 16 artworks a second, and is also resumable.
- `eval --synthetic N` generates views from the indexed images, so it works before you have real photos. Once you have them, `eval --testset` reads `data/testset/` instead. Synthetic numbers are always optimistic.

---

## 8. Running on iOS and Android

```bash
cd mobile
pnpm install
npx expo prebuild
```

### iOS (real iPhone)

```bash
npx expo run:ios --device
```

- Info.plist: `NSCameraUsageDescription`. In dev only, also add `NSAppTransportSecurity → NSAllowsLocalNetworking`.
- Set `EXPO_PUBLIC_API_URL=http://<mac-lan-ip>:8000`, and keep the phone on the same Wi-Fi.
- With Caddy or Tailscale HTTPS you don't need the local-networking exception.

### Android

```bash
npx expo run:android
```

| Target | API URL |
|---|---|
| Emulator | `http://10.0.2.2:8000` |
| Physical phone (USB) | Run `adb reverse tcp:8000 tcp:8000`, then use `http://localhost:8000` |

- Add the `CAMERA` permission. `usesCleartextTraffic="true"` goes in the **dev build only**.

### App screens

1. **Camera:** full-screen viewfinder, one scan button, auto-capture when the frame is sharp.
2. **Result:** the full original artwork with your scanned region highlighted, then title, artist, date and museum credit.
3. **Not sure:** 2–3 candidate thumbnails, or "Not found. Try closer, or capture the signature."

---

## 9. Local deployment

```
 GitHub (code only) ── push to main ──► GitHub Actions
                                          │ self-hosted runner on the Mac
                                          ▼
                     git pull · uv sync · tests · restart services
 Mac:
   Docker Compose (restart: unless-stopped): Qdrant · Postgres · Valkey · Caddy
   launchd (native, MPS): FastAPI · ingest worker
   Backups: nightly pg_dump + Qdrant snapshots + Time Machine → external SSD
 Access:
   LAN       → https://artlens.local (mkcert)
   Outside   → Tailscale (private tailnet, built-in HTTPS)
```

- Stop the server from sleeping: `sudo pmset -a sleep 0`.
- To roll back: `git checkout <tag>`, then restart the launchd services.
- **Public release limit:** App Store and Play users can't join your tailnet. That needs a tunnel (e.g. Cloudflare Tunnel) or a move to the cloud later.

---

## 10. Roadmap

| Phase | Weeks | Build | Exit gate |
|---|---|---|---|
| 0. Setup | 1 | Toolchain, `docker-compose.yml`, repo layout, uv project, `/health` | `docker compose up` + `/health` OK |
| 1. Data + no-AI baseline | 2–6 | Met + AIC loaders, IIIF downloader, pHash + skeleton + SIFT/RANSAC matcher, `/v1/scan`, 500 labelled phone photos, eval script | 50k ingested; a baseline recall number with no trained model |
| 2. ArtLens-Net v1 | 7–12 | Multi-view generator, contrastive training on 50k works, `fingerprint.py`, `index.py`, `search.py` | recall@1 ≥ 90% on full views, and better than the baseline |
| 3. MVP app | 13–16 | Expo camera / result / not-sure screens on iPhone + Android, Valkey cache, rate limiting | p95 < 1.5 s on phone over Wi-Fi |
| 4. Partial + signature | 17–21 | Retrain on all works, tile/zoom tuning, signature model + index, phone-sized ArtLens-Net | partial recall ≥ 80%, signature-only ≥ 60% |
| 5. Text | 22–23 | Curator text + template for "About this work". Our own small text model is a stretch goal | Every result shows correct text with a museum credit |
| 6. Scale + harden | 24–29 | NGA + Rijksmuseum (~600k works), launchd, Caddy + Tailscale, self-hosted runner, backups, Grafana | recall holds at scale, p95 < 1.5 s |
| Later | — | 2M+ works, Smithsonian, cloud/EKS if one box can't hold p95 | — |

**Next step:** Phase 0. Write `docker-compose.yml`, the `/v1/scan` skeleton and the Met + AIC loaders.

---

## 11. Repository layout (planned)

One repo. Items marked ✓ exist today.

```
image-regonization/
├── README.md                 ✓
├── docs/MASTER_PLAN.md       ✓
├── pyproject.toml, uv.lock   ✓  uv workspace: backend + ai
├── .env.example              ✓
├── backend/                  ✓  the API
│   ├── artlens_api/          ✓  main.py, config.py, health.py
│   └── tests/                ✓  unit + API tests (pytest)
├── ai/                       ✓  the AI package
│   ├── artlens_ai/           ✓  fingerprint, views, index, verify, search, eval,
│   │                            build_index, ingest, loaders/, db, migrations/
│   │                            ArtLens-Net training arrives next
│   └── tests/                ✓  unit + integration tests
├── data/                     ✓  git-ignored: museum files, images, keypoints, eval results
├── infra/
│   ├── docker-compose.yml    ✓  qdrant, postgres, valkey
│   ├── Caddyfile                Phase 6
│   └── launchd/                 Phase 6
├── mobile/                      Expo app, Phase 3
├── Makefile                  ✓  make check runs everything CI runs
├── .pre-commit-config.yaml   ✓  format and lint before each commit
└── .github/workflows/        ✓  ci.yml (every push) · deploy.yml (manual, self-hosted runner)
```

## Development workflow

```bash
make install     # dependencies plus the pre-commit hooks
make format      # reformat and auto-fix
make lint        # check formatting and lint, changing nothing
make test        # unit tests, no services needed
make test-all    # unit and integration tests, against the running services
make coverage    # integration tests with coverage; fails below the threshold
make security    # bandit, plus pip-audit checked against .audit-allowlist.json
make sast        # Semgrep with the same pinned image and rules as CI (needs Docker)
make check       # everything CI runs. Run this before you commit
```

**CI** (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`, as a chain of stages. Each starts only when the previous one passed:

```
1 · Detect changes ─► 2 · Lint & format ─► 3 · Security ─► 4 · Tests ─► 5 · Coverage ─► CI status
```

| Stage | What it does |
|---|---|
| 1 · Detect changes | Decides what to test from the files a PR changed (`.github/scripts/detect_changes.py`). `backend/` tests the api; `ai/` tests ai **and** the api, which imports it; security-sensitive files, shared files and unknown paths run everything; docs-only PRs run no tests. Pushes to `main` always run everything |
| 2 · Lint & format | `uv sync --locked` (a stale lockfile fails), `ruff format --check`, `ruff check` with inline PR annotations |
| 3 · Security | `pip-audit` checked by `.github/scripts/check_audit.py`: any vulnerability not on `.audit-allowlist.json` fails, allow-list entries expire within 30 days, and a missing report fails closed. Also `bandit`, **Gitleaks** on the PR's commits (pinned, checksum-verified), and **Semgrep** (pinned by digest; Python, secrets and OWASP Top 10 rules) |
| 4 · Tests | Starts Qdrant, Postgres and Valkey from the same compose file, then one step per module: "Test api", "Test ai", "Test ci". Every step runs even if an earlier one failed |
| 5 · Coverage | Full runs only. Merges per-module coverage and fails below `fail_under` in `pyproject.toml` (90%). The table is posted to the run summary |
| CI status | One summary check covering every stage. Branch protection can require it on `main` once the repository is public or on a paid plan; GitHub's free plan does not offer it for private repositories |

Every action is pinned to a commit SHA, the token is read-only, CI generates its own throwaway secrets, and nothing is allowed to fail silently. **Dependabot** (`.github/dependabot.yml`) opens weekly grouped PRs for Python dependencies and actions; security updates arrive immediately. It never merges on its own.

**Releases** (`.github/workflows/release.yml`) are automatic, but never happen without you:

1. Every merge to `main` updates one open pull request titled **"chore: release x.y.z"**. It holds the next version number and a `CHANGELOG.md` built from commit messages: `feat:` → Features (minor version), `fix:` → Bug Fixes (patch), `chore:` / `ci:` → Maintenance, `docs:` → Documentation.
2. When you merge that pull request, the workflow creates the **`vX.Y.Z` tag** and the **GitHub Release** with its notes, then attaches the built packages: `artlens_api` and `artlens_ai`, as wheels and source archives.

Before 1.0.0 a new feature bumps the minor version (0.1.0 → 0.2.0). The first release is **v0.1.0**. The version is stamped into the packages at build time, so `pyproject.toml` and `uv.lock` never change on a release. Optional: add a fine-grained token as the `RELEASE_PLEASE_TOKEN` secret (this repository only; Contents and Pull requests: read and write) so CI also runs on the release pull request.

**Deploy** (`.github/workflows/deploy.yml`) runs on a self-hosted runner on the server Mac. It installs dependencies, applies migrations, runs the tests against the live services, restarts the API, checks `/health`, and rolls back to the previous commit if the check fails. For now it is **manual**: start it from the Actions tab with "Run workflow". It needs a runner registered under Settings → Actions → Runners with the label `artlens-mac`.

Data, images, keypoints, model weights, `.env` and screenshots are git-ignored.

---

## 12. Licences and security

**Licences**

| Component | Status |
|---|---|
| ArtLens-Net | Ours. Trained only on CC0 images, so no third-party model licence applies |
| PyTorch, OpenCV | BSD-style and Apache-2.0. Free for any use |
| Museum images | CC0 / public domain. Always show the credit line |

**Security baseline** (OWASP ASVS, API Security Top 10, File Upload Cheat Sheet):

- No secrets in git. Use `.env` locally (git-ignored) and commit only `.env.example` with placeholders.
- `/v1/scan` validates upload size, type (magic bytes) and dimensions, re-encodes images, and strips EXIF/GPS.
- Scan images are not stored. Logs hold IDs, status and latency only, never images or personal data.
- Every endpoint except `/health` requires an API key in `X-API-Key`, at least 32 characters, compared in constant time.
- `/v1/scan` is rate-limited to 60 scans a minute per key. The limit fails open if the cache is down, because refusing every scan would be worse.
- Scan cost is bounded before any heavy work: images are resized to 512 px, SIFT is capped at 1000 keypoints, and only the top 10 candidates are verified.
- The API connects to Postgres as a read-only role that can only `SELECT` from `artworks` and `artists`. Ingest keeps the owner account.
- `/v1/artworks/{id}/image` takes its file path from the database, never from the request, and refuses any path outside the image folder.
- Error messages are generic, with no stack traces and no internal details.
- Cleartext HTTP is allowed only in dev builds. Use HTTPS via Caddy or Tailscale everywhere else.
- Data services bind to `127.0.0.1` with strong passwords. Only Caddy is reachable from the LAN or tailnet.
- The self-hosted runner deploys only from `main` on your own private repo, never from fork PRs.
- Pin dependencies (`uv.lock`, `pnpm-lock.yaml`) and scan them (`pip-audit`, `pnpm audit`).
