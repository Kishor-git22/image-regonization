"""ArtLens-1: one 384-number vector per image, close together for the same artwork (#238).

ArtLens-1 is DINOv2-small (Apache-2.0, Meta) with its last four layers fine-tuned on our catalogue,
so a phone photo lands next to the catalogue image it shows (see train.py). It shortlists artworks
for the geometry check alongside the visual words; it never decides a match on its own.

`make model` downloads the file from the repository's `artlens-1` release (with your GitHub login,
as the repository is private) into the data folder and checks it against MODEL_SHA256. Without it,
search shortlists by visual words alone, as before.

    uv run python -m artlens_ai.embedding --check
"""

import argparse
import hashlib
import logging
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

DIM = 384
SIDE = 224
# Downscale big images first, exactly as in training: INTER_AREA from 768 then to 224 differs a
# little from going straight to 224, and the model learned the former.
WORKING_SIDE = 768
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
MODEL_NAME = "artlens-1.onnx"
MODEL_SHA256 = "0155c624dec853728fda841d73a6ff32b7c158e2dc873398ef19155c8f8ef737"


def model_path(settings: Settings) -> Path:
    return settings.data_dir / "models" / MODEL_NAME


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check(settings: Settings, expected: str = MODEL_SHA256) -> Path:
    """The model file, if it is the one we pinned. Raises otherwise."""
    path = model_path(settings)
    if not path.exists():
        raise FileNotFoundError(f"no model at {path}; run `make model`")
    found = sha256(path)
    if found != expected:
        raise ValueError(f"model at {path} has SHA-256 {found}, expected {expected}")
    return path


def _session(path: Path, expected: str):
    """The loaded model, or None when it is missing or not the file we pinned.

    Loaded once per file version: a model added or replaced later (`make model`) is picked up
    without a restart, and a missing or wrong file is not re-hashed on every scan.
    """
    try:
        version = path.stat().st_mtime_ns
    except FileNotFoundError:
        version = None
    return _load(path, expected, version)


@lru_cache(maxsize=1)
def _load(path: Path, expected: str, version: int | None):
    """One file version at a time, so a replaced model's session is released."""
    if version is None:
        logger.warning("no ArtLens-1 model at %s, so the shortlist uses visual words alone; run `make model`", path)
        return None
    # Hash and load the same bytes, so the file cannot be swapped between the check and the load.
    model = path.read_bytes()
    if hashlib.sha256(model).hexdigest() != expected:
        logger.error("ArtLens-1 model at %s does not match its pinned SHA-256; not using it", path)
        return None
    import onnxruntime

    try:
        return onnxruntime.InferenceSession(model, providers=["CPUExecutionProvider"])
    except Exception as exc:  # noqa: BLE001 - a model that will not load must not fail scans; cached per file version
        logger.error("ArtLens-1 model at %s failed to load (%s); not using it", path, type(exc).__name__)
        return None


def available(settings: Settings) -> bool:
    return _session(model_path(settings), MODEL_SHA256) is not None


def prepare(image: np.ndarray) -> np.ndarray:
    """A BGR image as the model's input: short side 224, centre square, ImageNet normalisation."""
    height, width = image.shape[:2]
    scale = WORKING_SIDE / max(height, width)
    if scale < 1:
        image = cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    height, width = rgb.shape[:2]
    scale = SIDE / min(height, width)
    rgb = cv2.resize(
        rgb, (max(SIDE, round(width * scale)), max(SIDE, round(height * scale))), interpolation=cv2.INTER_AREA
    )
    height, width = rgb.shape[:2]
    top, left = (height - SIDE) // 2, (width - SIDE) // 2
    square = rgb[top : top + SIDE, left : left + SIDE].astype(np.float32) / 255
    return ((square - MEAN) / STD).transpose(2, 0, 1)


def embed(settings: Settings, image: np.ndarray) -> np.ndarray:
    """The image's unit-length vector. Raises without the model; check `available` first."""
    session = _session(model_path(settings), MODEL_SHA256)
    if session is None:
        raise FileNotFoundError("ArtLens-1 is not loaded")
    output = session.run(None, {"pixel_values": prepare(image)[None]})[0][0]
    norm = np.linalg.norm(output)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("ArtLens-1 gave an empty vector")
    return (output / norm).astype(np.float32)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="check the model file against its pinned SHA-256")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if arguments.check:
        logger.info("ArtLens-1 ready at %s", check(Settings()))


if __name__ == "__main__":
    main()
