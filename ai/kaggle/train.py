"""ArtLens-1 training run on a Kaggle GPU notebook (#270). See README.md next to this file.

Paste this into a Kaggle notebook (GPU on, Internet on), set the values under SETTINGS, attach
your private `artlens-train` dataset, and run it. It installs ArtLens's training code from the
public repo at an exact commit, with the repo's locked and hash-checked library versions, trains
with a checkpoint after every epoch (after Kaggle's 12 h limit, run it again with RESUME_FROM set
to carry on), and writes the ONNX model and its SHA-256 to /kaggle/working.

The Hugging Face token (needed for DINOv3's gated weights) is read from Kaggle's secrets as
HF_TOKEN and handed only to the training and export steps, never to the installs; it is never
printed or written to the output.
"""

import json
import os
import shutil
import subprocess  # nosec B404 - runs fixed commands, no shell
import sys
from pathlib import Path

# SETTINGS -------------------------------------------------------------------------------------
COMMIT = ""  # the repo commit to train with: a full 40-character SHA from main
DATASET = "/kaggle/input/datasets/<your Kaggle name>/artlens-train"  # copy its path from the Input panel
RUN = "dinov2-baseline"  # a name for this run; its outputs go in /kaggle/working/<RUN>
BASE = "dinov2-small"  # or "dinov3-vits16" (gated: accept Meta's licence on Hugging Face first)
BASE_REVISION = ""  # for dinov3-vits16: the exact model commit you accepted
OPTIONS = ["--epochs", "6", "--layers", "4", "--views", "2", "--batch", "64"]
# For a stronger try, add for example: "--hard-negatives", "--tcm-weight", "0.1"
RESUME_FROM = ""  # after the 12 h limit: the earlier run's saved output, its path in the Input panel + /<RUN>
# ----------------------------------------------------------------------------------------------

REPO = "https://github.com/Kishor-git22/image-regonization.git"
# uv itself, pinned by hash (Kaggle's x86-64 Linux wheel), so every install step is checked.
UV = "uv==0.13.7 --hash=sha256:2c9bdc4a872b60a93c5f26c0791089ea11585a4f9d3b3c017d78eb8487505e25"
# Loads both bases' model code, which imports torchvision if it is there.
CHECK_MODEL = "from transformers import Dinov2Model, DINOv3ViTModel"
CHECK_GPU = "import torch; assert torch.cuda.is_available(), 'no CUDA GPU'; print(torch.cuda.get_device_name(0), (torch.ones(2, device='cuda') * 2).sum().item())"  # noqa: E501


def problems(commit: str, base: str, base_revision: str, run_name: str) -> list[str]:
    """What is wrong with the SETTINGS, if anything."""
    found = []
    if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
        found.append("set COMMIT to a full 40-character commit SHA")
    if base not in {"dinov2-small", "dinov3-vits16"}:
        found.append("BASE must be dinov2-small or dinov3-vits16")
    if base == "dinov3-vits16" and not base_revision:
        found.append("set BASE_REVISION for dinov3-vits16")
    if not run_name or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for c in run_name):
        found.append("RUN may use only lowercase letters, digits, - and _")
    return found


def run(*command: str, env: dict | None = None) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True, env=env)  # noqa: S603  # nosec B603 - fixed argument list, no shell


def main() -> None:
    found = problems(COMMIT, BASE, BASE_REVISION, RUN)
    if found:
        sys.exit("; ".join(found))
    missing = [name for name in ("manifest.csv", "holdout.json") if not (Path(DATASET) / name).is_file()]
    if missing:
        sys.exit(f"no {' or '.join(missing)} in {DATASET}: attach the dataset and set DATASET to its path")
    token_env = None
    if BASE == "dinov3-vits16":
        from kaggle_secrets import UserSecretsClient

        token_env = {**os.environ, "HF_TOKEN": UserSecretsClient().get_secret("HF_TOKEN")}

    code = Path("/kaggle/working/image-regonization")
    if not code.exists():
        run("git", "clone", "--quiet", REPO, str(code))
    run("git", "-C", str(code), "fetch", "--quiet", "origin", COMMIT)
    run("git", "-C", str(code), "checkout", "--quiet", "--detach", COMMIT)
    # The repo's locked versions (hash-checked), not Kaggle's preinstalled torch and transformers,
    # so every run and the Mac use the same libraries.
    bootstrap = Path("/kaggle/working/uv-requirements.txt")
    bootstrap.write_text(UV + "\n")
    run(sys.executable, "-m", "pip", "install", "--quiet", "--require-hashes", "-r", str(bootstrap))
    requirements = Path("/kaggle/working/requirements.txt")
    run(
        sys.executable, "-m", "uv", "export", "--frozen", "--project", str(code), "--package", "artlens-ai",
        "--extra", "train", "--no-dev", "--no-emit-workspace", "-o", str(requirements),
    )  # fmt: skip
    run(sys.executable, "-m", "uv", "pip", "install", "--system", "--quiet", "-r", str(requirements))
    run(sys.executable, "-m", "uv", "pip", "install", "--system", "--quiet", "--no-deps", str(code / "ai"))
    # Kaggle's own torchvision and torchaudio are built for the torch we just replaced; transformers
    # imports them when present and then fails (#427). ArtLens uses neither.
    run(sys.executable, "-m", "uv", "pip", "uninstall", "--system", "torchvision", "torchaudio")
    run(sys.executable, "-c", CHECK_MODEL)
    run(sys.executable, "-c", CHECK_GPU)  # stops here if the locked torch can't use this GPU

    out = Path("/kaggle/working") / RUN
    out.mkdir(parents=True, exist_ok=True)
    common = ["--base", BASE] + (["--base-revision", BASE_REVISION] if BASE_REVISION else [])
    checkpoint = out / "checkpoints"
    if RESUME_FROM and not (checkpoint / "last.pt").exists():
        shutil.copytree(Path(RESUME_FROM) / "checkpoints", checkpoint, dirs_exist_ok=True)
    resume = ["--resume"] if (checkpoint / "last.pt").exists() else []
    run(
        sys.executable, "-m", "artlens_ai.train",
        "--manifest", f"{DATASET}/manifest.csv",
        "--out", str(out / "weights.pt"),
        "--device", "cuda", "--amp",
        "--checkpoint-dir", str(checkpoint),
        *common, *OPTIONS, *resume,
        env=token_env,
    )  # fmt: skip
    run(
        sys.executable, "-m", "artlens_ai.train",
        "--export", str(out / "weights.pt"), "--onnx", str(out / "artlens-1.onnx"), *common,
        env=token_env,
    )  # fmt: skip
    pack = json.loads((Path(DATASET) / "holdout.json").read_text())
    freeze = [sys.executable, "-m", "pip", "freeze"]
    frozen = subprocess.run(freeze, check=True, capture_output=True, text=True).stdout  # noqa: S603  # nosec B603
    (out / "run.txt").write_text(
        f"commit {COMMIT}\nbase {BASE} {BASE_REVISION}\noptions {' '.join(OPTIONS)}\n"
        f"pack manifest {pack['manifest_sha256']} hold-out seed {pack['seed']}\n\n{frozen}"
    )


if __name__ == "__main__":
    main()
