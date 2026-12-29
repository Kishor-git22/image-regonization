# /// script
# requires-python = "==3.12.*"
# dependencies = [
#     "artlens-ai",
#     "coremltools==9.0",
#     "torch==2.7.0", # the newest Core ML supports; it has known advisories, so load only our own weights
#     "transformers==5.27.1",
#     "numpy>=2.1,<2.4",
# ]
#
# [tool.uv.sources]
# artlens-ai = { path = ".." }
# ///
"""Make the iPhone version of a trained ArtLens-1 (#271), and prove it gives the same answers.

    uv run --locked --script ai/phone/export_coreml.py --run data/kaggle/runs/dinov3-strong/dinov3-strong \
        --images data/images --out data/models/artlens-phone.mlpackage

`--run` is a finished DINOv3-small training run: `weights.pt` and the `artlens-1.onnx` made from it.
Core ML is the reason this is a script with its own pinned versions, apart from the project's: its
converter does not work with the PyTorch we train with. `--locked` makes it stop when those versions
are out of date; `uv lock --script` renews them.

It needs a Mac, because only a Mac can run the result. Nothing is written to `--out` unless the model
agrees with the ONNX file on this Mac with each kind of chip allowed (Core ML may still give some
steps to the processor). An iPhone's own chips are not checked here.
"""

import argparse
import hashlib
import logging
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

logger = logging.getLogger("export_coreml")

# The vector of the phone model and of the ONNX file, for the same picture, must be this close
# (cosine). At this limit a picture's score against an artwork can still move by up to 0.03, so check
# recognition with the phone's own vectors before the app uses them.
MIN_AGREEMENT = 0.9995
PICTURES = 100
CHIPS = {"Neural Engine": "CPU_AND_NE", "graphics chip": "CPU_AND_GPU", "processor": "CPU_ONLY"}


class FirstAttentionIn32Bit:
    """Tells Core ML which steps may use 16-bit numbers: all of them after the first `gelu`.

    16-bit numbers stop at 65,504. In DINOv3 the first layer's attention reaches 2.6 million, which
    made the vectors wrong on the Neural Engine and empty on the processor; the later layers stay
    under 200. The first `gelu` comes right after that attention. Core ML asks about a step more
    than once, so each answer is kept.
    """

    def __init__(self):
        self.past_first_attention = False
        self.answers: dict[str, bool] = {}

    def __call__(self, step) -> bool:
        if step.op_type == "const":
            return True
        if step.name not in self.answers:
            self.past_first_attention |= step.op_type == "gelu"
            self.answers[step.name] = self.past_first_attention
        return self.answers[step.name]


def agreement(expected: np.ndarray, found: np.ndarray) -> float:
    """How alike two vectors are: 1 is the same direction. An empty or broken one counts as -1."""
    expected, found = expected.ravel().astype(np.float64), found.ravel().astype(np.float64)
    size = np.linalg.norm(expected) * np.linalg.norm(found)
    if expected.shape != found.shape or not np.isfinite(size) or size == 0:
        return -1.0
    return float(expected @ found / size)


def disagreements(worst: dict[str, float], minimum: float = MIN_AGREEMENT) -> list[str]:
    """The chips whose worst picture is not close enough."""
    return [f"{chip}: {value:.4f}" for chip, value in worst.items() if not value >= minimum]


def pictures(folder: Path, count: int = PICTURES) -> list[np.ndarray]:
    """Plain black and white, then `count` catalogue pictures as a phone would see them (all kinds of
    view by turns), ready for the model and the same every time."""
    import cv2
    from artlens_ai import embedding, views

    # Ordered by a hash of the name: a mix of both museums, and the same one every time.
    files = sorted(
        (path for path in folder.rglob("*") if path.suffix.lower() in {".jpg", ".jpeg", ".png"}),
        key=lambda path: hashlib.sha256(path.name.encode()).hexdigest(),
    )
    ready = [embedding.prepare(np.full((300, 300, 3), shade, np.uint8)) for shade in (0, 255)]
    for path in files:
        if len(ready) == count + 2:
            break
        image = cv2.imread(str(path))
        if image is not None:
            number = len(ready)
            kind = views.VIEW_TYPES[number % len(views.VIEW_TYPES)]
            ready.append(embedding.prepare(views.make(image, kind, number)))
    if len(ready) < count + 2:
        raise ValueError(f"only {len(ready) - 2} readable pictures in {folder}, {count} needed")
    return [picture[None].astype(np.float32) for picture in ready]


def load(weights: Path):
    """The trained DINOv3-small, built from its known shape, so nothing is downloaded."""
    import torch
    from transformers import DINOv3ViTConfig, DINOv3ViTModel

    model = DINOv3ViTModel(
        DINOv3ViTConfig(
            hidden_size=384,
            intermediate_size=1536,
            num_hidden_layers=12,
            num_attention_heads=6,
            image_size=224,
            patch_size=16,
            num_register_tokens=4,
            attn_implementation="eager",
        )
    )
    model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    return model.float().eval()


def convert(model, out: Path, made_from: dict[str, str]) -> None:
    """Write the Core ML model, with `made_from` stored inside it."""
    import coremltools as ct
    import torch
    from transformers.models.dinov3_vit import modeling_dinov3_vit

    def attention(module, query, key, value, mask, scaling=None, dropout=0.0, **_):
        # The library's own attention, but scaled before multiplying, so the numbers stay smaller.
        weights = torch.softmax((query * scaling) @ key.transpose(-1, -2), dim=-1)
        return (weights @ value).transpose(1, 2).contiguous(), weights

    class Cls(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = model

        def forward(self, pixel_values):
            return self.model(pixel_values=pixel_values).last_hidden_state[:, 0]

    original = modeling_dinov3_vit.eager_attention_forward
    modeling_dinov3_vit.eager_attention_forward = attention
    try:
        with torch.no_grad():
            traced = torch.jit.trace(Cls().eval(), torch.randn(1, 3, 224, 224), check_trace=False)
    finally:
        modeling_dinov3_vit.eager_attention_forward = original
    may_use_16_bit = FirstAttentionIn32Bit()
    package = ct.convert(
        traced,
        inputs=[ct.TensorType(name="pixel_values", shape=(1, 3, 224, 224))],
        outputs=[ct.TensorType(name="embedding")],
        minimum_deployment_target=ct.target.iOS17,
        compute_precision=ct.transform.FP16ComputePrecision(op_selector=may_use_16_bit),
    )
    if not may_use_16_bit.past_first_attention:
        raise ValueError("no `gelu` step found, so the whole model would stay in 32-bit")
    package.user_defined_metadata.update(made_from)
    package.save(str(out))


def compare(package: Path, onnx: Path, inputs: list[np.ndarray]) -> dict[str, float]:
    """Each chip's worst agreement with the ONNX file. Logs its median time too."""
    import coremltools as ct
    import onnxruntime

    session = onnxruntime.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
    expected = [session.run(None, {"pixel_values": picture})[0] for picture in inputs]
    worst = {}
    for chip, units in CHIPS.items():
        phone = ct.models.MLModel(str(package), compute_units=ct.ComputeUnit[units])
        scores, times = [], []
        for picture, vector in zip(inputs, expected, strict=True):
            start = time.perf_counter()
            found = phone.predict({"pixel_values": picture})["embedding"]
            times.append(time.perf_counter() - start)
            scores.append(agreement(vector, found))
        worst[chip] = min(scores)
        logger.info(
            "%s: worst agreement %.4f, median %.4f, median time %.1f ms on this Mac",
            chip,
            min(scores),
            float(np.median(scores)),
            float(np.median(times[5:])) * 1000,
        )
    return worst


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=Path, required=True, help="folder with weights.pt and artlens-1.onnx")
    parser.add_argument("--images", type=Path, required=True, help="folder of catalogue pictures to compare on")
    parser.add_argument("--out", type=Path, required=True, help="the .mlpackage to write")
    arguments = parser.parse_args()
    if arguments.out.suffix != ".mlpackage":
        parser.error("--out must end in .mlpackage")
    if arguments.out.exists():
        parser.error(f"{arguments.out} exists already; move it away first")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")  # Core ML logs every step
    logger.setLevel(logging.INFO)
    from artlens_ai import embedding

    weights, onnx = arguments.run / "weights.pt", arguments.run / "artlens-1.onnx"
    made_from = {"weights_sha256": embedding.sha256(weights), "onnx_sha256": embedding.sha256(onnx)}
    logger.info("made from %s", made_from)
    inputs = pictures(arguments.images)
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / arguments.out.name
        convert(load(weights), package, made_from)
        wrong = disagreements(compare(package, onnx, inputs))
        if wrong:
            raise SystemExit(f"not written, too far from the ONNX file: {', '.join(wrong)}")
        arguments.out.parent.mkdir(parents=True, exist_ok=True)
        # Copied beside it first, so an interrupted copy never looks like a finished model.
        partial = arguments.out.with_name(arguments.out.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(package, partial)
        partial.rename(arguments.out)
    size = sum(path.stat().st_size for path in arguments.out.rglob("*") if path.is_file())
    logger.info("wrote %s, %.1f MB", arguments.out, size / 1_000_000)


if __name__ == "__main__":
    main()
