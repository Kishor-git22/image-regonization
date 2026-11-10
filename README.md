# ArtLens

Point your phone camera at any artwork (full view, angled, zoomed in, partial, on a screen, or just the signature) and ArtLens shows the full original image, where your photo sits on it, and the artist's details.

- **Platforms:** iOS + Android (React Native / Expo dev build)
- **Approach:** image retrieval (embeddings + vector search + geometric verification), not a classifier. New artworks are added without retraining.
- **Honest answers:** every scan returns `match`, `candidates` (pick 1 of 3) or `no_match`. The app never forces a guess.
- **Deployment:** everything runs locally (Mac or home server). GitHub holds code only.

> **Status:** design stage. The modules below are planned and not yet in this repo.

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

| Signal | What it captures | Used for |
|---|---|---|
| DINOv3 view vectors (~27) | Structure from full, tiled, zoomed, tilted, rotated and "photo of a screen" views | Main retrieval |
| Skeleton descriptor | Edge + orientation map from lightness only (ignores colour casts and lighting) | Retrieval + rerank |
| Colour palette | 8 dominant colours in Lab space | Soft tie-breaker only |
| pHash (256-bit) | Exact/near-exact digital copies | Millisecond fast path |
| SuperPoint keypoints | Local features | LightGlue proof of match |
| Signature crop + OCR text | Artist signature | Signature-only scans |

**At scan time** the phone sends a frame, the server builds the same fingerprint for it, searches, then *proves* the match with keypoint geometry. No single vector is guaranteed to be unique. The LightGlue + RANSAC inlier check is what makes the answer exact.

---

## 2. High-level design (HLD)

### System view

```
 ┌──────────── Phone (Expo app) ────────────┐
 │ vision-camera · auto-capture when sharp  │
 │ on-device MobileCLIP2 (optional prefilter)│
 │ NCM-Describer (optional offline text)    │
 └──────────────────┬───────────────────────┘
                    │ HTTPS (LAN / Tailscale)
                    ▼
 ┌──────────── Mac / home server ────────────────────────────────┐
 │ Caddy :443 ──► FastAPI :8000  (native, uses Mac GPU via MPS)  │
 │                 ├─► Models: DINOv3 · SigLIP 2 · SuperPoint/   │
 │                 │           LightGlue · OCR · NCM             │
 │                 ├─► Qdrant :6333      (vectors)               │
 │                 ├─► PostgreSQL :5432  (artworks, artists)     │
 │                 ├─► Redis :6379       (pHash LSH, scan cache) │
 │                 └─► RAG-Anything      (bios, catalogue text)  │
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
   │ DINOv3 ~27   │ Skeleton 528 │ Palette  │ pHash  │ SuperPoint │
   │ view vectors │ edge+orient. │ 8 Lab 32 │ 256bit │ keypoints  │
   └──────┬───────┴──────┬───────┴────┬─────┴───┬────┴─────┬──────┘
          ▼              ▼            ▼         ▼          ▼
   Qdrant views   Qdrant works  Qdrant works  Redis LSH  disk .npz
        │
        ▼  Knowledge (by-product)
   RAG-Anything index (bios, catalogue text)
   + (metadata → museum description) pairs ──► NCM training set
```

### Scan flow (target p95 < 1.5 s)

```
 Phone camera ─► auto-capture ─► POST /v1/scan (image, edge_vec, hint)
        ▼
 Rectify frame/screen ─► query fingerprint              ~60 ms
        │
        ├─► pHash LSH in Redis ── hit + verified ──► MATCH  (~5 ms)
        ▼
 DINOv3 → views (grouped)  ║  skeleton → works         ~50 ms
        ▼
 RRF fuse ─► rerank (0.60 dino + 0.28 skeleton + 0.12 palette)
        ▼
 LightGlue + RANSAC on top 10 ─► inliers + region      ~150 ms
        ▼
 ┌─────────┬──────────────┬──────────────────────────────┐
 │ MATCH   │ CANDIDATES   │ NO_MATCH ─► signature path   │
 │         │ (pick 1 of 3)│ OCR → fuzzy artist → sig vec │
 └────┬────┴──────────────┴──────────────────────────────┘
      ▼ only on a verified match
 PostgreSQL record + RAG-Anything facts
      ▼
 NCM-Describer ─► fact-check gate ─► pass: "About this work"
                                  └► fail: template text
      ▼
 App: full original image · highlighted region · artist · museum credit
```

Timings are design estimates, not measurements.

---

## 3. Low-level design (LLD)

### Backend modules (`backend/app/`)

| Module | Responsibility |
|---|---|
| `fingerprint.py` | Multi-view generator, DINOv3 embeddings, skeleton descriptor, Lab palette, pHash, SuperPoint keypoints |
| `index.py` | Qdrant collection setup (named vectors, scalar quantization), upserts, Redis pHash LSH buckets |
| `search.py` | Query fingerprint, pHash fast path, grouped vector search, RRF fusion, rerank, LightGlue verification, status decision |
| `signature.py` | Corner detection, OCR (PaddleOCR / TrOCR), RapidFuzz artist match, signature vector search |
| `describer.py` | RAG-Anything fact retrieval, NCM generation, fact-check gate, template fallback |
| `api.py` | FastAPI routes: `/v1/scan`, `/v1/artworks/{id}`, `/health` |
| `scripts/ingest.py` | Museum loaders, IIIF downloader, batch fingerprinting |
| `scripts/eval.py` | recall@1 / recall@5 and latency per view type on the phone test set |

### API: `POST /v1/scan`

Request (`multipart/form-data`):

| Field | Type | Notes |
|---|---|---|
| `image` | JPEG/PNG | Required. Max 8 MB, validated by magic bytes, re-encoded server-side |
| `edge_vec` | float32[] | Optional on-device MobileCLIP2 vector |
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
  "about": "2–4 sentence NCM description (only when status = match)"
}
```

`status` is one of `match`, `candidates` or `no_match`. `candidates` holds up to 3 entries when the status is not `match`.

### Storage

**Qdrant**

| Collection | Points | Vectors |
|---|---|---|
| `artwork_views` | ~27 per artwork | `dino` (DINOv3 ViT-B) |
| `artworks` | 1 per artwork | `skeleton` (528), `palette` (32), `siglip` (SigLIP 2) |
| `signatures` | 0–2 per artwork | `sig` (crop embedding) |

Every point carries `artwork_id` in its payload. Use scalar quantization (int8) at scale.

**PostgreSQL**

- `artworks` (id, source, source_id, title, date, medium, dimensions, artist_id, image_url, local_path, licence, credit_line, description)
- `artists` (id, name, aliases[], birth, death, nationality, bio)
- `scans` (id, created_at, status, top_artwork_id, confidence, latency_ms). No images or user data are stored.

**Redis**

- `phash:{band}:{bits}` → set of artwork IDs (LSH buckets)
- `scan:{sha256}` → cached response (TTL 24 h)

### Thresholds to tune

| Name | Start value | Tune on |
|---|---|---|
| `MATCH_INLIERS` | 40 | 500 phone test photos |
| `CANDIDATE_INLIERS` | 15 | same |
| Rerank weights | 0.60 / 0.28 / 0.12 | same, per view type |
| pHash max Hamming distance | 24 / 256 | screen and print photos |

---

## 4. Tech stack

| Layer | Technology | Role |
|---|---|---|
| **Mobile** | React Native, Expo (dev build) | App shell |
| | react-native-vision-camera | Camera + frame processors |
| | ExecuTorch / Core ML | On-device models |
| | MobileCLIP2 | Optional edge embedding |
| **API** | Python 3.12, uv, FastAPI, Uvicorn, Pydantic | Backend |
| **Vision** | PyTorch (MPS), Hugging Face `transformers` | Model runtime |
| | DINOv3 ViT-B | Global + tile embeddings |
| | SigLIP 2 | Semantic embedding |
| | SuperPoint + LightGlue, OpenCV (RANSAC) | Geometric verification |
| | `imagehash` | pHash |
| | PaddleOCR / TrOCR, RapidFuzz | Signature path |
| **Text** | RAG-Anything (HKUDS, on LightRAG) | Artist bios, catalogue facts |
| | NCM (HazyResearch), fine-tuned ~317M | Grounded "About this work" text |
| | Ollama + small instruct model (optional) | Free-form follow-up questions only |
| **Data** | Qdrant | Vector search |
| | PostgreSQL 16 | Records |
| | Redis 7 | pHash LSH, scan cache |
| **Ops** | Docker Desktop / OrbStack, Docker Compose | Data services |
| | launchd | Auto-start native Python services |
| | Caddy, mkcert, Tailscale | HTTPS + private remote access |
| | GitHub Actions (self-hosted runner) | CI + deploy-on-push |
| | Prometheus, Grafana | Monitoring |
| **Testing** | pytest, httpx | Backend unit + API tests |
| | Jest, React Native Testing Library | App unit tests |
| | Maestro / Detox | Mobile E2E |

---

## 5. Image sources

| Source | Size | Access | Licence |
|---|---|---|---|
| The Metropolitan Museum of Art | 492k+ open-access images | REST API + CSV | CC0 |
| National Gallery of Art | 60k+ images | CSV on GitHub (`NationalGalleryOfArt/opendata`) + IIIF | CC0 |
| Art Institute of Chicago | 50k+ images | Public API + IIIF | CC0 |
| Rijksmuseum | Large public-domain set | API + IIIF | Public domain / CC0 |

- **Alternative fifth source:** Smithsonian Open Access (CC0).
- **Excluded:** Open Art Images. It's a search engine with no bulk API or licence terms, so it isn't scraped. ArtLens pulls from the original museums instead.
- Every row stores `source`, `licence`, `credit_line` and `image_url`, so the app always credits the museum.
- Downloads go through IIIF at 768 px (about 50–70 GB for ~600k works), with polite rate limits that respect each API's terms.

---

## 6. Prerequisites

| Tool | Version |
|---|---|
| macOS on Apple silicon | 32 GB+ RAM recommended at full scale |
| Free SSD | ~100 GB (MVP), ~200 GB (600k works) |
| Python + uv | 3.12 |
| Node + pnpm | 22 LTS |
| Docker Desktop or OrbStack | latest |
| Xcode + CocoaPods | 16+ |
| Android Studio, SDK 35, JDK 17, `adb` | latest |
| Apple ID | Free is fine for your own iPhone. The developer program (USD 99/yr) is only for TestFlight |
| Physical iPhone | The iOS Simulator has no camera |

```bash
brew install uv node pnpm cocoapods caddy mkcert
brew install --cask docker android-studio   # or orbstack
```

---

## 7. Local setup

```bash
git clone <this-repo> artlens && cd artlens
cp .env.example .env                 # fill in local values; never commit .env

# 1. Data services
docker compose up -d                 # qdrant:6333 · postgres:5432 · redis:6379

# 2. Backend (native, so it can use the Mac GPU)
cd backend
uv sync
uv run python -m scripts.ingest --source met --limit 10000   # start small
uv run uvicorn app.api:app --host 0.0.0.0 --port 8000

# 3. Check
curl http://localhost:8000/health

# 4. Tests
uv run pytest
```

Test on 10k works first, then ingest overnight at full scale.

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
   Docker Compose (restart: unless-stopped): Qdrant · Postgres · Redis · Caddy
   launchd (native, MPS): FastAPI · ingest worker · NCM describer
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
| 1. Data + fingerprint | 2–5 | Met + AIC loaders, IIIF downloader, `fingerprint.py`, `index.py`, ingest 10k → 50k | 50k ingested, ~27 points per work |
| 2. Search + eval | 6–8 | `search.py`, `/v1/scan`, 500 labelled phone photos, eval script | recall@1 ≥ 90% on full views |
| 3. MVP app | 9–12 | Expo camera / result / not-sure screens on iPhone + Android, Redis cache | p95 < 1.5 s on phone over Wi-Fi |
| 4. Partial + signature | 13–16 | Tile/zoom tuning, signature OCR + fuzzy match + index, MobileCLIP2 prefilter | partial recall ≥ 80%, signature-only ≥ 60% |
| 5. NCM text layer | 17–20 | RAG-Anything bios, metadata→description dataset, NCM 97M → 317M, fact-check gate, ExecuTorch export | ROUGE-L ≥ baseline, 0 unsupported names/dates |
| 6. Harden local deploy | 21–24 | NGA + Rijksmuseum (~600k works), launchd, Caddy + Tailscale, self-hosted runner, backups, Grafana | recall holds at scale, p95 < 1.5 s |
| Later | — | 2M+ works, Smithsonian, cloud/EKS if one box can't hold p95 | — |

**Next step:** Phase 0. Write `docker-compose.yml`, the `/v1/scan` skeleton and the Met + AIC loaders.

---

## 11. Repository layout (planned)

```
artlens/
├── README.md
├── docker-compose.yml          # qdrant, postgres, redis, caddy, prometheus, grafana
├── .env.example
├── backend/
│   ├── pyproject.toml          # uv project
│   ├── app/
│   │   ├── api.py
│   │   ├── fingerprint.py
│   │   ├── index.py
│   │   ├── search.py
│   │   ├── signature.py
│   │   └── describer.py
│   ├── scripts/
│   │   ├── ingest.py
│   │   ├── loaders/            # met.py, aic.py, nga.py, rijks.py
│   │   └── eval.py
│   └── tests/                  # unit + API tests (pytest)
├── mobile/                     # Expo app
│   ├── app/                    # camera, result, not-sure screens
│   └── __tests__/
├── ml/
│   └── ncm/                    # dataset builder, fine-tuning, ExecuTorch export
├── deploy/
│   ├── launchd/                # com.artlens.api.plist, worker plist
│   └── Caddyfile
└── .github/workflows/
    ├── ci.yml
    └── deploy.yml              # self-hosted runner
```

Data, images, keypoints, model weights, `.env` and screenshots are git-ignored.

---

## 12. Licences and security

**Model and code licences:** check these before shipping.

| Component | Action |
|---|---|
| MobileCLIP2 | Apple `apple-amlr` licence. Confirm commercial terms |
| DINOv3 | Meta DINOv3 licence. Confirm terms |
| NCM (HazyResearch) | Check the repo licence |
| RAG-Anything / LightRAG | Check the repo licence |
| Museum images | CC0 / public domain. Always show the credit line |

**Security baseline** (OWASP ASVS, API Security Top 10, File Upload Cheat Sheet):

- No secrets in git. Use `.env` locally (git-ignored) and commit only `.env.example` with placeholders.
- `/v1/scan` validates upload size, type (magic bytes) and dimensions, re-encodes images, and strips EXIF/GPS.
- Scan images are not stored. Logs hold IDs, status and latency only, never images or personal data.
- Rate-limit `/v1/scan`. Return generic error messages with no stack traces.
- Cleartext HTTP is allowed only in dev builds. Use HTTPS via Caddy or Tailscale everywhere else.
- Data services bind to `127.0.0.1` with strong passwords. Only Caddy is reachable from the LAN or tailnet.
- The self-hosted runner deploys only from `main` on your own private repo, never from fork PRs.
- Pin dependencies (`uv.lock`, `pnpm-lock.yaml`) and scan them (`pip-audit`, `pnpm audit`).
