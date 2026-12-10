# ArtLens-1: how sure are its right and wrong first picks? (#267)

Measured 9 Dec 2026 on the Mac's catalogue (10,045 artworks) with
`uv run python -m artlens_ai.margins --seeds 41 13 29 --validate 53 --synthetic 200 --unknown 150`.
Read-only: no matcher change. Full results: `data/eval/20261209-115741-margins.json`.

Each view went through ArtLens-1 exactly as a scan does. For each view we recorded:
- **top-1 similarity:** the cosine similarity of ArtLens-1's first pick;
- **margin:** top-1 minus the best *different* artwork (another record of the same artwork is not a rival; a pick with no rival never clears);
- **outcome:** whether that first pick is right, wrong, or the painting is not in the catalogue (unknown).

Every seed draws its own unknown paintings; no unknown painting is used twice. The pool ran out on seed 53, so it has 126 unknown paintings, not 150. Known artworks are drawn independently per seed, so a few may repeat across seeds; only the unknown and wrong cases are fully unseen.

## Right picks look surer than wrong ones (seeds 41, 13, 29)

| Outcome | Views | Similarity min / median / max | Margin min / median / max |
|---|---|---|---|
| Right | 557 | 0.463 / 0.863 / 0.999 | 0.001 / 0.258 / 0.538 |
| Wrong | 43 | 0.469 / 0.596 / 0.832 | 0.000 / 0.016 / 0.119 |
| Unknown painting | 450 | 0.399 / 0.565 / 0.772 | 0.000 / 0.019 / 0.213 |

## Tuning (seeds 41, 13, 29): the fitted pair is only a candidate

- **Fitted on all three seeds:** the loosest pair with 0 wrong and 0 unknown is **similarity ≥ 0.74, margin ≥ 0.115** (clears about 70–75% of known views per seed).
- **Leave one seed out:** chosen on two seeds and tested on the third, it let **one unknown painting through on seed 41**. Tuning on these seeds alone is not enough.

| Seed left out | Pair chosen on the other two | Wrong or unknown let through | Known views cleared |
|---|---|---|---|
| 13 | 0.74 / 0.12 | 0 | 144 / 200 |
| 29 | 0.74 / 0.115 | 0 | 139 / 200 |
| 41 | 0.63 / 0.135 | **1** | 155 / 200 |

## Fresh check (seed 53): pairs fixed before its views were seen

| Pair (similarity / margin) | Wrong or unknown let through | Known views cleared | 95% upper bound on leaks |
|---|---|---|---|
| 0.74 / 0.115 | 0 of 144 | 142 / 200 (71%) | < 2.1% |
| 0.80 / 0.15 | 0 of 144 | 116 / 200 (58%) | < 2.1% |

The bound (rule of three, 3 / 144) uses seed 53 only, since only those views were unseen when the pairs were chosen. It is the share of wrong or unknown scans the pair could let through, not the share of cleared answers that are wrong.

| View (seed 53) | 0.74 / 0.115 | 0.80 / 0.15 |
|---|---|---|
| Angled | 27 / 29 | 27 / 29 |
| Full | 28 / 29 | 27 / 29 |
| Screen | 24 / 28 | 20 / 28 |
| Cluttered | 24 / 28 | 13 / 28 |
| Partial | 22 / 29 | 19 / 29 |
| Old camera | 15 / 28 | 10 / 28 |
| Zoomed | 2 / 29 | 0 / 29 |

## Decision for #269 (fast path): not yet; conditional go

- **What the evidence supports:** on unseen views, 0.74 / 0.115 let nothing wrong through and cleared 71% of known synthetic views. 0.80 / 0.15 is safer only by design, not by measurement, and clears less.
- **Why not go yet:**
  1. **Hold-out not confirmed.** The catalogue has 10,045 artworks now and had 10,046 at training, so we cannot yet show seed 53's paintings were outside ArtLens-1's training. Until that is checked, the fresh-check result may flatter the model.
  2. **The bound is loose.** 0 of 144 still allows up to about 2% of wrong or unknown scans to get through; a fast path should be held to a much lower rate.
  3. **Synthetic views only.** The 71% assumes this mix of view types. Real scans have a different mix (and zoomed photos almost never clear).
- **Conditions for go:**
  1. Confirm the evaluation paintings were not in training (or re-run on a confirmed held-out set).
  2. Re-run the fresh check with enough unknown views to bring the bound under 0.5% (about 600+ unseen wrong or unknown views, 0 let through).
  3. Keep the pHash exact match and the SIFT fallback for everything that doesn't clear the pair. Start #269 with 0.80 / 0.15 and loosen to 0.74 / 0.115 only once 1 and 2 hold.
