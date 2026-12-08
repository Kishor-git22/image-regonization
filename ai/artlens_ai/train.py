"""Train ArtLens-1 and export it for search (#238).

    uv sync --all-packages --extra train
    uv run python -m artlens_ai.train --out data/models/artlens-1.pt
    uv run python -m artlens_ai.train --export data/models/artlens-1.pt --onnx data/models/artlens-1.onnx

Starts from DINOv2-small (Apache-2.0, Meta) and fine-tunes its last four layers so that a
phone-style view of an artwork (views.make) lands next to its catalogue image: symmetric InfoNCE
over each batch, temperature 0.05. Only our own catalogue images are used.

The released model holds out the artworks of the seed-41 synthetic eval (and their duplicate
records), so that eval measures artworks it never saw. 8 Dec 2026, 10,046 artworks, 2 epochs on an
Apple M4: the right artwork ranks first for 179 of 200 held-out photos (plain DINOv2: 163), zoomed
close-ups in the top 10 for 22 of 29 (plain: 12-14).
"""

import argparse
import logging
import random
import time
from pathlib import Path

import cv2
import numpy as np

from artlens_ai import duplicates, embedding, index, views
from artlens_ai import eval as evaluation
from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

BASE = "facebook/dinov2-small"
# The exact DINOv2-small weights trained from, so a re-run starts from the same place.
BASE_REVISION = "ed25f3a31f01632728cabb09d1542f84ab7b0056"
TRAINED_LAYERS = range(8, 12)
EPOCHS = 2
BATCH = 64
LEARNING_RATE = 3e-5
WEIGHT_DECAY = 0.05
TEMPERATURE = 0.05
HOLD_OUT_SEED = 41
HOLD_OUT_COUNT = 200
SEED = 1
# Keeps view seeds apart from the eval's own (eval.synthetic_queries uses small seeds).
VIEW_SEED_OFFSET = 10_000_000


def catalogue(settings: Settings) -> list[tuple[str, Path]]:
    """Every indexed artwork and its image file."""
    indexed = index.indexed_ids(index.qdrant(settings))
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    return [(artwork_id, settings.data_dir / path) for artwork_id, path in rows if artwork_id in indexed]


def held_out(expected: list[str], groups: dict[str, str]) -> set[str]:
    """The eval's artworks and every other record of the same picture."""
    kept = set(expected)
    group_ids = {groups[artwork_id] for artwork_id in kept if artwork_id in groups}
    return kept | {artwork_id for artwork_id, group in groups.items() if group in group_ids}


def eval_artworks(settings: Settings, seed: int, count: int) -> list[str]:
    return [expected for expected, _, _ in evaluation.synthetic_queries(settings, count, seed)]


def _read(path: Path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        logger.warning("could not read %s; training on a blank image in its place", path)
        return np.zeros((embedding.SIDE, embedding.SIDE, 3), np.uint8)
    return image


def pair(path: Path, epoch: int, position: int) -> tuple[np.ndarray, np.ndarray]:
    """The catalogue image and one phone-style view of it, both as model input."""
    image = _read(path)
    rng = random.Random(f"{epoch}-{position}")  # noqa: S311  # nosec B311
    view = views.make(image, rng.choice(views.VIEW_TYPES), VIEW_SEED_OFFSET + rng.randrange(10**6))
    return embedding.prepare(image), embedding.prepare(view)


def load_base():
    from transformers import AutoModel

    return AutoModel.from_pretrained(BASE, revision=BASE_REVISION)


def freeze_early_layers(model) -> int:
    """Train only the last layers and the final norm. Returns how many weights train."""
    trained = tuple(f"encoder.layer.{layer}." for layer in TRAINED_LAYERS)
    count = 0
    for name, parameter in model.named_parameters():
        parameter.requires_grad = name.startswith("layernorm") or any(part in name for part in trained)
        count += parameter.numel() if parameter.requires_grad else 0
    return count


def train(model, items: list[tuple[str, Path]], epochs: int = EPOCHS, batch: int = BATCH, device: str = "cpu"):
    import torch
    import torch.nn.functional as F
    from torch.utils.data import DataLoader, Dataset

    class Pairs(Dataset):
        def __init__(self, epoch: int):
            self.epoch = epoch

        def __len__(self) -> int:
            return len(items)

        def __getitem__(self, position: int):
            anchor, view = pair(items[position][1], self.epoch, position)
            return torch.from_numpy(anchor), torch.from_numpy(view)

    torch.manual_seed(SEED)
    model.to(device)
    logger.info("training %.1f M weights on %d artworks", freeze_early_layers(model) / 1e6, len(items))
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimiser = torch.optim.AdamW(trainable, lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY)

    def vectors(pixels):
        return F.normalize(model(pixel_values=pixels.to(device)).last_hidden_state[:, 0], dim=1)

    for epoch in range(epochs):
        model.train()
        started, losses = time.monotonic(), []
        for anchors, positives in DataLoader(Pairs(epoch), batch_size=batch, shuffle=True, drop_last=True):
            logits = vectors(positives) @ vectors(anchors).T / TEMPERATURE
            target = torch.arange(len(logits), device=device)
            loss = (F.cross_entropy(logits, target) + F.cross_entropy(logits.T, target)) / 2
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            losses.append(loss.item())
        logger.info("epoch %d: loss %.3f, %.0f s", epoch + 1, np.mean(losses), time.monotonic() - started)
    return model


def export(model, onnx_path: Path) -> str:
    """Write the model as ONNX (input pixel_values, output the CLS vector). Returns its SHA-256."""
    import torch

    class Cls(torch.nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, pixel_values):
            return self.inner(pixel_values=pixel_values).last_hidden_state[:, 0]

    model.to("cpu").eval()
    onnx_path.parent.mkdir(parents=True, exist_ok=True)
    sample = torch.zeros(1, 3, embedding.SIDE, embedding.SIDE)
    torch.onnx.export(
        Cls(model),
        (sample,),
        str(onnx_path),
        input_names=["pixel_values"],
        output_names=["embedding"],
        dynamic_axes={"pixel_values": {0: "batch"}, "embedding": {0: "batch"}},
        dynamo=False,
    )
    return embedding.sha256(onnx_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="train, and save the weights here")
    parser.add_argument("--export", type=Path, metavar="WEIGHTS", help="export saved weights to ONNX")
    parser.add_argument("--onnx", type=Path, help="where to write the ONNX file")
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--device", default="cpu", help="cpu, mps or cuda")
    parser.add_argument("--hold-out-seed", type=int, default=HOLD_OUT_SEED, help="eval seed whose artworks stay out")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import torch

    settings = Settings()
    if arguments.out:
        items = catalogue(settings)
        expected = eval_artworks(settings, arguments.hold_out_seed, HOLD_OUT_COUNT)
        kept_out = held_out(expected, duplicates.load_groups(settings))
        items = [(artwork_id, path) for artwork_id, path in items if artwork_id not in kept_out]
        model = train(load_base(), items, arguments.epochs, device=arguments.device)
        arguments.out.parent.mkdir(parents=True, exist_ok=True)
        torch.save(model.state_dict(), arguments.out)
    if arguments.export:
        if not arguments.onnx:
            parser.error("--export needs --onnx")
        model = load_base()
        model.load_state_dict(torch.load(arguments.export, map_location="cpu", weights_only=True))
        logger.info("wrote %s, SHA-256 %s", arguments.onnx, export(model, arguments.onnx))


if __name__ == "__main__":
    main()
