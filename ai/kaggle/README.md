# Training ArtLens-1 on Kaggle (#270)

A free Kaggle GPU (about 30 hours a week, up to 12 hours a session) trains candidate models. The
code comes from this public repo at an exact commit; the images come from a **private** Kaggle
dataset of our own CC0 catalogue. Nothing else leaves the Mac.

## 1. Pack the catalogue (on the Mac, once)

```bash
uv run python -m artlens_ai.kaggle_pack --out data/kaggle/artlens-train --kaggle-id <your-kaggle-user>/artlens-train
```

It writes `manifest.csv`, `images/` (about 1.5 GB) and `holdout.json`. The seed-41 eval's artworks
and their duplicate records are left out, so that eval keeps measuring artworks the model never
saw. Training refuses the pack if `holdout.json` is missing, the manifest changed after packing, or
a held-out artwork is in it. Each artwork's duplicate group is in the manifest, so records of the
same picture are never trained apart. If any image can't be read, it stops without writing
`holdout.json` (`--allow-skips` packs the rest anyway).

These checks catch mistakes, not a hostile dataset: anyone who can rewrite the private dataset can
rewrite `holdout.json` with it. Keep the dataset private and yours.

## 2. Upload it (private)

Install the Kaggle CLI (`uv tool install kaggle`). Then, on kaggle.com, open **Settings → API →
Create New Token** and move the downloaded file to `~/.kaggle/kaggle.json` with
`chmod 600 ~/.kaggle/kaggle.json`. Never paste it anywhere or commit it.

```bash
kaggle datasets create -p data/kaggle/artlens-train      # private unless you add --public
```

## 3. DINOv3 only: accept its licence

DINOv3 is under Meta's **DINOv3 License**, not Apache-2.0. A model trained from it must ship with a
copy of that licence and show "Built with DINOv3" somewhere visible (the release PR does both).
Accept the terms on <https://huggingface.co/facebook/dinov3-vits16-pretrain-lvd1689m>, note the
model's commit on its *Files and versions* tab (`BASE_REVISION`), and create a **read** token at
<https://huggingface.co/settings/tokens>. In the Kaggle notebook, add it under **Add-ons →
Secrets** as `HF_TOKEN`. It is only read from there; don't put it in the notebook.

## 4. Run

New notebook → **Accelerator: GPU**, **Internet: on** → **Add input**: your `artlens-train`
dataset → paste `train.py` from this folder → fill in SETTINGS (`COMMIT`: the main commit to train
with; `DATASET`: the dataset's path, copied from the **Input** panel) → **Save Version → Save & Run
All**. Kaggle mounts a dataset at `/kaggle/input/datasets/<your Kaggle name>/artlens-train`. The run
stops at once, before installing anything, if the pack isn't there.

The notebook installs the repo's locked library versions (uv itself is hash-pinned too) and then
checks that the locked PyTorch can use the GPU Kaggle gave you; it stops there if not (an older P100
may lack support in a new PyTorch: choose the **T4** accelerator then). It also removes Kaggle's own
`torchvision` and `torchaudio`, which are built for Kaggle's PyTorch and break the locked one. Mixed
precision (`--amp`) runs only on that GPU; the Mac's tests cover its full-precision fallback, not the
GPU path.

Training only reads and writes files inside two fixed folders, the repo's `data/` and `/kaggle`, and
refuses any path outside them. The folders are set in code, so no command-line option can widen them.

Outputs, in `/kaggle/working/<RUN>/`: `artlens-1.onnx`, `weights.pt`, `checkpoints/last.pt` and
`run.txt`. The log's last line gives the ONNX file's SHA-256.

**Stopped by the 12 h limit:** add the stopped run's output as an input, set `RESUME_FROM` to its
`<RUN>` folder (copy the path from the **Input** panel), keep every other setting the same, and run
again. Training refuses a checkpoint saved with other settings.

## 5. Compare and release

Rules for a fair comparison:
- **Baseline:** the default recipe (`RUN = "dinov2-baseline"`, `OPTIONS` with only `--epochs 2`)
  trained on Kaggle from the **same pack**, not the released model: the pack's images are shrunk and
  re-encoded, so only a run on the same pack isolates the recipe.
- **Same number of steps:** `--views 2` doubles the steps per epoch. Compare runs at equal total
  steps (the log prints steps per epoch), or report the steps beside every result.
- **Same pack and code:** `run.txt` records the commit, the pack's manifest SHA-256, the hold-out
  seed and every library version.
- **TCM margins:** set `--tcm-positive` / `--tcm-negative` from the baseline's measured right and
  wrong similarities on the training artworks, never from the eval.

Download each candidate's `artlens-1.onnx` and evaluate it on the Mac (held-out top-1/top-10, the
full synthetic eval, CPU time per scan). Before release, check on a few real catalogue images that
ONNX Runtime and PyTorch give the same vectors (cosine above 0.9999), above all for DINOv3, whose
rotary position embeddings go through the export. The winner is released in a separate PR (#270).
