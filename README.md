# ArtLens

[![CI](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/actions/workflows/ci.yml)
[![Release](https://github.com/Kishor-git22/image-regonization/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/Kishor-git22/image-regonization/releases)
![Images: CC0 open access](https://img.shields.io/badge/images-CC0%20open%20access-blue)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

Point a phone at an artwork (full, angled, zoomed, partial or on a screen) and see the original image, the artist and the museum credit.

- **Our own recognition engine.** No third-party AI models or services.
- **Open-access images only.** CC0 works from The Met and the Art Institute of Chicago.
- **Honest answers.** Every scan is `match`, `candidates` or `no_match`, never a forced guess.
- **Free and local.** Runs on your own Mac; GitHub holds the code.

<!-- KPI:START -->
## KPIs

Updated daily by a GitHub Action · last run 18 Dec 2026, 17:49 UTC · [full report](docs/kpi/README.md)

| Recognition (overall) | Wrong matches shown | Scan time, p50 (recognised) | Scan time, p95 | Artworks indexed | Automated tests | Test suites, summed time | CI failure rate | Flaky CI runs | PR lead time, median | Releases |
|---|---|---|---|---|---|---|---|---|---|---|
| **96%** 🟢 | **0** 🟢 | **274 ms** 🔴 | **1,068 ms** 🟢 | **10,046** | **1,086** | **2.2 min** 🟢 | **4%** 🟢 | **1%** 🟢 | **23 min** 🟢 | **112** |

![Recognition by view](docs/kpi/recall.svg)

![Scan time](docs/kpi/speed.svg)

![Scan time since the start](docs/kpi/speed-history.svg)

![Test suite time](docs/kpi/suites.svg)

![CI failure and flaky rate](docs/kpi/reliability.svg)

![Delivery per week](docs/kpi/delivery.svg)

<!-- KPI:END -->

## Status

| | |
|---|---|
| Indexed | 10 088 artworks |
| Recall (synthetic views) | full 99% · angled 96% · cluttered 94% · screen 87% · partial 64% · zoomed 23% · **0 wrong answers** |
| Real phone | First iPhone scan recognised end to end (iPhone 14 Pro Max, 0.2–0.7 s) |
| Speed | p95 661 ms per scan, server side, under load |
| After a match (Sticky Lens, #376) | The app stays on the camera and the label follows the artwork: no upload or matching until it is lost. Each finder reading then only moves the label: ~0.75 µs (Jest on the Mac, 200,000 readings; target 1 ms per frame). Phone figure to follow |
| Next | Gallery member uploads, then palette and skeleton recognition; old-camera views; a larger catalog ([plan](docs/MASTER_PLAN.md)) |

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

### Website error tracking (GlitchTip, #387)

Uncaught errors on the website (`website/errors.js`) can go to [GlitchTip](https://glitchtip.com), like the API's ([backend/README.md](backend/README.md#error-tracking-glitchtip-free)). It is off until you set it up:

1. Accept GlitchTip's terms and data processing agreement (DPA) first, the same decision as for the API (#328).
2. Create a JavaScript project in GlitchTip and copy its DSN.
3. In Vercel (project settings → Environment Variables), add `GLITCHTIP_DSN_WEBSITE` yourself (never in git or chat), then redeploy. The build (`website/scripts/glitchtip-config.mjs`) writes it to `/glitchtip.json`. It accepts only `https://<key>@app.glitchtip.com/<project>`, and a wrong value fails the build without printing it. Without the variable, error tracking stays off.

A browser DSN is public by design: it can only send events. What is sent: the error's type and message, and each stack frame's file, function, line and column, plus the page path. Never sent: the query string or `#` part of the URL, headers, cookies, `localStorage` (the team key), user details or IP addresses. URL credentials, query strings, email addresses, tokens of 20+ characters (keys, JWTs) and IP addresses in error messages are replaced with `[redacted]`. The same error goes at most once an hour, at most 3 per page load, and each browser sends at most 10 a day (several tabs open at once can go slightly over), to stay inside the free plan's 1,000 events a month. An error inside the reporter itself is never reported, so it can't loop. The CSP allows `https://app.glitchtip.com` in `connect-src` only; no outside script is loaded. Turn it off by deleting the variable and redeploying.

## Where to read more

| Topic | Read |
|---|---|
| The phone app: run it on your phone | [mobile/README.md](mobile/README.md) |
| The API: endpoints, requests, errors | [backend/README.md](backend/README.md) |
| How recognition works, and the AI commands | [ai/README.md](ai/README.md) |
| Docker services, ports and settings | [infra/README.md](infra/README.md) |
| CI, security checks, releases and deploy | [docs/ci-cd.md](docs/ci-cd.md) |
| Running it online on a free InstaBox machine | [docs/instabox.md](docs/instabox.md) |
| Cryptography and post-quantum status | [docs/crypto.md](docs/crypto.md) |
| Architecture, data model, image sources | [docs/architecture.md](docs/architecture.md) |
| The plan and roadmap | [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) |
| CI helper scripts | [.github/scripts/README.md](.github/scripts/README.md) |

## Repository layout

```
backend/   the API (FastAPI)
ai/        recognition: fingerprint, visual words, verification, ingest, evaluation
infra/     Docker Compose for the data services
docs/      plan, architecture, CI/CD
mobile/    the phone app (Expo)
data/      git-ignored: museum files, images, keypoints, index data
```

Images and records come from museums that released them as public domain (CC0). Every result shows the museum's credit line.
