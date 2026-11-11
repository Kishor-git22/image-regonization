# ArtLens Master Plan

The plan from here to a working product. Tasks are tracked as issues on the [ArtLens Roadmap](https://github.com/users/Kishor-git22/projects/4) board, grouped into [milestones](https://github.com/Kishor-git22/image-regonization/milestones).

## Goal

Point a phone at an artwork (full, angled, zoomed, partial or on a screen) and see the original image, the artist and the museum credit within about a second.

- **Our own AI:** no third-party model weights and no AI services.
- **Open-access images only:** works museums have released as public domain (CC0).
- **Free tools, run locally,** on iPhone and Android.
- **Honest answers:** `match`, `candidates` or `no_match`, never a forced guess.

## Where we are (11 Nov 2026)

| | |
|---|---|
| Catalog | 10 088 CC0 works from The Met and AIC, all indexed |
| Matcher | pHash fast path → visual-words shortlist → SIFT + RANSAC proof. No trained model |
| Recall (synthetic views) | full 99%, angled 94%, screen 88%, partial 64%, zoomed 16%; 3 wrong answers in 400 |
| Speed | p95 77 ms per scan, server side |
| Engineering | Staged CI with security gates and 91% coverage; automatic releases (v1.0.0); 35 labels, 7 milestones, project board |
| Not started | The phone app; real-photo measurements; ArtLens-1 |

## Mistakes so far, and the fixes

| # | Mistake | Fix |
|---|---|---|
| 1 | Three phases of backend work and no app | Build the app next, before more matcher work |
| 2 | Every accuracy number is synthetic | The app gets a photo-collection mode; all gates move to real photos |
| 3 | Our own model was planned as a replacement, on too little data, on a Mac | **ArtLens-1** runs as a parallel track: 200k+ images, crop-to-whole training, free Kaggle GPUs, alongside visual words |
| 4 | A signature model with no labels and 20–40 px signatures | Cut. A signature is treated as a zoomed detail |
| 5 | Aiming for 600k works while zoomed recall halved from 2k to 10k | Cap at 50k curated works until the gates pass |
| 6 | Targets nobody could hit (zoomed 80% from any crop) | The targets below, plus a "step back a little" hint in the app |
| 7 | Keypoints indexed at 512 px, so fine detail is missing | Higher-resolution keypoints (measured +22 points on zoomed) |
| 8 | A 4 096-word vocabulary that won't scale | 64k+ words before growing past 10k works |
| 9 | Descriptors stored as float32 though they are whole numbers | Store as uint8, about 4x smaller |
| 10 | Different artworks can "match" through a shared mount or frame | Reject matches that cover almost nothing; group duplicate records |
| 11 | Planned text-generation and on-device models | Cut. Show the museum's own text |
| 12 | Too much pipeline work for a product with no app | Pipeline work frozen until the app exists |

## Image sources

| Source | Status | Use |
|---|---|---|
| The Met | In use, CC0 verified | Catalog and training |
| Art Institute of Chicago | In use, CC0 verified (descriptions CC BY 4.0) | Catalog and training |
| National Gallery of Art | Planned; licence to verify when added | Catalog and training |
| Rijksmuseum | Planned; free API key; licence to verify | Catalog and training |
| Smithsonian Open Access | Optional | Training |

The **catalog** is the up-to-50k works people can scan. The **training set** is 200k+ images ArtLens-1 learns from; they need not all be scannable. Open Art Images is excluded: no bulk API or licence terms.

## The plan: 12 weeks, two tracks

| Weeks | Milestone | Main track | ArtLens-1 track | Exit gate |
|---|---|---|---|---|
| 1 | Matcher safety and CI | Coverage check, duplicate groups, uint8 descriptors, this plan | — | 0 false matches on the 400-query evaluation |
| 2–4 | Thin phone app | Camera → scan → result (original, matched region, artist, credit); not-sure screen; photo-collection mode | NGA and Rijksmuseum loaders; 200k+ training images | A real scan works on iPhone and Android |
| 5 | Real-photo baseline | Collect 500 labelled photos; first honest numbers | Training code; prototype on the Mac | Baseline recorded per view |
| 6–8 | Matcher fixes | In the order real numbers dictate: higher-res keypoints, larger vocabulary, verify top 30 | Full training on Kaggle; measured against visual words | Targets met, or the gap explained |
| 9–10 | Catalog to 50k | 50k curated works | Ship ArtLens-1 if it passes its gate | Targets hold at 50k |
| 11–12 | Polish and harden | Result screen; auto-start, remote access, backups | — | Demo: 50 real artworks, 45+ right, no wrong match |

### Real-photo targets

| View | Target |
|---|---|
| Full | ≥ 95% |
| Angled | ≥ 90% |
| Screen photo | ≥ 85% |
| Partial | ≥ 70% |
| Zoomed, at least a quarter visible | ≥ 60% |
| Wrong match shown | ≤ 1% |
| p95 scan time on the phone | < 1.5 s |

### Real test set (week 5)

| View | Photos |
|---|---|
| Full | 80 |
| Angled 15–40° | 80 |
| Zoomed (10–40% of the work) | 80 |
| Partial | 60 |
| Screen photo | 60 |
| Signature | 40 |
| Not in the catalog | 100 |

Named `<artwork_id>__<view>__<n>.jpg` in `data/testset/`, measured with `uv run python -m artlens_ai.eval --testset`.

## ArtLens-1: our own model

- **What:** about 20M parameters, random initial weights, trained only on CC0 museum images.
- **Learns:** a zoomed detail or cropped half must land beside its full artwork.
- **Role:** improves the shortlist. Geometry still decides, so a weak model costs recall, never correctness.
- **Ship gate:** beats visual words by 5+ points on real photos. Otherwise the classical matcher stays and the project continues.
- **Compute:** prototype on the Mac; full runs on free Kaggle GPUs.

## Decisions log

| Date | Decision | Why |
|---|---|---|
| Nov 2026 | Retrieval + geometric proof, not a classifier | New works need no retraining; answers are provable |
| Nov 2026 | Tile vectors rejected | Every layout (5–54 points per artwork) made partial and angled worse |
| Nov 2026 | Visual words as the shortlist | Synthetic overall recall 44% → 72%; wrong answers 6 → 3 |
| Nov 2026 | Duplicates grouped by pHash + inliers + coverage | 48 real pairs covered ≥ 98% of each other; 12 look-alikes covered 0% |
| 11 Nov 2026 | App first; real photos gate every decision; ArtLens-1 as a parallel track | Review after Phase 1c |
| 11 Nov 2026 | Keep release v1.0.0 | The number is a label; the repo is private |

## What the owner provides

- A free Kaggle account by week 6.
- About 50 GB of free disk for training images (an external drive is fine).
- An iPhone and an Android phone, and about a day of photo-taking in week 5.

## Working rules

- One branch and one PR per issue; PRs carry the template, labels, milestone, project, a release-ready title and `Closes #N`.
- `make ci` passes locally before every commit.
- No third-party model weights or AI services; CC0 images only.
- No matcher change is decided without real-photo numbers.
