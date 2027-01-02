# ArtLens KPI report

Updated 02 Jan 2027, 16:54 UTC by the KPI job · covering 09 Nov 2026 to 02 Jan 2027.
What it shows is set in [settings.toml](settings.toml). 🟢 / 🔴 = on / off target.

| Recognition (overall) | Wrong matches shown | Scan time, p95 | Artworks indexed | Automated tests | CI pass rate | PR lead time, median | Pull requests merged | Releases | Change failure rate | Time to recover, median | Issues closed | Scan time, p50 (recognised) | Test suites, summed time | CI failure rate | Flaky CI runs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **94%** 🟢 | **0** 🟢 | **1,309 ms** 🟢 | **10,046** | **1,583** | **96%** 🟢 | **25 min** 🟢 | **517** | **185** | **4%** | **3.6 h** | **186** | **274 ms** 🔴 | **9.7 min** 🟢 | **4%** 🟢 | **0%** 🟢 |

## For the CEO

- **Running cost:** $0 a month. Everything is free and runs locally.
- **Catalog:** 10,046 artworks indexed, 20% of the 50,000 cap.
- **Recognition:** 94% of test photos recognised, 0 wrong answers.
- **Delivery:** 517 changes merged, 185 releases.

**Top risks**

1. Recognition is measured on synthetic photos; real phone photos may score lower.
2. The live server's free plan pauses after some hours of running, so a scan can fail until it starts again (\#531).

## For product: recognition

Each step is one change to the matcher. Synthetic test photos are generated from the catalog and flatter
the matcher; real phone photos will replace them.

![Recognition by view](recall.svg)

| Step | Date | Change | Artworks | Overall | Full | Angled | Screen | Partial | Zoomed | Cluttered | Old camera | Not sure | Wrong | Precision (answers) | No answer | p95 |
|--:|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| 1 | 2026-11-10 | Skeleton baseline | 1,348 | 54% | 100% | 60% | 77% | 30% | 3% | — | — | — | 0 | — | — | 156 ms |
| 2 | 2026-11-10 | Skeleton baseline, larger index | 2,102 | 50% | 100% | 72% | 65% | 15% | 0% | — | — | — | 3 | — | — | 68 ms |
| 3 | 2026-11-10 | Match threshold tuned (30 → 40) | 2,102 | 50% | 100% | 72% | 65% | 15% | 0% | — | — | — | 0 | — | — | 69 ms |
| 4 | 2026-11-10 | Skeleton at full catalog | 10,088 | 44% | 98% | 50% | 52% | 21% | 1% | — | — | — | 6 | — | — | — |
| 5 | 2026-11-10 | Visual words shortlist | 10,088 | 72% | 99% | 94% | 88% | 64% | 16% | — | — | — | 3 | — | — | 77 ms |
| 6 | 2026-11-11 | Coverage check | 10,088 | 72% | 99% | 94% | 88% | 65% | 16% | — | — | — | 2 | — | — | 100 ms |
| 7 | 2026-11-12 | Duplicate records grouped | 10,088 | 73% | 99% | 95% | 88% | 68% | 16% | — | — | — | 0 | — | — | 78 ms |
| 8 | 2026-11-12 | Cluttered views added (baseline) | 10,088 | 68% | 97% | 94% | 83% | 64% | 19% | — | — | 5% | 0 | — | — | 580 ms |
| 9 | 2026-11-12 | Centre-crop shortlist | 10,088 | 77% | 99% | 96% | 87% | 64% | 23% | — | — | 6% | 0 | — | — | 661 ms |
| 10 | 2026-11-13 | Old-camera views added (baseline) | 10,079 | 78% | 98% | 98% | 93% | 58% | 20% | 88% | 90% | 6% | 0 | — | — | 148 ms |
| 11 | 2026-11-13 | Any-camera views (baseline) | 10,079 | 74% | 98% | 98% | 93% | 58% | 20% | 88% | 60% | 5% | 0 | — | — | 142 ms |
| 12 | 2026-11-13 | Even-light retry for poor cameras | 10,079 | 78% | 98% | 100% | 95% | 67% | 23% | 88% | 75% | 4% | 0 | — | — | 240 ms |
| 13 | 2026-11-13 | Verify all 50 shortlisted | 10,079 | 81% | 98% | 100% | 95% | 78% | 32% | 88% | 77% | 5% | 0 | — | — | 452 ms |
| 14 | 2026-11-14 | Larger reference images, 1024 px | 10,087 | 82% | 97% | 100% | 97% | 80% | 33% | 95% | 75% | 3% | 0 | — | — | 1050 ms |
| 15 | 2026-11-14 | 32k visual words | 10,087 | 87% | 100% | 100% | 98% | 85% | 45% | 100% | 80% | 3% | 0 | — | — | 1017 ms |
| 16 | 2026-11-14 | Larger test with unknown artworks | 10,087 | 86% | 100% | 100% | 98% | 80% | 53% | 98% | 75% | 5% | 0 | — | — | 1361 ms |
| 17 | 2026-11-15 | Match threshold 30 | 10,046 | 86% | 99% | 98% | 98% | 84% | 56% | 96% | 72% | 4% | 1 | — | — | 1385 ms |
| 18 | 2026-11-15 | 200 candidates with a cheap first pass | 10,045 | 88% | 99% | 98% | 100% | 90% | 64% | 96% | 71% | 4% | 1 | — | — | 1655 ms |
| 19 | 2026-11-16 | Small reference for poor cameras | 10,045 | 90% | 99% | 98% | 100% | 90% | 64% | 96% | 82% | 3% | 1 | — | — | 3496 ms |
| 20 | 2026-11-25 | Nearest artwork measured | 10,045 | 90% | 99% | 98% | 100% | 90% | 64% | 96% | 82% | 3% | 1 | — | — | 2866 ms |
| 21 | 2026-12-03 | Demo: 50 real photos | 10,046 | 94% | — | — | 94% | — | — | — | — | 2% | 0 | — | — | 1687 ms |
| 22 | 2026-12-08 | ArtLens-1 shortlist (seed 41) | 10,045 | 92% | 100% | 100% | 100% | 83% | 72% | 96% | 96% | 4% | 0 | — | — | 512 ms |
| 23 | 2026-12-08 | ArtLens-1 shortlist (seed 13) | 10,045 | 92% | 100% | 97% | 96% | 90% | 69% | 100% | 89% | 3% | 0 | — | — | 545 ms |
| 24 | 2026-12-08 | ArtLens-1 shortlist after review (seed 41): words top 10 + ArtLens-1 top 10, crops re-fingerprinted, well-lit misses get a words-only top-50 pass (\#238) | 10,045 | 92% | 100% | 100% | 100% | 83% | 69% | 96% | 96% | 4% | 0 | — | — | 802 ms |
| 25 | 2026-12-08 | ArtLens-1 shortlist after review (seed 29): words top 10 + ArtLens-1 top 10, crops re-fingerprinted, well-lit misses get a words-only top-50 pass (\#238) | 10,045 | 95% | 100% | 100% | 100% | 93% | 86% | 100% | 86% | 5% | 0 | — | — | 827 ms |
| 26 | 2026-12-11 | faint-artworks | 10,046 | 94% | 100% | 100% | 99% | 92% | 81% | 98% | 88% | 4% | 1 | — | — | 698 ms |
| 27 | 2026-12-14 | multi-crop index seed 41 | 10,046 | 96% | 100% | 100% | 100% | 83% | 90% | 100% | 96% | 4% | 0 | — | — | 873 ms |
| 28 | 2026-12-14 | multi-crop index seed 13 | 10,046 | 94% | 100% | 100% | 100% | 86% | 79% | 100% | 89% | 3% | 0 | — | — | 936 ms |
| 29 | 2026-12-14 | multi-crop index seed 29 | 10,046 | 95% | 100% | 100% | 100% | 93% | 86% | 100% | 86% | 4% | 0 | — | — | 940 ms |
| 30 | 2026-12-14 | fast path off seed 41 | 10,046 | 96% | 100% | 100% | 100% | 83% | 90% | 100% | 96% | 4% | 0 | — | — | 1330 ms |
| 31 | 2026-12-14 | fast path on seed 41 | 10,046 | 96% | 100% | 100% | 100% | 86% | 90% | 100% | 96% | 4% | 0 | — | — | 849 ms |
| 32 | 2026-12-14 | fast path off seed 13 | 10,046 | 94% | 100% | 100% | 100% | 86% | 79% | 100% | 89% | 3% | 0 | — | — | 2380 ms |
| 33 | 2026-12-14 | fast path on seed 13 | 10,046 | 94% | 100% | 100% | 100% | 90% | 79% | 100% | 89% | 2% | 0 | — | — | 2438 ms |
| 34 | 2026-12-14 | fast path off seed 29 | 10,046 | 95% | 100% | 100% | 100% | 93% | 86% | 100% | 86% | 4% | 0 | — | — | 1330 ms |
| 35 | 2026-12-14 | fast path on seed 29 | 10,046 | 96% | 100% | 100% | 100% | 97% | 86% | 100% | 86% | 3% | 0 | — | — | 1068 ms |
| 36 | 2026-12-30 | Sure-Shot measured confidence | 10,046 | 94% | 100% | 100% | 100% | 94% | 78% | 100% | 84% | 3% | 0 | 100.0% (1,262) 🟢 | 9.9% | 950 ms |
| 37 | 2026-12-31 | Shared stamps do not count | 10,046 | 94% | 100% | 100% | 100% | 95% | 78% | 100% | 84% | 3% | 0 | 100.0% (1,273) 🟢 | 9.1% | 1309 ms |

### Hard photos

Generated photos in difficult gallery conditions, sent as the app sends them: reflections in the glass, dim
light, a moving phone, 45 to 70 degrees from the side, or only a quarter to 60% of each side in view.
They are never mixed with the figures above.

| Step | Date | Change | Photos | Recognised | Glare | Dim light | Blur | Steep angle | Cut off | Precision (answers) | Wrong | Wrong on unknown artworks | p95 |
|--:|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| 1 | 2026-12-31 | Before the steep-angle try | 1,200 | 83% | 98% | 74% | 84% | 64% | 95% | 100.0% (784) 🟢 | 0 | 0 of 200 | 1773 ms |
| 2 | 2026-12-31 | Steep-angle try | 1,200 | 89% | 98% | 74% | 84% | 94% | 95% | 100.0% (864) 🟢 | 0 | 0 of 200 | 2185 ms |

## Models under test

Every model answers the same generated test photos. Most of the artworks were also in the training set, as
catalogue images; "Never trained on" counts the ones kept out of it. A gain or loss counts as "no clear
difference" when luck alone would explain it at least 1 time in 20.
Scan times are shown only when all models were timed in one session on the same machine.
Compare them only with each other. The p50 depends mostly on how many photos the quick check answers, and
that check is tuned for the model in use, so look at the average times below as well.

![Photos missed by each model](models.svg)

| Model | Recognised | Never trained on | Partial | Old camera | Zoomed | Wrong matches | Scan time, p50 | Size | Against ArtLens Logic |
|---|--:|--:|--:|--:|--:|--:|--:|--:|---|
| ArtLens Logic | 93.6% | 187 of 197 | 93.0% | 87.0% | 76.0% | 1 | 58 ms | 88.4 MB | in use |
| DINOv2 baseline | 93.6% | 187 of 197 | 93.0% | 87.5% | 75.5% | 1 | 116 ms | 88.4 MB | no clear difference (+2 / −2 photos) |
| DINOv2 strong | 94.0% | 188 of 197 | 94.0% | 87.5% | 77.0% | 1 | 143 ms | 88.4 MB | no clear difference (+5 / −0 photos) |
| DINOv3 strong | 93.6% | 187 of 197 | 92.5% | 86.5% | 76.5% | 1 | 138 ms | 86.7 MB | no clear difference (+2 / −3 photos) |

**Average recognition time** (seconds per scan, in a separate run of 600 photos, 75 of them of artworks that are not in ArtLens and count as "not recognised"; the models took turns on one computer)

![Average scan time of each model](model-times.svg)

| Average time per scan | All photos | Recognised | Not recognised | Full | Angled | Screen | Cluttered | Partial | Old camera | Zoomed |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| ArtLens Logic | 0.26 s | 0.12 s | 0.93 s | 0.18 s | 0.18 s | 0.18 s | 0.22 s | 0.28 s | 0.33 s | 0.43 s |
| DINOv2 baseline | 0.25 s | 0.13 s | 0.85 s | 0.17 s | 0.17 s | 0.20 s | 0.22 s | 0.28 s | 0.31 s | 0.41 s |
| DINOv2 strong | 0.27 s | 0.15 s | 0.88 s | 0.16 s | 0.19 s | 0.24 s | 0.24 s | 0.25 s | 0.33 s | 0.47 s |
| DINOv3 strong | 0.26 s | 0.15 s | 0.84 s | 0.15 s | 0.19 s | 0.22 s | 0.23 s | 0.29 s | 0.36 s | 0.41 s |

Each step is the average of the scans that ran it. Harder photos run more steps, and which photos those are
differs per model, so compare the whole scans, not one step. Some steps contain others and don't add up.

| Average time per step | ArtLens Logic | DINOv2 baseline | DINOv2 strong | DINOv3 strong |
|---|--:|--:|--:|--:|
| Open photo | 0.005 s | 0.005 s | 0.006 s | 0.005 s |
| AI model | 0.039 s | 0.040 s | 0.039 s | 0.027 s |
| Quick check | 0.004 s | 0.004 s | 0.004 s | 0.005 s |
| Find details | 0.092 s | 0.086 s | 0.087 s | 0.082 s |
| Exact copy check | 0.006 s | 0.006 s | 0.006 s | 0.005 s |
| Shortlist | 0.070 s | 0.061 s | 0.065 s | 0.057 s |
| AI zoom check | 0.021 s | 0.020 s | 0.021 s | 0.019 s |
| Load candidates | 0.032 s | 0.018 s | 0.020 s | 0.019 s |
| Narrow down | 0.051 s | 0.047 s | 0.041 s | 0.038 s |
| Compare shapes | 0.019 s | 0.018 s | 0.016 s | 0.015 s |
| Zoomed search | 0.225 s | 0.209 s | 0.209 s | 0.204 s |
| Wider search | 0.267 s | 0.245 s | 0.248 s | 0.248 s |
| Retry, better light | 0.258 s | 0.246 s | 0.260 s | 0.251 s |
| Retry, low detail | 0.078 s | 0.073 s | 0.091 s | 0.095 s |
| Retry, steep angle | 0.276 s | 0.250 s | 0.261 s | 0.246 s |

**Training rounds** (loss: lower is better; compare it only between models with the same settings)

| Model | Base | Settings | Loss per round | Time |
|---|---|---|---|--:|
| DINOv2 baseline | dinov2-small | `--epochs 2` | 0.116 → 0.072 | 0.8 h |
| DINOv2 strong | dinov2-small | `--epochs 6 --layers 6 --views 2 --batch 64 --hard-negatives --amp` | 0.244 → 0.156 → 0.115 → 0.115 → 0.096 → 0.092 | 3.5 h |
| DINOv3 strong | dinov3-vits16 | `--epochs 6 --layers 6 --views 2 --batch 64 --hard-negatives --amp` | 0.294 → 0.162 → 0.129 → 0.112 → 0.100 → 0.093 | 3.4 h |

## Scan speed

Server time per scan, for every test run: live phone sessions (`artlens_ai.speed phone`), demos and evaluations (`eval --kpi`). Recognised and not-recognised scans are kept apart.

![Scan time](speed.svg)

![Scan time since the start](speed-history.svg)

| Run | Date | Source | What was tested | Ref | Scans | Recognised p50 | p95 | Not recognised p50 | p95 | Slowest stages (median) |
|--:|---|---|---|---|--:|--:|--:|--:|--:|---|
| 1 | 2026-12-03 | demo | 50-artwork phone demo (before \#234, \#236) | \#221 | 62 (50 recognised) | 949 ms 🔴 | 1,687 ms | 1,294 ms | 1,636 ms | — |
| 2 | 2026-12-07 | phone | Live phone scans, tapped (after \#231, \#234, \#236) | \#236 | 12 (12 recognised) | 227 ms 🔴 | 378 ms | — | — | fingerprint 78 ms, words 77 ms, crops 36 ms |
| 3 | 2026-12-07 | phone | Live phone scans, Hands-free slideshow | \#239 | 21 (17 recognised) | 274 ms 🔴 | 533 ms | 1,696 ms | 1,724 ms | light 403 ms, crops 109 ms, words 92 ms |
| 4 | 2026-12-08 | eval | ArtLens-1 shortlist (seed 41): words top 10 + ArtLens-1 top 10, crop reuse, light gate 150 (\#238) |  | 400 (177 recognised) | 142 ms 🔴 | 213 ms | 400 ms | 548 ms | light 199 ms, lowres 120 ms, fingerprint 60 ms |
| 5 | 2026-12-08 | eval | ArtLens-1 shortlist (seed 13): words top 10 + ArtLens-1 top 10, crop reuse, light gate 150 (\#238) |  | 400 (177 recognised) | 156 ms 🔴 | 262 ms | 423 ms | 578 ms | light 216 ms, lowres 116 ms, fingerprint 69 ms |
| 6 | 2026-12-08 | eval | ArtLens-1 shortlist after review (seed 41): words top 10 + ArtLens-1 top 10, crops re-fingerprinted, well-lit misses get a words-only top-50 pass (\#238): seed 41 held out of training; seed 29 not |  | 400 (176 recognised) | 140 ms 🔴 | 273 ms | 660 ms | 848 ms | light 289 ms, crops 230 ms, lowres 118 ms |
| 7 | 2026-12-08 | eval | ArtLens-1 shortlist after review (seed 29): words top 10 + ArtLens-1 top 10, crops re-fingerprinted, well-lit misses get a words-only top-50 pass (\#238): seed 41 held out of training; seed 29 not |  | 400 (180 recognised) | 170 ms 🔴 | 370 ms | 686 ms | 865 ms | light 301 ms, crops 248 ms, lowres 119 ms |
| 8 | 2026-12-11 | eval | faint-artworks: Faint catalogue artworks (pencil sketches) stored with light-evened keypoints, \#323 |  | 1600 (1260 recognised) | 148 ms 🔴 | 382 ms | 623 ms | 847 ms | light 265 ms, crops 149 ms, lowres 105 ms |
| 9 | 2026-12-14 | eval | multi-crop index seed 41: \#268: up to 10 crop-only artworks added to the shortlist |  | 400 (183 recognised) | 154 ms 🔴 | 304 ms | 668 ms | 938 ms | light 306 ms, crops 228 ms, lowres 128 ms |
| 10 | 2026-12-14 | eval | multi-crop index seed 13: \#268: up to 10 crop-only artworks added to the shortlist |  | 400 (181 recognised) | 184 ms 🔴 | 434 ms | 790 ms | 1,001 ms | light 342 ms, crops 272 ms, lowres 122 ms |
| 11 | 2026-12-14 | eval | multi-crop index seed 29: \#268: up to 10 crop-only artworks added to the shortlist |  | 400 (182 recognised) | 190 ms 🔴 | 439 ms | 778 ms | 1,015 ms | light 341 ms, crops 272 ms, lowres 130 ms |
| 12 | 2026-12-14 | eval | fast path off seed 41: \#269 ArtLens-1 answers alone when sure |  | 200 (183 recognised) | 293 ms 🔴 | 1,041 ms | 1,033 ms | 3,000 ms | light 400 ms, crops 190 ms, lowres 163 ms |
| 13 | 2026-12-14 | eval | fast path on seed 41: \#269 ArtLens-1 answers alone when sure |  | 200 (185 recognised) | 74 ms 🟢 | 445 ms | 914 ms | 1,126 ms | light 402 ms, crops 195 ms, lowres 155 ms |
| 14 | 2026-12-14 | eval | fast path off seed 13: \#269 ArtLens-1 answers alone when sure |  | 200 (181 recognised) | 593 ms 🔴 | 1,663 ms | 2,211 ms | 4,615 ms | light 576 ms, crops 313 ms, lowres 278 ms |
| 15 | 2026-12-14 | eval | fast path on seed 13: \#269 ArtLens-1 answers alone when sure |  | 200 (183 recognised) | 258 ms 🔴 | 1,887 ms | 2,081 ms | 4,359 ms | light 623 ms, lowres 404 ms, crops 371 ms |
| 16 | 2026-12-14 | eval | fast path off seed 29: \#269 ArtLens-1 answers alone when sure |  | 200 (182 recognised) | 391 ms 🔴 | 985 ms | 1,330 ms | 1,727 ms | light 451 ms, crops 242 ms, lowres 202 ms |
| 17 | 2026-12-14 | eval | fast path on seed 29: \#269 ArtLens-1 answers alone when sure |  | 200 (185 recognised) | 117 ms 🔴 | 811 ms | 1,146 ms | 1,815 ms | light 431 ms, crops 202 ms, lowres 164 ms |
| 18 | 2026-12-30 | eval | Sure-Shot measured confidence (seed 202) | \#381 | 1600 (1262 recognised) | 62 ms 🟢 | 444 ms | 826 ms | 1,275 ms | wide 357 ms, light 346 ms, crops 210 ms |

Live phone scans, recognised p50: **949 ms → 274 ms** (-71%), 2026-12-03 (50 scans) to 2026-12-07 (17 scans). Evaluation rows are left out: they run offline.

## API

27 endpoints, 513 API tests. These are internal targets (SLOs). An SLA, a promise to
paying customers, comes only once the app is live.

| Endpoint | Method |
|---|---|
| `/openapi.json` | GET |
| `/docs` | GET |
| `/redoc` | GET |
| `/health` | GET |
| `/status` | GET |
| `/status/scans` | GET |
| `/live` | GET |
| `/updates` | GET |
| `/v1/register` | POST |
| `/v1/scan` | POST |
| `/v1/contributions` | GET |
| `/v1/contributions` | POST |
| `/v1/contributions/delete` | POST |
| `/v1/artworks/{artwork_id}/skeleton` | GET |
| `/v1/artworks/{artwork_id}/image` | GET |
| `/v1/team/scans` | GET |
| `/v1/team/calls` | GET |
| `/v1/team/slowest` | GET |
| `/v1/team/devices` | GET |
| `/v1/team/photos` | GET |
| `/v1/team/photos/{photo_id}/image` | GET |
| `/v1/team/photos/{photo_id}/reason` | POST |
| `/v1/team/photos/{photo_id}/delete` | POST |
| `/v1/team/openapi.json` | GET |
| `/v1/galleries` | GET |
| `/v1/galleries/{gallery_id}/events` | GET |
| `/v1/events/{event_id}/artworks` | POST |

| Measure | Target (SLO) | Now | How it is measured |
|---|---|---|---|
| Scan time, p95 | ≤ 1,500 ms | 1,309 ms 🟢 | Server-side, from the latest evaluation run |
| Scan time, p50 | — | 99 ms | Server-side, from the latest evaluation run |
| Availability | 99.5% | Not measured yet: needs the deployed API | Share of minutes /health answers |
| Server error rate | ≤ 1.0% | Not measured yet: needs the deployed API | 5xx responses / all responses |
| Rate-limited requests | ≤ 2.0% | Not measured yet: needs the deployed API | 429 responses / all scans |

### Weak networks

Real scans through a throttled connection on 2026-11-13 (`.github/scripts/network_timing.py`): photo sent, matched, and the small result image shown.

| Network | Speed down / up | Delay | Photo | Scan (median) | Photo to result | Target | Failed |
|---|--:|--:|--:|--:|--:|--:|--:|
| 2G / EDGE | 150 / 100 kbit/s | 500 ms | 55 KB | 5.6 s | 9.4 s | 12 s ✅ | 0 |
| 3G | 1,000 / 500 kbit/s | 200 ms | 55 KB | 1.4 s | 2.1 s | 4 s ✅ | 0 |
| 4G | 10,000 / 5,000 kbit/s | 60 ms | 55 KB | 0.3 s | 0.4 s | — | 0 |
| 2G / EDGE | 150 / 100 kbit/s | 500 ms | 117 KB | 11.8 s | 14.4 s | 12 s ❌ | 0 |
| 3G | 1,000 / 500 kbit/s | 200 ms | 117 KB | 2.6 s | 3.1 s | 4 s ✅ | 0 |

## For the CTO: engineering health

| DORA metric | Value | How it is measured |
|---|--:|---|
| Release frequency | 185 | Published GitHub releases |
| Lead time for changes | 25 min | Pull request opened to merged, median |
| Change failure rate | 4% | Share of CI runs on main that failed |
| Time to recover | 3.6 h | Failed CI run on main to the next passing one, median |

![Test functions](tests.svg)

## CI tools and tests

From the last 100 CI runs' step timings. CI failure rate 4%, flaky runs 0%, passing pipeline median 6.2 min.

![Test suite time](suites.svg)

![Lint tool time](lint.svg)

![Security tool time](security.svg)

![CI failure and flaky rate](reliability.svg)

| Group | Tool or suite | Runs | Failed | Median | p95 | Slowest | Latest |
|---|---|--:|--:|--:|--:|--:|---|
| Lint | Mobile lint | 48 | 0% | 5 s | 7 s | 7 s | ✅ |
| Lint | Mobile type-check | 48 | 0% | 3 s | 4 s | 4 s | ✅ |
| Lint | Ruff format | 92 | 0% | < 1 s | 1 s | 1 s | ✅ |
| Lint | Ruff lint | 92 | 0% | < 1 s | 1 s | 1 s | ✅ |
| Security | Bandit | 89 | 0% | 1 s | 2 s | 2 s | ✅ |
| Security | Gitleaks | 59 | 0% | < 1 s | 1 s | 1 s | ✅ |
| Security | Semgrep | 86 | 0% | 24 s | 31 s | 34 s | ✅ |
| Security | Trivy | 35 | 0% | 25 s | 29 s | 31 s | ✅ |
| Security | npm audit | 48 | 0% | 1 s | 2 s | 2 s | ✅ |
| Security | pip-audit | 141 | 0% | 1 s | 3 s | 4 s | ✅ |
| Tests | AI tests | 35 | 0% | 109 s | 2.2 min | 2.3 min | ✅ |
| Tests | API tests | 35 | 0% | 56 s | 78 s | 100 s | ✅ |
| Tests | CI script tests | 32 | 0% | 2.0 min | 2.4 min | 2.5 min | ✅ |
| Tests | Coverage merge | 35 | 0% | 3 s | 3 s | 4 s | ✅ |
| Tests | Mobile tests | 48 | 0% | 22 s | 26 s | 27 s | ✅ |
| Tests | Website tests (Playwright) | 52 | 0% | 4.5 min | 6.0 min | 6.2 min | ✅ |

## Delivery

![Delivery per week](delivery.svg)

**Milestones**

| Milestone | Due | Closed | Open | Progress |
|---|---|--:|--:|---|
| Week 1 – Matcher safety and CI | 2026-11-18 | 13 | 0 | ██████████ 100% |
| Weeks 2–4 – Thin phone app | 2026-12-09 | 26 | 0 | ██████████ 100% |
| Week 5 – Hard conditions | 2026-12-16 | 8 | 0 | ██████████ 100% |
| Weeks 6–8 – Matcher fixes | 2027-01-06 | 22 | 0 | ██████████ 100% |
| ArtLens-1 – Our own model | 2027-01-20 | 12 | 6 | ███████░░░ 67% |
| Weeks 9–10 – Catalog to 50k works | 2027-01-20 | 3 | 0 | ██████████ 100% |
| Weeks 11–12 – Polish and harden | 2027-02-03 | 295 | 7 | ██████████ 98% |

## Daily

| Period | PRs merged | Lead time (median) | CI runs | CI passed | CI time (median) | Releases | Issues closed | Tests |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| Sat 02 Jan | 45 | 16 min | 101 | 100% | 8.2 min | 14 | 17 | 1583 |
| Fri 01 Jan | 45 | 22 min | 109 | 99% | 8.4 min | 14 | 10 | 1553 |
| Thu 31 Dec | 34 | 24 min | 87 | 95% | 7.6 min | 8 | 17 | 1461 |
| Wed 30 Dec | 29 | 16 min | 52 | 100% | 6.8 min | 10 | 12 | 1273 |
| Tue 29 Dec | 30 | 22 min | 53 | 87% | 6.6 min | 9 | 12 | 1279 |
| Mon 28 Dec | 11 | 1.3 h | 27 | 100% | 6.6 min | 3 | 3 | 1196 |
| Sat 26 Dec | 7 | 20 min | 15 | 100% | 6.2 min | 2 | 3 | 1190 |
| Thu 24 Dec | 3 | 21.8 h | 8 | 88% | 7.0 min | 1 | 2 | — |
| Wed 23 Dec | 2 | 14.7 h | 7 | 29% | 4.7 min | 1 | 0 | — |
| Tue 22 Dec | 24 | 1.7 h | 60 | 87% | 6.6 min | 5 | 7 | 1161 |
| Mon 21 Dec | 3 | 6.2 h | 11 | 100% | 6.3 min | 1 | 1 | 1112 |
| Sun 20 Dec | 1 | 21.3 h | 3 | 100% | 6.7 min | 0 | 0 | — |
| Sat 19 Dec | 9 | 4.3 h | 21 | 100% | 6.4 min | 3 | 3 | 1111 |
| Fri 18 Dec | 15 | 50 min | 29 | 100% | 6.2 min | 6 | 5 | 1107 |
| Thu 17 Dec | 5 | 1.1 h | 16 | 100% | 6.2 min | 2 | 3 | 1034 |
| Wed 16 Dec | 3 | 18.8 h | 10 | 100% | 5.8 min | 1 | 1 | 1034 |
| Tue 15 Dec | 24 | 5.2 h | 61 | 100% | 5.6 min | 6 | 3 | 1034 |
| Mon 14 Dec | 5 | 34 min | 19 | 100% | 5.8 min | 2 | 0 | 1017 |
| Sat 12 Dec | 3 | 6.5 h | 5 | 100% | 5.8 min | 1 | 2 | — |
| Fri 11 Dec | 7 | 50 min | 18 | 100% | 6.0 min | 2 | 4 | — |
| Thu 10 Dec | 15 | 1.9 h | 33 | 82% | 4.2 min | 8 | 7 | 954 |
| Wed 09 Dec | 10 | 44 min | 20 | 100% | 4.1 min | 5 | 3 | 858 |
| Tue 08 Dec | 15 | 49 min | 33 | 97% | 4.2 min | 7 | 3 | 850 |
| Mon 07 Dec | 9 | 5.1 h | 18 | 100% | 3.7 min | 2 | 4 | 711 |
| Sun 06 Dec | 8 | 15 min | 15 | 100% | 3.7 min | 4 | 1 | 666 |
| Sat 05 Dec | 0 | — | 0 | — | — | 0 | 0 | 632 |
| Fri 04 Dec | 1 | — | 1 | 100% | 3.6 min | 1 | 0 | 632 |
| Thu 03 Dec | 7 | 27 min | 14 | 100% | 4.7 min | 3 | 4 | 632 |
| Wed 02 Dec | 2 | 9.4 h | 4 | 50% | 2.7 min | 1 | 1 | 601 |
| Mon 30 Nov | 13 | 49 min | 23 | 96% | 7.2 min | 5 | 7 | 601 |
| Fri 27 Nov | 5 | 46 min | 12 | 100% | 5.8 min | 2 | 3 | 556 |
| Thu 26 Nov | 16 | 25 min | 25 | 80% | 8.0 min | 7 | 6 | 528 |
| Wed 25 Nov | 11 | 1.2 h | 18 | 100% | 3.3 min | 5 | 2 | 478 |
| Tue 24 Nov | 6 | 12 min | 8 | 100% | 3.6 min | 2 | 1 | 445 |
| Mon 23 Nov | 0 | — | 3 | 100% | 3.6 min | 0 | 0 | 438 |
| Sun 22 Nov | 0 | — | 0 | — | — | 0 | 0 | 438 |
| Sat 21 Nov | 4 | 4.7 h | 4 | 100% | 3.3 min | 1 | 0 | 438 |
| Fri 20 Nov | 4 | 9 min | 6 | 100% | 3.3 min | 2 | 2 | 438 |
| Thu 19 Nov | 5 | 6 min | 7 | 100% | 3.5 min | 3 | 2 | 438 |
| Wed 18 Nov | 0 | — | 0 | — | — | 0 | 0 | 438 |
| Tue 17 Nov | 3 | 5 min | 5 | 100% | 3.2 min | 1 | 2 | 438 |
| Mon 16 Nov | 10 | 4 min | 12 | 100% | 3.1 min | 4 | 3 | 419 |
| Sun 15 Nov | 7 | 6 min | 10 | 100% | 3.1 min | 4 | 3 | 392 |
| Sat 14 Nov | 5 | 4 min | 8 | 100% | 2.8 min | 2 | 2 | 364 |
| Fri 13 Nov | 37 | 3 min | 41 | 95% | 2.8 min | 20 | 18 | 334 |
| Thu 12 Nov | 5 | 7 min | 8 | 88% | 2.9 min | 2 | 3 | 231 |
| Wed 11 Nov | 11 | 3 min | 15 | 93% | 2.6 min | 3 | 4 | 179 |
| Tue 10 Nov | 3 | 3 min | 7 | 86% | 0.9 min | 0 | 0 | 142 |

## Weekly

| Period | PRs merged | Lead time (median) | CI runs | CI passed | CI time (median) | Releases | Issues closed | Tests |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| 28 Dec – 03 Jan | 194 | 23 min | 429 | 97% | 7.6 min | 58 | 71 | 1583 |
| 21 Dec – 27 Dec | 39 | 1.7 h | 101 | 86% | 6.3 min | 10 | 13 | 1190 |
| 14 Dec – 20 Dec | 62 | 1.1 h | 159 | 100% | 5.9 min | 20 | 15 | 1111 |
| 07 Dec – 13 Dec | 59 | 1.1 h | 127 | 94% | 4.2 min | 25 | 23 | 954 |
| 30 Nov – 06 Dec | 31 | 26 min | 57 | 95% | 4.6 min | 14 | 13 | 666 |
| 23 Nov – 29 Nov | 38 | 30 min | 66 | 92% | 3.8 min | 16 | 12 | 556 |
| 16 Nov – 22 Nov | 26 | 5 min | 34 | 100% | 3.2 min | 11 | 9 | 438 |
| 09 Nov – 15 Nov | 68 | 3 min | 89 | 94% | 2.8 min | 31 | 30 | 392 |

## Bi-weekly

| Period | PRs merged | Lead time (median) | CI runs | CI passed | CI time (median) | Releases | Issues closed | Tests |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| 21 Dec – 03 Jan | 233 | 25 min | 530 | 95% | 7.2 min | 68 | 84 | 1583 |
| 07 Dec – 20 Dec | 121 | 1.1 h | 286 | 98% | 5.2 min | 45 | 38 | 1111 |
| 23 Nov – 06 Dec | 69 | 26 min | 123 | 93% | 4.1 min | 30 | 25 | 666 |
| 09 Nov – 22 Nov | 94 | 4 min | 123 | 96% | 2.9 min | 42 | 39 | 438 |

## Monthly

| Period | PRs merged | Lead time (median) | CI runs | CI passed | CI time (median) | Releases | Issues closed | Tests |
|---|--:|--:|--:|--:|--:|--:|--:|--:|
| Jan 2027 | 90 | 21 min | 210 | 100% | 8.3 min | 28 | 27 | 1583 |
| Dec 2026 | 282 | 44 min | 640 | 95% | 6.2 min | 94 | 101 | 1461 |
| Nov 2026 | 145 | 6 min | 212 | 95% | 3.2 min | 63 | 58 | 601 |

## Definitions

- **Recognition:** share of test photos answered with the right artwork.
- **Wrong match:** a confident answer naming a different artwork. "Not sure" answers ask the user instead.
- **CI pass rate:** completed CI runs that passed, on every branch.
- **Lead time:** pull request opened to merged; release pull requests are left out.
- **Scan time (recognised):** server time of scans answered with a match (a wrong match counts too); misses are counted apart. The README tile and the before/after line use live phone sessions only.
- **CI failure rate:** completed CI runs whose latest attempt failed. **Flaky:** passed only on a re-run of the same commit; GitHub keeps only the latest attempt, so a run never re-run is not counted.
- **Test suites, summed time:** the median of each test step added up; jobs run in parallel, so CI itself is shorter.
- **Tool and suite time:** how long each CI step took, from GitHub's step timings.
