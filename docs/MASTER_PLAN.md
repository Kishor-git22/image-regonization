# ArtLens Master Plan

Everything needed to take ArtLens from an empty repo to the finished result: what to prepare, the architecture, the design, the build phases, the AI plan, operations, security and risks. Diagrams and the API contract are in the [README](../README.md).

## 1. The goal

Point a phone at any artwork (full view, angled, zoomed, partial, on a screen, or only the signature) and within about a second see the exact original image, the artist and the museum credit.

Three constraints shape every choice:

- **Our own AI.** Every model weight is trained by us, from scratch, only on the open museum images. No pretrained model and no outside AI service. Open-source tools such as PyTorch and OpenCV are used to build it.
- **Free only.** No paid hosting, database, AI API, build service or store account.
- **Local.** Everything runs on your Mac. GitHub holds the code.
- **Simple.** One repo and one backend process. One screen to scan, one screen for the answer.

### What "achieved" means

| Metric | Target |
|---|---|
| recall@1, full view | ≥ 90% |
| recall@1, partial or zoomed | ≥ 80% |
| recall@1, signature only | ≥ 60% |
| Wrong artwork shown as a "match" | ≤ 1% |
| p95 scan time, phone to result | < 1.5 s |
| Collection | ~600k works from The Met, AIC, NGA and Rijksmuseum |
| Devices | Your physical iPhone and Android phone |
| Description text | No name or date that isn't in the source record |

**The final demo:** someone points your phone at 50 artworks in books, on monitors and on prints at a tilt. ArtLens names at least 45, says "not sure" for the rest, and never claims a wrong match.

## 2. Before starting

| # | Item | Why | When |
|---|---|---|---|
| 1 | **A container runtime.** Colima (free, open source) is installed. Start the services with `docker-compose --env-file .env -f infra/docker-compose.yml up -d` | Phase 0 isn't verified end to end until the services run | **Now** |
| 2 | Apple-silicon Mac, 32 GB+ RAM, ~200 GB free SSD (an external SSD works for images) | Embedding, and Qdrant at ~15M points | Before Phase 6 |
| 3 | iPhone with Developer Mode on, signed with a free Apple ID in Xcode | Builds expire after 7 days; re-run from Xcode | Phase 3 |
| 4 | Android phone with USB debugging on | No account needed; the APK can be shared | Phase 3 |
| 5 | A free Kaggle account (optional) | Its free GPU hours shorten training runs. The Mac alone also works | Phase 2 |
| 5b | Disk space for images: about 230 MB per 1000 works, so roughly 140 GB for 600k | Everything stays in the repo's git-ignored `data/` folder | Before Phase 6 |
| 6 | **The test set: 500 phone photos**, labelled by view type | Nothing can be measured or tuned without it | During Phase 1 |
| 7 | Free Rijksmuseum API key | The other three sources need no key | Phase 6 |
| 8 | Linear and Playwright/Maestro connected to Claude Code, or a decision to skip evidence | Your working rules ask for before/after evidence | Phase 3 |

### The test set

It decides every threshold, so it comes first. Shoot it with both phones.

| View type | Photos | How |
|---|---|---|
| Full, straight on | 80 | Book, print or museum wall |
| Angled (15–40°) | 80 | Tilt left, right, up, down |
| Zoomed in (a detail) | 80 | 10–40% of the artwork |
| Partial (cut off by the frame) | 60 | Half or a corner |
| Photo of a screen | 60 | Laptop and phone screens, with glare |
| Signature only | 40 | Lower corners, close up |
| **Not in the index** | 100 | Artworks ArtLens should refuse |

Keep a separate 200-photo set for tuning. The 500 are only ever used to measure.

## 3. Architecture

### Shape

One repo, one backend process.

```
Phone ──HTTPS──► Caddy ──► FastAPI :8000 ──► imports artlens_ai (same process)
                              ├─► Postgres :5433   artworks, artists, scans
                              ├─► Qdrant :6333     vectors
                              └─► Valkey :6380     pHash buckets, scan cache
Ingest and training are commands from the same code, not services.
```

| Folder | Holds | Status |
|---|---|---|
| `backend/` | The API: routes, API key, upload validation, health | Built (Phase 0) |
| `ai/` | ArtLens-Net and its training, fingerprint, search, verification, signature, ingest, evaluation | Ingest built |
| `data/` | Museum data files, images, later model weights. Inside the repo folder, git-ignored | 997 works, 233 MB |
| `infra/` | Docker Compose, later Caddy, launchd, backups, dashboards | Compose built |
| `mobile/` | The Expo app | Phase 3 |
| `docs/` | This plan and decision records | Built |

`backend` and `ai` are two Python packages in one uv workspace. If ingest ever starves live scans of the GPU, `ai` can become its own service without a rewrite.

### Decisions

| # | Decision | Rejected | Why |
|---|---|---|---|
| 1 | Retrieval: embeddings + vector search | A classifier | 600k+ classes, and new works need no retraining |
| 2 | ~27 view vectors per artwork, made at ingest | One vector each | Covers zoom, partial and tilt up front |
| 3 | SIFT keypoints + RANSAC proof on the top 10 | Trusting the top score | Vectors shortlist; geometry proves. Classic geometry needs no trained model |
| 4 | Three answers: match, candidates, no_match | Always return the top hit | A wrong answer costs more trust than "not sure" |
| 5 | Skeleton (edges) and pHash as their own channels | The trained model only | Survive lighting and screens; pHash is instant for exact copies |
| 6 | Colour palette as a soft rerank only | Colour as a main signal | Lighting shifts colour |
| 7 | "About this work" shows the museum's curator text, or a template built from the record | A language model | Nothing is generated, so nothing can be invented |
| 8 | Python runs natively; data services run in containers | Everything in containers | Containers on macOS can't use the Mac GPU |
| 9 | One repo, one backend process | Four repos, two services | One developer; no cross-repo versioning |
| 10 | Local hosting + Tailscale | Cloud | Free and private |
| 11 | Valkey | Redis | BSD licence, same protocol and clients |
| 12 | ArtLens-Net: our own model, trained from scratch on the museum images | Pretrained models (DINOv3, SigLIP 2, LightGlue, MobileCLIP2, OCR models, NCM) | The weights are entirely ours, with no third-party model licence. The cost is unproven accuracy and extra weeks |

## 4. Design

**Principle:** one action, and an honest answer.

| Screen | Shows | States to design |
|---|---|---|
| Camera | Full-screen viewfinder, frame guide, one shutter button, auto-capture when sharp, a signature-mode toggle | Permission denied, too dark, too blurry, scanning |
| Result | The original image with your scanned region outlined; title, artist, date, medium; museum credit and licence; "About this work" | Match, description loading, offline |
| Not sure | Two or three candidates under "Is it one of these?" | Candidates, no match ("Try closer, or scan the signature") |
| History (later) | Past scans, kept on the phone only | Empty |

- **Feel:** a haptic tap on capture and a shimmer while waiting. Nothing spins for longer than 1.5 s.
- **Accessibility:** VoiceOver and TalkBack labels, Dynamic Type, 4.5:1 contrast, and the result read aloud.
- **Process:** explore five camera and result variants with the `design-lab` skill in Phase 3, then audit with `improve-ui` before calling the app done.

## 5. Development

### Rules for every change

- Tests ship with the change: pytest for Python, Jest for the app, Maestro for end-to-end flows.
- Dependencies are locked (`uv.lock`, `pnpm-lock.yaml`) and audited (`pip-audit`, `pnpm audit`).
- Each change gets a code review and a security review before you commit it.
- No images, model weights, data or secrets in git.

### Phases

| Phase | Weeks | Build | Tests | Exit gate |
|---|---|---|---|---|
| **0. Setup** ✓ code done | 1 | Compose file, uv workspace, settings, `/health`, `/v1/scan` stub with API key and upload validation | 23 unit and API tests | All three services "up" on `/health` |
| **1a. Catalog + images** ✓ built | 2–3 | Met and AIC loaders, image downloader, Postgres schema and migrations, the ingest command | 37 unit and integration tests; a real 400-work run | 997 CC0 works stored with images |
| **1b. No-AI baseline** ✓ built | 4–6 | pHash + skeleton + SIFT/RANSAC matcher, the real `/v1/scan`, image endpoint, rate limit, read-only DB role, `eval.py` | 170 tests, plus a regression gate on the measured floors | **Done:** 2 102 works indexed. Full views 100%, zero false matches, p95 68 ms. Zoomed and partial are weak and need tiles |
| **1c. Zoomed + partial views** ✓ built | 7 | **Visual words** replace the skeleton for the shortlist: SIFT keypoints mapped to a 4 096-word vocabulary trained on our own artworks, stored as sparse vectors. Tile vectors were tried first and rejected | Vocabulary, index and search tests; a words test against real Qdrant | Zoomed and partial far above the 1% and 22% baseline, with no new false matches |
| **2. ArtLens-Net v1** | 8–13 | Multi-view generator, the model and its contrastive training loop, train on 50k works, view vectors in Qdrant, fuse with the baseline channels | View-generator and loss tests, a tiny overfit test, a 50-photo eval in CI | recall@1 ≥ 90% on full views, and clearly above the baseline |
| **3. MVP app** | 14–17 | Expo app with the three screens, auto-capture, API client, error states, scan cache, rate limiting. Runs on both phones | Jest component tests, Maestro scan-to-result flow | p95 < 1.5 s on the phone |
| **4. Partial + signature** | 18–22 | Retrain on all works, tile and zoom tuning, a signature model trained on signature crops, a phone-sized ArtLens-Net | Signature tests, eval per view type | Partial ≥ 80%, signature ≥ 60% |
| **5. Text** | 23–24 | Curator text and a template for "About this work", shown as plain text. Our own small text model is a stretch goal | Template tests for missing fields | Every result shows correct text and a museum credit |
| **6. Scale + harden** | 25–30 | Add NGA and Rijksmuseum (~600k works), vector quantization, launchd services, Caddy + Tailscale, backups with a tested restore, dashboards | Load test at 10 scans/s, a restore drill | Every gate holds at full scale |

## 6. AI plan

ArtLens uses no existing AI. It has one trained model of its own, and everything else is plain algorithms.

| Part | What it is | Trained? |
|---|---|---|
| **ArtLens-Net** | A small vision model (about 20–30M parameters) that turns a view of an artwork into a vector | Yes, by us, from scratch |
| Proof of match | SIFT keypoints + RANSAC in OpenCV | No, classic geometry |
| Skeleton, palette, pHash | Edge maps, dominant colours, perceptual hash | No, plain algorithms |
| Signature model | A second small ArtLens-Net trained on signature crops. It matches how a signature looks; it doesn't read text | Yes, by us (Phase 4) |
| "About this work" | Curator text or a template | No |

### How ArtLens-Net learns

- **Method:** contrastive learning. Two synthetic views of the same artwork must land close together; views of different artworks must land far apart. No labels are needed.
- **Views:** crops, zooms from 0.3x to 3x, tilts, rotation, blur, glare, colour casts, JPEG damage and "photo of a screen" effects. The same generator builds the index.
- **Data:** only the CC0 museum images, 50k works for v1 and ~600k for v2.
- **Compute:** the Mac GPU. A first usable model is roughly 3–7 days of training, which is an estimate, not a measurement. Free Kaggle GPU hours can shorten it.
- **Sizes:** one model for the server, and a smaller one distilled from it for the phone.

### Measuring

### Measured so far (no trained model, synthetic views)

The same 280 synthetic queries against 2 102 artworks, so every column compares directly:

| View | Skeleton (Phase 1b) | Tiles, best layout | **Visual words (Phase 1c)** |
|---|---|---|---|
| Full | 100% | 100% | **100%** |
| Angled | 72% | 57% | **98%** |
| Screen photo | 72% | 57% | **98%** |
| Partial | 22% | 14% | **60%** |
| Zoomed | 1% | 4% | **32%** |
| False matches | 4 | 4–7 | **0** |

**At full size (10 088 artworks, 400 queries, identical for both):**

| View | Skeleton | **Visual words** |
|---|---|---|
| Full | 98% | **99%** |
| Angled | 50% | **94%** |
| Screen photo | 52% | **88%** |
| Partial | 21% | **64%** |
| Zoomed | 1% | **16%** |
| **Overall** | 44% | **72%** |
| Wrong answers | 6 | **3** |
| p95 latency | | 77 ms |

Two of the three wrong answers are pairs of near-identical records in AIC's own catalog
(the same title, artist and date; pHash 2 bits apart). No matcher can separate them from a
photo, and the answer shown is still right for the person scanning. Zoomed views fell from
32% to 16% as the index grew five times larger: they are the clearest remaining gap.

**Why tiles failed.** The skeleton descriptor is too coarse to tell small regions apart:
one tile of a landscape looks like a tile of a hundred other landscapes. Every extra tile
added more look-alikes than correct hits, so angled and partial views got worse and false
matches rose. Five layouts from 5 to 54 points per artwork were tried; none helped.

**Why visual words work.** They describe an image by its small local patches, and a zoomed
or cropped photo keeps many of the same patches as the full artwork. This is classic
instance retrieval, built only from our own data.

**What still limits zoomed views.** Index keypoints are taken at 512 px. A tight zoom shows
detail that is not present at that size. Indexing denser keypoints at 1 024 px lifted
zoomed to 54% and partial to 70%, but cost a little on angled and screen views, took three
times longer to verify, and let one false match through. It is the first candidate for
further work, once real photos show how much it matters.

| Item | Plan |
|---|---|
| Metrics | recall@1 and recall@5 per view type, false-match rate on unknown works, p50 and p95 time per stage |
| Order of experiments | No-AI baseline → visual words (done) → denser keypoints → ArtLens-Net. A channel stays only if it adds ≥ 1 point of recall or cuts false matches |
| Thresholds | `MATCH_INLIERS` and `CANDIDATE_INLIERS` set where false matches stay ≤ 1% |
| Tracking | One results file per training run and eval run, charted over time |

**The honest risk:** a model trained on 600k images has seen far less than the large pretrained ones. The task is narrow, which helps, and the geometry check catches bad shortlists, but the 90% target is unproven until Phase 2 measures it. If v1 falls short, the levers are more training, a larger model, harder synthetic views and more tiles per artwork.

## 7. Operations

| Area | Plan | Cost |
|---|---|---|
| Runtime | Docker Compose for Qdrant, Postgres, Valkey and Caddy. launchd keeps the API and the ingest worker running | Free |
| Network | Data services listen on 127.0.0.1 only. Caddy is the single entry point | Free |
| Remote access + HTTPS | Tailscale free plan: a `*.ts.net` name with a real certificate, so no domain is needed | Free |
| CI/CD | GitHub Actions: lint, tests and audit on every push and pull request (built). Deploy on a self-hosted runner with a health check and automatic rollback to the previous commit; manual until Phase 6, then on every merge to `main` | Free |
| Mobile builds | Local Xcode and Gradle builds through `expo run` | Free |
| Monitoring | Prometheus, Grafana and Loki: scan time, answer mix, recall trend, GPU and memory, index size | Free |
| Targets | 99% availability, p95 < 1.5 s, error rate < 1% | — |
| Alerts | API down, p95 breached, disk over 85%, backup failed | — |
| Backups | Nightly Postgres dump and Qdrant snapshot to an external SSD. Keep 7 daily and 4 weekly. Restore drill monthly | Free |
| Runbooks | Restart, roll back, re-index one museum, restore from backup, rotate secrets | — |
| Power | Sleep disabled, auto-restart after power loss | — |

**Limits of the free route:**

- iPhone testers: without the paid Apple Developer Program, only phones plugged into your Mac can run the app, and builds expire after 7 days. Android testers can install the APK.
- If your Mac is off or asleep, scans fail.
- A public release needs either a tunnel (Cloudflare Tunnel is free) or paid hosting, plus the store accounts.

## 8. Security

| Threat | Control | Status |
|---|---|---|
| Anyone on the network calling the API | `X-API-Key`, at least 32 characters, compared in constant time | Built |
| Hostile or huge uploads | 8 MB cap, JPEG/PNG magic bytes, 64–8000 px per side, full decode before use | Built |
| Chunked uploads that hide their size | Body limit in Caddy | Phase 6 |
| Flooding `/v1/scan` | 60 scans a minute per key, counted in Valkey | Built |
| A costly image exhausting the box | Resized to 512 px first, SIFT capped at 1 000 keypoints, only the top 10 verified | Built |
| The API writing to the catalog | It connects as a role that can only read `artworks` and `artists` | Built |
| A tampered row handing out any file | The image endpoint refuses a path outside the image folder | Built |
| Leaked internals in errors or logs | Generic error bodies; logs hold error types, IDs and timings only | Built |
| Exposed databases | Bound to 127.0.0.1, each with a password | Built |
| Secrets in git | `.env` is git-ignored; only `.env.example` is committed; a weak key stops startup | Built |
| Markup or scripts hidden in museum records | Curator text is shown as plain text, never rendered as markup | Phase 5 |
| Vulnerable dependencies | Locked versions, `pip-audit` in CI | Audit clean today |
| Privacy | Scan images are never stored; history stays on the phone | By design |

Standards applied: OWASP ASVS (V2 authentication, V5 validation, V7 errors and logging, V12 files), the File Upload Cheat Sheet, and API Security Top 10 (API2 broken authentication, API4 resource consumption).

## 9. Risks

| Risk | Response |
|---|---|
| Recall falls short at 600k works | Tiles plus geometric proof; grow the index in steps and re-measure at each |
| Not enough RAM for ~15M vectors | Quantize; keep vectors on disk and only the index in memory |
| ArtLens-Net misses the 90% target | Measured against the no-AI baseline in Phase 2. Levers: longer training, a larger model, harder views, more tiles |
| Training takes too long on the Mac | Start at 50k works and low resolution; use free Kaggle GPU hours; train overnight |
| Thin records for little-known artists | The template shows only the fields that exist |
| Museum API rate limits | Use the CSV and GitHub dumps first; resumable downloads |
| Signature reading is weak | A signature alone only suggests candidates unless geometry confirms it |
| Ingest slows live scans | Ingest overnight; split `ai` into its own service if it persists |

## 10. Next actions

1. Start shooting the test set. The synthetic numbers above are optimistic, and only real photos settle them.
2. Measure visual words on real photos, then decide on denser keypoints for zoomed views.
3. Then ingest 50k works and train ArtLens-Net v1 against this baseline.
