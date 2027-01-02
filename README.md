# ArtLens

[![CI](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml)
[![Release](https://github.com/Kishor-git22/image-regonization/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/releases)
![Images: CC0 open access](https://img.shields.io/badge/images-CC0%20open%20access-blue)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

Point a phone at an artwork (full, angled, zoomed, partial or on a screen) and see the original image, the artist and the museum credit.

- **Our own recognition engine.** Our matching code, plus ArtLens-1, a model we fine-tuned from Meta's open DINOv2-small. No paid AI services.
- **Open-access images only.** CC0 works from The Met and the Art Institute of Chicago.
- **Open API.** Every endpoint is in the [API docs](https://bm-6f6fbf1e.mintlify.site/) (Mintlify).
- **Honest answers.** Every scan is `match`, `candidates` or `no_match`, never a forced guess.
- **Free and open.** Runs on your own Mac or on a server; GitHub holds the code.

<!-- KPI:START -->
## KPIs

Updated after each merge to main · last run 01 Jan 2027, 19:20 UTC · [full report](docs/kpi/README.md) · [live numbers](https://artlens.dev/dashboard)

| Recognition (overall) | Wrong matches shown | Scan time, p50 (recognised) | Scan time, p95 | Artworks indexed | Automated tests | Test suites, summed time | CI failure rate | Flaky CI runs | PR lead time, median | Releases |
|---|---|---|---|---|---|---|---|---|---|---|
| **94%** 🟢 | **0** 🟢 | **274 ms** 🔴 | **1,309 ms** 🟢 | **10,046** | **1,553** | **10.1 min** 🔴 | **5%** 🟢 | **1%** 🟢 | **25 min** 🟢 | **171** |

![Recognition by view](docs/kpi/recall.svg)

**Models under test** · [compare them](https://artlens.dev/models)

| Model | Recognised | Never trained on | Partial | Old camera | Zoomed | Wrong matches | Scan time, p50 | Size | Against ArtLens Logic |
|---|--:|--:|--:|--:|--:|--:|--:|--:|---|
| ArtLens Logic | 93.6% | 187 of 197 | 93.0% | 87.0% | 76.0% | 1 | 78 ms | 88.4 MB | in use |
| DINOv2 baseline | 93.6% | 187 of 197 | 93.0% | 87.5% | 75.5% | 1 | 100 ms | 88.4 MB | no clear difference (+2 / −2 photos) |
| DINOv2 strong | 94.0% | 188 of 197 | 94.0% | 87.5% | 77.0% | 1 | 181 ms | 88.4 MB | no clear difference (+5 / −0 photos) |
| DINOv3 strong | 93.6% | 187 of 197 | 92.5% | 86.5% | 76.5% | 1 | 216 ms | 86.7 MB | no clear difference (+2 / −3 photos) |

![Photos missed by each model](docs/kpi/models.svg)

**Average recognition time** (seconds per scan, in a separate run of 399 photos, 49 of them of artworks that are not in ArtLens and count as "not recognised"; the models took turns on one computer)

![Average scan time of each model](docs/kpi/model-times.svg)

| Average time per scan | All photos | Recognised | Not recognised | Full | Angled | Screen | Cluttered | Partial | Old camera | Zoomed |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| ArtLens Logic | 0.31 s | 0.19 s | 0.93 s | 0.18 s | 0.19 s | 0.20 s | 0.32 s | 0.34 s | 0.31 s | 0.63 s |
| DINOv2 baseline | 0.31 s | 0.18 s | 0.92 s | 0.18 s | 0.17 s | 0.25 s | 0.31 s | 0.36 s | 0.31 s | 0.57 s |
| DINOv2 strong | 0.29 s | 0.18 s | 0.83 s | 0.15 s | 0.21 s | 0.29 s | 0.28 s | 0.27 s | 0.33 s | 0.49 s |
| DINOv3 strong | 0.31 s | 0.20 s | 0.84 s | 0.15 s | 0.22 s | 0.30 s | 0.33 s | 0.36 s | 0.34 s | 0.47 s |

![Scan time](docs/kpi/speed.svg)

![Scan time since the start](docs/kpi/speed-history.svg)

![Test suite time](docs/kpi/suites.svg)

![CI failure and flaky rate](docs/kpi/reliability.svg)

![Delivery per week](docs/kpi/delivery.svg)

<!-- KPI:END -->

## How it works

**How a scan is decided.** The points are small details, such as corners and brush marks, that ArtLens finds in both the photo and the artwork.

![Flowchart: ArtLens-1 answers at once when it is very sure. Otherwise ArtLens finds points, makes a short list and counts the points that agree. 30 or more is a match, 12 to 29 is a question, under 12 is no match.](docs/diagrams/scan.svg)

**How the parts fit together.**

![Diagram: the phone app and the website call the API, where recognition runs. The API uses Qdrant, PostgreSQL, Valkey and the data folder, which the ingest and indexing commands fill with museum images.](docs/diagrams/system.svg)

The details are in [ai/README.md](ai/README.md#how-a-scan-is-decided) and [docs/architecture.md](docs/architecture.md).

## Status

| | |
|---|---|
| Indexed | 10 046 artworks |
| Recall (synthetic views) | full 99.5% · angled 100% · cluttered 99.5% · screen 100% · partial 95% · zoomed 78% · old camera 84% · **0 wrong answers** |
| Real phone | First iPhone scan recognised end to end (iPhone 14 Pro Max, 0.2–0.7 s) |
| Speed | Typical scan (p50) 99 ms, slowest 5% (p95) 1,309 ms, in the latest evaluation run (recognition only) |
| After a match | The artwork's detail page opens. With the optional Sticky Lens (#376, off by default), the app instead stays on the camera and a label follows the artwork: no upload or matching until it is lost. Each finder reading then only moves the label: ~0.75 µs (Jest on the Mac, 200,000 readings; target 1 ms per frame). Phone figure to follow |
| Next | Move the API to our own server (#531) ([plan](docs/MASTER_PLAN.md), [status](https://github.com/Kishor-git22/image-regonization/issues/274)) |

## Quick start

Needs macOS, [uv](https://docs.astral.sh/uv/) and Docker (Colima works).

```bash
cp .env.example .env          # fill in every empty value; never commit it
make up                       # Qdrant, Postgres and Valkey on localhost
uv sync --all-packages
uv run python -m artlens_ai.setup_api_user
uv run python -m artlens_ai.ingest --source met --limit 200
uv run python -m artlens_ai.build_index
uv run uvicorn artlens_api.main:app --port 8000
```

Then `curl localhost:8000/health`. Before every commit, run `make ci`.

The mobile app and website need Node 26 LTS, the version in [.nvmrc](.nvmrc) (`fnm use` or `nvm use`). CI reads the same file and checks that Node's OpenSSL offers post-quantum TLS (X25519MLKEM768) and ML-KEM/ML-DSA.

### Error tracking (GlitchTip)

API, website and phone app errors can go to GlitchTip (#328). Each part is off until the owner sets its DSN: `GLITCHTIP_DSN` on the box for the API, `GLITCHTIP_DSN_WEBSITE` in Vercel for the website, and `EXPO_PUBLIC_GLITCHTIP_DSN` in `mobile/.env` for the app. Nothing personal or secret is added to a report, the error's own text is filtered by pattern, and the free-plan limits apply. Setup, switches, limits, what is never sent and the one-time check: [docs/error-tracking.md](docs/error-tracking.md). Every error opens a GitHub issue with a fix-by time, by itself.

## Where to read more

| Topic | Read |
|---|---|
| The phone app: run it on your phone | [mobile/README.md](mobile/README.md) |
| The API docs online: endpoints, keys, examples | [ArtLens API on Mintlify](https://bm-6f6fbf1e.mintlify.site/) |
| The API's code: requests, errors, settings | [backend/README.md](backend/README.md) |
| How recognition works, and the AI commands | [ai/README.md](ai/README.md) |
| Docker services, ports and settings | [infra/README.md](infra/README.md) |
| CI, security checks, releases and deploy | [docs/ci-cd.md](docs/ci-cd.md) |
| Running it online on a free InstaBox machine | [docs/instabox.md](docs/instabox.md) |
| Running it on our own server, behind a Cloudflare Tunnel | [docs/own-server.md](docs/own-server.md) |
| Cryptography and post-quantum status | [docs/crypto.md](docs/crypto.md) |
| Error tracking (GlitchTip): setup, limits, what is never sent | [docs/error-tracking.md](docs/error-tracking.md) |
| The API as a container image | [docs/container.md](docs/container.md) |
| Running it on Kubernetes (k3s) in a test area of our own server | [docs/kubernetes.md](docs/kubernetes.md) |
| Load and failure tests for the test cluster | [docs/load-tests.md](docs/load-tests.md) |
| Scan metrics and alerts (Prometheus, Grafana) | [docs/metrics.md](docs/metrics.md) |
| Deploying to the test cluster from `main` (Argo CD), and going back | [docs/argocd.md](docs/argocd.md) |
| Architecture, data model, image sources | [docs/architecture.md](docs/architecture.md) |
| AI testers on phones: the trial's report | [docs/ai-testers.md](docs/ai-testers.md) |
| The plan and roadmap | [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) |
| CI helper scripts | [.github/scripts/README.md](.github/scripts/README.md) |

## Who can see what

This repository is public. Never put a key, a visitor's data, an error message or a private address in code, an issue, a pull request or a log.

| Anyone can open | Private |
|---|---|
| This repository: code, issues, pull requests, releases and workflow runs. The runs' logs need any GitHub account | Repository settings, secrets and security alerts, and the [project board](https://github.com/users/Kishor-git22/projects/4) (owner) |
| [Website](https://artlens.dev/): artworks, Android app download, models, [dashboard](https://artlens.dev/dashboard) | [Team page](https://artlens.dev/team) data: scans, API calls and phones (team key). The page itself opens, but shows nothing without a key. Its list of next steps and risks comes from the public issues |
| The API with a free scan key, which any app or person can get: scanning, artwork images, galleries and their events. Without a key: `/status`, `/status/scans` (whether recent scans go well: yes or no), `/live` and `/updates` (whether the last automated checks passed, the latest release, and test results not merged yet). Everything is in the [API docs](https://bm-6f6fbf1e.mintlify.site/) | Uploading artworks (gallery upload key), team figures (team key), sending test results (results key) and `/health` (only on the server) |
| [Uptime page](https://artlens.betteruptime.com/), also shown on the dashboard, and [SonarCloud](https://sonarcloud.io/project/overview?id=Kishor-git22_image-regonization) results | [GlitchTip](docs/error-tracking.md): error messages, pages and stack traces (members only). The GitHub issue for an error is public, and shows only its type, part, number of events and times |
| [artlens-testers](https://github.com/Kishor-git22/artlens-testers) (#447): the AI testers' code and workflow runs | The testers' reports and screenshots: on the owner's computer, or encrypted there so that only the owner's key opens them |
| The API's [container image](docs/container.md): the same code as here, with no settings, keys, model or pictures | The server, its logs, databases and backups, and the [test cluster](docs/kubernetes.md) on it with its [Argo CD page](docs/argocd.md) (owner) |

Photos sent for a scan are not shown to anyone. They are not stored either, unless the visitor chooses to send one to help improve ArtLens (#494, off for now); only the owner can open those.

Checked without signing in on 31 Dec 2026. A pull request that changes what someone can see updates this table, and every pull request says who can see its change.

## Repository layout

```
backend/   the API (FastAPI)
ai/        recognition: fingerprint, visual words, verification, ingest, evaluation
infra/     Docker Compose for the data services and the metrics
docs/      plan, architecture, CI/CD
mobile/    the phone app (Expo)
data/      git-ignored: museum files, images, keypoints, index data
```

Images and records come from museums that released them as public domain (CC0). Every result shows the museum's credit line.
