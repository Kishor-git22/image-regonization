# ArtLens recognition (`artlens_ai`)

Everything that turns a photo into an answer, plus the commands that fill the catalog and the search index. Every signal is computed by our own code from our own CC0 images, except one: the ArtLens-1 embedding, a model we fine-tuned from Meta's DINOv2-small on those images (see [ArtLens-1](#artlens-1)).

## How a scan is decided

![Flowchart: ArtLens-1 answers at once when it is very sure. Otherwise ArtLens finds points, makes a short list and counts the points that agree. 30 or more is a match, 12 to 29 is a question, under 12 is no match.](../docs/diagrams/scan.svg)

In detail:

```
photo ─► ArtLens-1 vector ── top artwork ≥ 0.80 and ≥ 0.15 ahead of the next? ──► match (no SIFT)
   ▼ not that sure, or no model
 fingerprint (resize to 1 024 px; pHash; SIFT keypoints)
   ├─► pHash lookup in Valkey ── near-identical copy? ──► verify ──► match
   ▼
 SIFT keypoints ─► visual words ─► sparse search in Qdrant ─► top 200 (50 on the even-light retry)
   or, with ArtLens-1: words top 10 + ArtLens-1 top 10 (cosine search in Qdrant)
   + up to 10 more artworks that only one of their 14 crops found (ArtLens-1 against every artwork's crops)
   + centre crops (70%, 50%) of the photo ─► visual words ─► top 10 each
   ▼
 cheap first pass per candidate (every 4th photo point; ≥ 5 matches to go on)
   ▼
 SIFT + RANSAC against the candidates that passed ─► inlier count + where the photo sits on the original
   ▼
 ≥ 30 inliers ─► match      12–29 ─► candidates      < 12 ─► no_match
   ▼ no match, and the photo gave < 250 SIFT points (a poor camera)
 even light, 384 px ─► words of each artwork's 384 px reference ─► top 50 ─► same proof
   ─► ≥ 30 inliers and ≥ 50% of the artwork in view ─► match

 any photo still without a sure match, when ArtLens-1 is in use:
   ▼
 the middle of the photo stretched 2.4× sideways (taken from far to the side) ─► ArtLens-1, words, same proof ─► match
```

- **pHash** catches screenshots and re-saved copies in milliseconds.
- **Visual words** build the shortlist. Each SIFT keypoint is mapped to its nearest "word" in a 32 768-word vocabulary learned from our own artworks, and every artwork becomes a sparse tf-idf vector. A zoomed or cropped photo still shares many words with the full work.
- **Centre crops** keep a busy background (a wall, a keyboard, a frame) from drowning the artwork: people aim at what they photograph. On the first real iPhone scan the artwork wasn't in the whole photo's top 50, but ranked 9th in the 50% crop.
- **SIFT + RANSAC** is the proof: a homography with many consistent keypoints only exists between two views of the same flat surface. Vectors shortlist; geometry decides, except when ArtLens-1 is sure enough to answer alone (`FAST_PATH` in [Tuned values](#tuned-values)).
- **ArtLens-1** shortlists by what the whole picture looks like, so ~20 candidates are checked instead of 200 and a miss is about 1.6× faster (p50 1071 → 660 ms on held-out seed 41). With it, the even-light retry runs only on photos whose light spans less than 150 of 255; brighter misses get the retry's wider words-only shortlist instead. Without the model or its stored vectors, everything works as before.
- **Artwork crops** (#268) let ArtLens-1 find a close-up: every artwork is also stored as 14 crops (four quarters and the centre at half size, a 3×3 grid at a third), and up to 10 artworks that only a crop found are added after the whole-image top 10, which stays whole. Used only once 99% of the artworks with an ArtLens-1 vector have their crops (artworks under 96 px on a side get none, so more than 1% of those keeps crops off; the build's `crops_too_small` says how many); `CROP_EMBEDDINGS=false` turns it off.
- **Steep angles** (#377): a photo taken 45 to 70 degrees from the side squeezes the artwork's width. When nothing else was a sure match and ArtLens-1 is in use, the middle of the photo is stretched back and checked once more. It only ever adds a sure match, and `STEEP_ANGLE=false` turns it off. The matched region is then only the part in the photo's middle.
- Until a vocabulary has been built, the shortlist falls back to the older skeleton (edge) vector.

## Commands

Run from the repository root, with the data services up (`make up`).

| Command | What it does |
|---|---|
| `uv run python -m artlens_ai.ingest --source met --limit 200` | Adds up to 200 **new** CC0 works and their images. `--source aic` for the Art Institute of Chicago. Safe to stop and re-run |
| `uv run python -m artlens_ai.refresh_text` | Counts the stored Art Institute of Chicago descriptions and artists that the museum's file would correct. `--apply` stores them |
| `make model` | Downloads ArtLens-1 from the repository's `artlens-1` release with your GitHub login (`gh auth login`) into `data/models/` and checks its SHA-256. Run before `build_index` |
| `uv run python -m artlens_ai.build_index` | Fingerprints every stored artwork, trains the vocabulary the first time, stores every artwork's words and, with the model, its ArtLens-1 vector and the vectors of its 14 crops. Resumable. `--rebuild` redoes everything; `--rebuild-vocabulary` retrains the words; `--refill-cache` fills Valkey's fast lookup again after a restore on a new machine |
| `uv run python -m artlens_ai.eval --synthetic 1400 --unknown 200` | Measures recall, wrong matches and speed on generated phone-like views: 200 per view type, plus 200 views of artworks we do not hold, where any match is a mistake (fetch those once with `--fetch-unknown 200`). It also prints how often each reported confidence was right. Every scan's outcome is saved, and `--compare before.json after.json` lists the photos that changed between two runs. `--hard` uses photos in hard gallery conditions instead (reflections, dim light, a moving phone, a steep angle, cut off), recorded apart in `docs/kpi/hard-cases.csv` (with `--kpi`, and without a scan-speed row). Add `--kpi "What changed" --kpi-note "one line"` to record the run in the [KPI report](../docs/kpi/README.md) once it is merged; it also adds a scan-speed row |
| `uv run python -m artlens_ai.speed phone --since "2026-12-07 11:14" --label "What was tested" --ref "#239"` | Records a live phone session's scan times from the API's activity log in [`docs/kpi/speed.csv`](../docs/kpi/speed.csv): recognised and not-recognised p50/p95 and each stage's median. `--until` ends the window; `--dry-run` only prints. Keeps timings and results only, never keys, install ids, IPs or devices |
| `uv run python -m artlens_ai.duplicates` | Groups records that show the same artwork (pHash close, ≥ 40 inliers, ≥ 90% coverage, and the middles of the two pictures correlate at ≥ 0.9, so a shared mount, border or colour strip cannot join different works). Links a record that shows only a part of another work, such as one screen of a pair, to that whole (≥ 50 inliers), but never to its other parts. Pairs to check come from close pHashes, shared visual words, and equal titles within one source (a museum, or all gallery uploads together). Each pair is tried both ways round; the second way needs ≥ 50 inliers. Eight parts these checks miss are listed by hand in `CHECKED_PARTS`, each confirmed by eye. `build_index` also runs it, over the whole catalogue each time |
| `uv run python -m artlens_ai.export_website` | Writes the website's artwork list (`website/data/catalogue.json`) and saved release notes from the database |
| `uv run python -m artlens_ai.website_pictures --out ../artlens-pictures` | Makes the website's small copies of the Art Institute of Chicago's pictures, at most 800 px. Its server refuses other websites, so the copies live in the public [artlens-pictures](https://github.com/Kishor-git22/artlens-pictures) repository, served by GitHub Pages. After adding Chicago artworks, run this, push that repository, then run `export_website`. After withdrawing one, run `export_website`, then delete the copies this command lists as no longer in the catalogue and push |
| `uv run python -m artlens_ai.withdraw_stamped` | Lists stored museum images that carry the caption "Not for publication". With `--apply` it withdraws them: out of the index, image file deleted, the record left without an image. Gallery uploads are never looked at |
| `uv sync --all-packages --extra train` then `uv run python -m artlens_ai.train --out data/models/artlens-1.pt --device mps` | Retrains ArtLens-1 (about 75 min on an Apple M4). `--export WEIGHTS --onnx FILE` writes the ONNX file and prints its SHA-256; a new model needs a new release, a new `MODEL_SHA256` and `build_index --rebuild` |
| `uv run python -m artlens_ai.migrate` | Applies pending database migrations |
| `uv run python -m artlens_ai.setup_api_user` | Creates or refreshes the read-only database role the API uses (migrates first) |

## Recording speed

Record the scan times of **every** test and iteration, so the KPI report and the README chart them:

- an evaluation: add `--kpi "What changed"` to `artlens_ai.eval`;
- a live phone session: run `artlens_ai.speed phone` with the time the session started;
- a before/after comparison: record both runs, with the PR or issue in `--ref`.

### Show a result before it is merged

The three scripts that record results can also send them to the [dashboard](https://artlens.dev/dashboard) at once, marked "Not merged yet" (#434): `eval --kpi`, `speed phone` and `.github/scripts/model_kpi.py --eval`. Runs without `--kpi`, hard photos, dry runs and evaluations in which a photo failed with an error are never sent. The mark goes away when the same result is merged and the KPI job has run.

1. On the server, once: `uv run python -m artlens_ai.setup_api_user` lets the API read the new key table, and `uv run python -m artlens_ai.api_keys results create --label "Test Mac"` makes a key. It is shown once and can only send results.
2. In the terminal that runs the test (bash or zsh), so the key is in no file and not in the history:

   ```bash
   export ARTLENS_RESULTS_URL="https://<the API's address>"
   printf 'Results key: '; read -rs ARTLENS_RESULTS_KEY; export ARTLENS_RESULTS_KEY; echo
   ```

Without both, nothing is sent. Only figures and times are sent, never the run's name or notes. If the dashboard already has newer results, the script says so. If sending fails, the script prints one line and the test run still counts; the key is never printed.

The KPI report's [Scan speed](../docs/kpi/README.md#scan-speed) section lists every row and charts recognised and
not-recognised times. CI tool and test-suite times, failure and flaky rates are collected by the daily KPI job.

## Current numbers

10 088 artworks, 420 synthetic queries: full 99%, angled 96%, cluttered 94%, screen photo 87%, partial 64%, zoomed 23%; overall 77%. **0 wrong answers.** 44 groups of duplicate records (90 artworks). p95 78 ms. Synthetic views flatter the matcher; real photos are the next measurement.

## Modules

| Module | Role |
|---|---|
| `fingerprint.py` | Decode safely, resize, pHash, skeleton, palette, SIFT keypoints |
| `vocabulary.py` | RootSIFT, k-means vocabulary, tf-idf weights; saved with `allow_pickle=False` |
| `embedding.py` | Loads ArtLens-1 (only the pinned SHA-256) and turns an image into its 384-number vector |
| `train.py` | Fine-tunes and exports ArtLens-1 (needs the `train` extra: torch, transformers, onnx) |
| `index.py` | Qdrant collections (`artworks`, `artwork_words`, `artwork_words_lowres`, `artwork_embeddings`), pHash buckets in Valkey, keypoints on disk (uncompressed; `build_index --uncompress-keypoints` converts older files) |
| `verify.py` | SIFT matching, RANSAC homography, inlier count, match region |
| `search.py` | The match / candidates / no_match decision; a candidate must also cover ≥ 2% of the artwork, and its matching details must not all lie on one small mark |
| `duplicates.py` | Finds and groups records of the same artwork, and links parts to their whole |
| `views.py` | Synthetic phone-like views: zoom, tilt, crop, glare, colour cast, screen photo |
| `build_index.py`, `eval.py`, `ingest.py`, `migrate.py`, `setup_api_user.py` | The commands above |
| `loaders/met.py`, `loaders/aic.py` | Read each museum's published data; keep only flat CC0 works with an image |
| `loaders/aic_text.py` | The Art Institute's HTML descriptions as plain text, and an artist's years from its free text |
| `refresh_text.py` | Corrects that text in works already stored |
| `catalog.py` | `Artwork` and `Artist` records, and repeat-safe inserts |
| `images.py` | Downloader: museum hosts only, HTTPS only, size cap, decode check; refuses an image stamped "Not for publication" |
| `stamp.py`, `aic_caption.png` | Spots that caption in the top-left corner of an image |
| `db.py`, `migrations/` | Connection helper and numbered SQL migrations |
| `send_result.py` | Sends a finished test result to the dashboard before it is merged |
| `settings.py` | Settings from the environment |

## Tuned values

| Value | Setting | Why |
|---|---|---|
| `MATCH_INLIERS` | 30 | Was 40. On 576 artworks we do not hold, the highest wrong score was 14 inliers (15 Nov 2026, after the captioned images were withdrawn) |
| `STRONG_CONFIDENCE` / `MATCH_CONFIDENCE` / `CANDIDATE_CONFIDENCE` | 0.99 / 0.95 / 0.90 | The confidence a scan reports is how often answers like it were right (lower end of the two-sided 95% interval, rounded down). Seed 101, 1,300 generated photos: 852 of 852 with the fast path or ≥ 80 inliers (`STRONG_INLIERS`), 87 of 87 with 30–79, and the first "not sure" choice 37 of 37. New photos (seed 202, 1,600): 1,119 of 1,119, 143 of 143 and 47 of 48. Real photos may do worse, and most of the artworks were also in ArtLens-1's training set |
| `VERIFY_TOP` / `RETRY_VERIFY_TOP` | 200 / 50 | Was 50. Missed close-ups often ranked 51–200 yet were provable with today's points: +25 definite matches on 1,976 photos, none lost, 0 wrong on unknown artworks |
| `PREFILTER_STEP` / `PREFILTER_MATCHES` | every 4th point / 5 | Full matching is ~7 ms per candidate; the first pass is ~2 ms and drops ~90% of wrong candidates, so 200 candidates cost no more at p95 than 50 did |
| `LOWRES_SIDE` / `LOWRES_GATE_POINTS` | 384 px / 250 | Poor-camera photos that failed had a median of 28 SIFT points at 1,024 px. At 384 px against a 384 px reference: poor camera 71% → 82%, none lost, 0 wrong on unknown artworks, p95 unchanged |
| `LOWRES_MIN_COVERAGE` | 50% | Wrong small-reference candidates covered 0% of the artwork, right ones 96–100% |
| `MIN_SPREAD` | 1% of the picture's area | The matching details must span this much of the photo or of the artwork: a collector's stamp or a scale bar shared by two artworks is no proof (#564). Of 82 pairs of different catalogue artworks that passed as a match on shared details alone, it stops 44; the other 38 share larger parts, so a photo of one can still name the other. The smallest accepted right match spanned 1.8% |
| `EMBEDDING_TOP` | 10 | With ArtLens-1, words and embedding each shortlist 10. On held-out seed 41: 176 right, 0 wrong (`main`: 176, 1), misses p50 1 071 → 660 ms. 5 lost a match; 20 gained none |
| `CROP_EMBEDDINGS` | on | 14 crops per artwork; up to 10 artworks only a crop found join the whole-image top 10. Seeds 41 / 13 / 29: right first time 93.0 → 95.5%, 92.5 → 93.5%, 95.0 → 95.0%; zoomed 72.4 → 89.7%, 72.4 → 79.3%, 86.2 → 86.2%; partial and old camera unchanged; 0 wrong; p50 518 → 525, 613 → 640, 599 → 623 ms. Pooling crops into one top 10 instead gave a wrong match (a pair of screens, `aic:198899`, as the record of its left screen, `aic:23481`) and lost an old-camera photo. Qdrant 415 → 701 MB; the build takes ~100 min on the Mac |
| `FAST_PATH` | on | ArtLens-1 answers alone (route `artlens_fast`) when its top artwork scores ≥ 0.80 and leads the next different artwork by ≥ 0.15; otherwise the full SIFT check runs. Held out (six fresh seeds): 0 of 601 wrong or unknown views let through. Seeds 13 / 29 are held out, 41 is the tuning seed; seeds 41 / 13 / 29: 0 wrong both ways; right first time 95.5 → 96.0%, 93.5 → 94.0%, 95.0 → 95.5%; 117–127 of 200 scans answered fast; p50 325 → 78, 650 → 303, 416 → 136 ms. Every scan is now embedded first, exact copies included. Logs each check's similarity and margin; `FAST_PATH=false` rolls it back with no rebuild. Whole-image vectors only: crops never answer alone |
| `STEEP_ANGLE` / `STEEP_STRETCH` | on / 2.4 | Generated photos taken 45 to 70 degrees from the side, artwork in the middle: 54.5 → 94.5% matched (109 → 189 of 200, seed 303). Other hard photos unchanged; 0 wrong, also on 200 artworks we do not hold. Real photos may do worse. Runs only when nothing else was a sure match, and adds about 0.2 s to those scans (slowest 5%: 0.26 s) |
| `LIGHT_GATE` | 150 | With ArtLens-1, the even-light retry only for photos whose light spans less; brighter misses get a words-only top-50 pass instead. Every match the light retry rescued on seeds 41 and 13 was below |
| `CANDIDATE_INLIERS` | 12 | Low on purpose: candidates are a question to the user |
| Vocabulary | 32 768 words | 4 096 words gave 82.4% overall and 33% on close-ups; 16 384 gave 85.2% and 43%; 32 768 gave 86.9% and 45% |
| pHash distance | ≤ 6 of 64 bits | Matches a re-saved copy, not an ordinary photo |

**Tried and rejected:** tile vectors (the skeleton of 2x2 to 4x4 tiles). Every layout made partial and angled views worse; details in [docs/MASTER_PLAN.md](../docs/MASTER_PLAN.md).

## Where data lives

All under the git-ignored `data/` folder: `sources/` (museum data files), `images/` (originals, about 230 MB per 1 000 works), `keypoints/`, `keypoints-lowres/` (the 384 px references, about 66 MB per 1 000 works), `vocabulary/`, `models/` (ArtLens-1, 88 MB), `eval/` (results).

## ArtLens-1

DINOv2-small with its last four layers fine-tuned so that a phone-style view of an artwork lands next to its catalogue image. Trained on our catalogue images only, with the seed-41 eval artworks held out; it answers alone when it is very sure (`FAST_PATH`); otherwise it shortlists, and SIFT + RANSAC decide. Memory: about 300 MB per API process. Embedding a photo takes about 43 ms on an Apple M4 CPU.

Licence: ArtLens-1 is a modified version of DINOv2 by Meta Platforms, Inc., licensed under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). The released file keeps that notice.

## Tests

```bash
uv run pytest ai/tests                          # no services needed
ARTLENS_INTEGRATION=1 uv run pytest ai/tests    # also the real services; uses throwaway collections and keys
```
