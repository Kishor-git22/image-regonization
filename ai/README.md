# ArtLens recognition (`artlens_ai`)

Everything that turns a photo into an answer, plus the commands that fill the catalog and the search index. No third-party AI models: every signal is computed by our own code from our own CC0 images.

## How a scan is decided

```
photo ─► fingerprint (resize to 512 px; pHash; SIFT keypoints)
   ├─► pHash lookup in Valkey ── near-identical copy? ──► verify ──► match
   ▼
 SIFT keypoints ─► visual words ─► sparse search in Qdrant ─► top 10
   + centre crops (70%, 50%) of the photo ─► visual words ─► top 10 each
   ▼
 SIFT + RANSAC against that shortlist (up to 30) ─► inlier count + where the photo sits on the original
   ▼
 ≥ 30 inliers ─► match      12–29 ─► candidates      < 12 ─► no_match
```

- **pHash** catches screenshots and re-saved copies in milliseconds.
- **Visual words** build the shortlist. Each SIFT keypoint is mapped to its nearest "word" in a 32 768-word vocabulary learned from our own artworks, and every artwork becomes a sparse tf-idf vector. A zoomed or cropped photo still shares many words with the full work.
- **Centre crops** keep a busy background (a wall, a keyboard, a frame) from drowning the artwork: people aim at what they photograph. On the first real iPhone scan the artwork wasn't in the whole photo's top 50, but ranked 9th in the 50% crop.
- **SIFT + RANSAC** is the proof: a homography with many consistent keypoints only exists between two views of the same flat surface. Vectors shortlist; geometry decides.
- Until a vocabulary has been built, the shortlist falls back to the older skeleton (edge) vector.

## Commands

Run from the repository root, with the data services up (`make up`).

| Command | What it does |
|---|---|
| `uv run python -m artlens_ai.ingest --source met --limit 200` | Adds up to 200 **new** CC0 works and their images. `--source aic` for the Art Institute of Chicago. Safe to stop and re-run |
| `uv run python -m artlens_ai.build_index` | Fingerprints every stored artwork, trains the vocabulary the first time, stores every artwork's words. Resumable. `--rebuild` redoes everything; `--rebuild-vocabulary` retrains the words |
| `uv run python -m artlens_ai.eval --synthetic 1400 --unknown 200` | Measures recall, wrong matches and speed on generated phone-like views: 200 per view type, plus 200 views of artworks we do not hold, where any match is a mistake (fetch those once with `--fetch-unknown 200`). Every scan's outcome is saved, and `--compare before.json after.json` lists the photos that changed between two runs. Add `--kpi "What changed" --kpi-note "one line"` to record the run in the [KPI report](../docs/kpi/README.md) once it is merged |
| `uv run python -m artlens_ai.duplicates` | Groups records that show the same artwork (pHash close, ≥ 40 inliers, ≥ 90% coverage). `build_index` also runs it |
| `uv run python -m artlens_ai.withdraw_stamped` | Lists stored museum images that carry the caption "Not for publication". With `--apply` it withdraws them: out of the index, image file deleted, the record left without an image. Gallery uploads are never looked at |
| `uv run python -m artlens_ai.migrate` | Applies pending database migrations |
| `uv run python -m artlens_ai.setup_api_user` | Creates or refreshes the read-only database role the API uses (migrates first) |

## Current numbers

10 088 artworks, 420 synthetic queries: full 99%, angled 96%, cluttered 94%, screen photo 87%, partial 64%, zoomed 23%; overall 77%. **0 wrong answers.** 44 groups of duplicate records (90 artworks). p95 78 ms. Synthetic views flatter the matcher; real photos are the next measurement.

## Modules

| Module | Role |
|---|---|
| `fingerprint.py` | Decode safely, resize, pHash, skeleton, palette, SIFT keypoints |
| `vocabulary.py` | RootSIFT, k-means vocabulary, tf-idf weights; saved with `allow_pickle=False` |
| `index.py` | Qdrant collections (`artworks`, `artwork_words`), pHash buckets in Valkey, keypoints on disk |
| `verify.py` | SIFT matching, RANSAC homography, inlier count, match region |
| `search.py` | The match / candidates / no_match decision; a candidate must also cover ≥ 2% of the artwork |
| `duplicates.py` | Finds and groups records of the same artwork |
| `views.py` | Synthetic phone-like views: zoom, tilt, crop, glare, colour cast, screen photo |
| `build_index.py`, `eval.py`, `ingest.py`, `migrate.py`, `setup_api_user.py` | The commands above |
| `loaders/met.py`, `loaders/aic.py` | Read each museum's published data; keep only flat CC0 works with an image |
| `catalog.py` | `Artwork` and `Artist` records, and repeat-safe inserts |
| `images.py` | Downloader: museum hosts only, HTTPS only, size cap, decode check; refuses an image stamped "Not for publication" |
| `stamp.py`, `aic_caption.png` | Spots that caption in the top-left corner of an image |
| `db.py`, `migrations/` | Connection helper and numbered SQL migrations |
| `settings.py` | Settings from the environment |

## Tuned values

| Value | Setting | Why |
|---|---|---|
| `MATCH_INLIERS` | 30 | Was 40. On 576 artworks we do not hold, the highest wrong score was 14 inliers (15 Nov 2026, after the captioned images were withdrawn) |
| `FULL_CONFIDENCE_INLIERS` | 80 | A match shows as fully certain from here; fixed, so the shown confidence did not change with the threshold |
| `CANDIDATE_INLIERS` | 12 | Low on purpose: candidates are a question to the user |
| Vocabulary | 32 768 words | 4 096 words gave 82.4% overall and 33% on close-ups; 16 384 gave 85.2% and 43%; 32 768 gave 86.9% and 45% |
| pHash distance | ≤ 6 of 64 bits | Matches a re-saved copy, not an ordinary photo |

**Tried and rejected:** tile vectors (the skeleton of 2x2 to 4x4 tiles). Every layout made partial and angled views worse; details in [docs/MASTER_PLAN.md](../docs/MASTER_PLAN.md).

## Where data lives

All under the git-ignored `data/` folder: `sources/` (museum data files), `images/` (originals, about 230 MB per 1 000 works), `keypoints/`, `vocabulary/`, `eval/` (results).

## Tests

```bash
uv run pytest ai/tests                          # no services needed
ARTLENS_INTEGRATION=1 uv run pytest ai/tests    # also the real services; uses throwaway collections and keys
```
