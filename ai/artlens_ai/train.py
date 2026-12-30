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

Training on a Kaggle GPU (#270): `kaggle_pack` writes the catalogue as a file list (`--manifest`),
`--checkpoint-dir` saves every epoch so a run stopped by Kaggle's 12 h limit carries on with
`--resume`, and `--base`, `--layers`, `--views`, `--hard-negatives`, `--tcm-weight` and `--amp` try
a stronger model. Every default trains exactly as before. See ai/kaggle/README.md.
"""

import argparse
import contextlib
import csv
import json
import logging
import os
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
# Bases to try. DINOv3 is under Meta's DINOv3 License (not Apache-2.0): a model trained from it
# ships with that licence and shows "Built with DINOv3". Its weights are gated on Hugging Face,
# so it has no pinned revision here: pass the one you accepted with --base-revision.
BASES = {"dinov2-small": (BASE, BASE_REVISION), "dinov3-vits16": ("facebook/dinov3-vits16-pretrain-lvd1689m", None)}
DEFAULT_BASE = "dinov2-small"
LAYERS = 4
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
# Threshold-consistent margin, after TCM (https://arxiv.org/abs/2307.04047): with --tcm-weight
# above 0, right pairs below one cosine similarity and wrong pairs above another are penalised, so
# one threshold means the same for every artwork (the fast path relies on that). These are starting
# points: set them from the baseline's measured right and wrong similarities, never from the eval.
TCM_POSITIVE = 0.7
TCM_NEGATIVE = 0.3
CHECKPOINT = "last.pt"
# group: the artwork's duplicate group (other records of the same picture), empty when it has none.
MANIFEST_FIELDS = ["id", "path", "group"]
HOLDOUT_FILE = "holdout.json"


def catalogue(settings: Settings) -> list[tuple[str, Path]]:
    """Every indexed artwork and its image file."""
    indexed = index.indexed_ids(index.qdrant(settings))
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE image_path IS NOT NULL ORDER BY id"
        ).fetchall()
    return [(artwork_id, settings.data_dir / path) for artwork_id, path in rows if artwork_id in indexed]


def read_manifest(path: Path) -> tuple[list[tuple[str, Path]], dict[str, str]]:
    """A kaggle_pack file list: each artwork id and its image (relative to the manifest's folder),
    and the duplicate groups. A path that leaves that folder is refused, so a changed manifest
    can't read other files."""
    data_root, kaggle_root = ALLOWED_ROOTS
    real = os.path.realpath(path)
    if not (real.startswith(data_root + os.sep) or real.startswith(kaggle_root + os.sep)):
        raise ValueError(f"{path} is outside the allowed folders ({data_root}, {kaggle_root})")
    root = Path(real).parent
    items, groups = [], {}
    with open(real, newline="") as handle:  # noqa: PTH123 - opened by the checked string path
        reader = csv.DictReader(handle)
        if reader.fieldnames != MANIFEST_FIELDS:
            raise ValueError(f"{path}: expected the columns {MANIFEST_FIELDS}, got {reader.fieldnames}")
        seen = set()
        for line, row in enumerate(reader, start=2):
            if not row["id"] or not row["path"]:
                raise ValueError(f"{path}, line {line}: an empty id or path")
            if row["id"] in seen:
                raise ValueError(f"{path}, line {line}: {row['id']} is listed twice")
            seen.add(row["id"])
            image = (root / row["path"]).resolve()
            if not image.is_relative_to(root):
                raise ValueError(f"{path}: {row['path']!r} is outside {root}")
            items.append((row["id"], image))
            if row["group"]:
                groups[row["id"]] = row["group"]
    return items, groups


def check_holdout(manifest: Path, items: list[tuple[str, Path]], seed: int | None) -> dict:
    """The pack's hold-out record (holdout.json next to the manifest), checked against the manifest
    it was written with and the seed asked for. Fails closed: a pack that lost its record, was
    changed after packing, or holds out another seed's artworks is refused."""
    record_path = manifest.parent / HOLDOUT_FILE
    if not record_path.exists():
        raise ValueError(f"{record_path} is missing: pack again with kaggle_pack")
    record = json.loads(record_path.read_text())
    missing = {"seed", "held_out", "manifest_sha256"} - set(record)
    if missing:
        raise ValueError(f"{record_path} lacks {sorted(missing)}: pack again with kaggle_pack")
    if record["manifest_sha256"] != embedding.sha256(manifest):
        raise ValueError(f"{manifest} changed after it was packed")
    if seed is not None and seed != record["seed"]:
        raise ValueError(f"the pack holds out seed {record['seed']}'s artworks, not seed {seed}'s")
    leaked = {artwork_id for artwork_id, _ in items} & set(record["held_out"])
    if leaked:
        raise ValueError(f"{len(leaked)} held-out artworks are in the manifest, e.g. {sorted(leaked)[0]}")
    return record


def held_out(expected: list[str], groups: dict[str, str]) -> set[str]:
    """The eval's artworks and every other record of the same picture."""
    kept = set(expected)
    group_ids = {groups[artwork_id] for artwork_id in kept if artwork_id in groups}
    return kept | {artwork_id for artwork_id, group in groups.items() if group in group_ids}


def eval_artworks(settings: Settings, seed: int, count: int) -> list[str]:
    return [expected for expected, _, _ in evaluation.synthetic_queries(settings, count, seed)]


def _read(path: Path, strict: bool = False) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        if strict:
            raise FileNotFoundError(f"could not read {path}")
        logger.warning("could not read %s; training on a blank image in its place", path)
        return np.zeros((embedding.SIDE, embedding.SIDE, 3), np.uint8)
    return image


def pair(path: Path, epoch: int, position: int, strict: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """The catalogue image and one phone-style view of it, both as model input. `strict`: an
    unreadable image stops training instead of training as blank."""
    image = _read(path, strict)
    rng = random.Random(f"{epoch}-{position}")  # noqa: S311  # nosec B311
    view = views.make(image, rng.choice(views.VIEW_TYPES), VIEW_SEED_OFFSET + rng.randrange(10**6))
    return embedding.prepare(image), embedding.prepare(view)


def load_base(base: str = DEFAULT_BASE, revision: str | None = None):
    """The base model at an exact revision. A base without a pinned one needs `revision`."""
    from transformers import AutoModel

    name, pinned = BASES[base]
    revision = revision or pinned
    if revision is None:
        raise ValueError(f"{base} has no pinned revision: pass the commit you accepted with --base-revision")
    return AutoModel.from_pretrained(name, revision=revision)


def _blocks_and_norm(model):
    """The transformer blocks and the final norm, for DINOv2 (encoder.layer, layernorm) and
    DINOv3 (model.layer, norm) alike."""
    if hasattr(model, "encoder"):
        return model.encoder.layer, model.layernorm
    return model.model.layer, model.norm


def freeze_early_layers(model, layers: int = LAYERS) -> int:
    """Train only the last `layers` blocks and the final norm. Returns how many weights train."""
    blocks, norm = _blocks_and_norm(model)
    if not 1 <= layers <= len(blocks):
        raise ValueError(f"layers must be 1 to {len(blocks)}, got {layers}")
    trained = {id(parameter) for block in list(blocks)[-layers:] for parameter in block.parameters()}
    trained |= {id(parameter) for parameter in norm.parameters()}
    count = 0
    for parameter in model.parameters():
        parameter.requires_grad = id(parameter) in trained
        count += parameter.numel() if parameter.requires_grad else 0
    return count


def same_picture(keys):
    """Pairs of different batch members that are records of the same picture (same group key).
    They are not wrong pairs, so the losses leave them out."""
    import torch

    same = keys[:, None] == keys[None, :]
    return same & ~torch.eye(len(keys), dtype=torch.bool, device=keys.device)


def tcm_loss(similarity, same=None, positive: float = TCM_POSITIVE, negative: float = TCM_NEGATIVE):
    """The threshold-consistency term over a batch's cosine similarities (diagonal: right pairs):
    the mean shortfall of right pairs under `positive` plus the mean excess of wrong pairs over
    `negative`, each averaged over all its pairs (a plain-mean variant of TCM's hinge terms).
    `same` marks pairs of records of the same picture, which count as neither."""
    import torch

    right = torch.eye(len(similarity), dtype=torch.bool, device=similarity.device)
    wrong = ~right if same is None else ~right & ~same
    short = torch.relu(positive - similarity[right])
    over = torch.relu(similarity[wrong] - negative)
    return short.mean() + (over.mean() if over.numel() else over.sum())


def hard_batches(vectors: np.ndarray, batch: int, rng: random.Random, keys=None) -> list[list[int]]:
    """Batches of look-alike artworks, so each one must be told apart from its nearest neighbours.

    Walks the artworks in a random order; each one not yet used starts a batch with its nearest
    unused neighbours (by cosine similarity of `vectors`, one row per artwork). `keys` gives each
    artwork's picture (its duplicate group): a batch never holds two records of one picture, which
    would be trained apart as if different. Batches that can't be filled are pooled and refilled
    from each other. Without groups, fewer than `batch` artworks are left out per call; with them,
    a few more can be, when the only ones left are records of the same picture.
    """
    keys = list(range(len(vectors))) if keys is None else list(keys)
    vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)
    order = list(range(len(vectors)))
    rng.shuffle(order)
    used = np.zeros(len(vectors), bool)
    batches, leftovers = [], []
    for start in order:
        if used[start]:
            continue
        members, pictures = [start], {keys[start]}
        for i in np.argsort(-(vectors @ vectors[start]), kind="stable"):
            if len(members) == batch:
                break
            if not used[i] and i != start and keys[i] not in pictures:
                members.append(int(i))
                pictures.add(keys[i])
        used[members] = True
        (batches if len(members) == batch else leftovers).append(members)
    # Fill the rest from the leftovers: each batch takes one artwork from each of the `batch`
    # pictures with the most left, which leaves the fewest out.
    pool: dict = {}
    for i in (i for members in leftovers for i in members):
        pool.setdefault(keys[i], []).append(i)
    while True:
        pictures = sorted((key for key in pool if pool[key]), key=lambda key: -len(pool[key]))
        if len(pictures) < batch:
            return batches
        batches.append([pool[key].pop() for key in pictures[:batch]])


def _pass_seed(epoch: int, views: int, repeat: int) -> int:
    """One seed per pass over the artworks: an epoch's batches and random draws don't depend on
    the epochs before it, so a resumed run trains exactly as one that never stopped."""
    return SEED * 1_000_003 + epoch * views + repeat


def train(
    model,
    items: list[tuple[str, Path]],
    epochs: int = EPOCHS,
    batch: int = BATCH,
    device: str = "cpu",
    *,
    groups: dict[str, str] | None = None,
    layers: int = LAYERS,
    views: int = 1,
    hard_negatives: bool = False,
    tcm_weight: float = 0.0,
    tcm_positive: float = TCM_POSITIVE,
    tcm_negative: float = TCM_NEGATIVE,
    amp: bool = False,
    checkpoint_dir: Path | None = None,
    resume: bool = False,
    config: dict | None = None,
    strict_images: bool = False,
):
    """Fine-tune `model` on `items`. Each epoch shows every artwork `views` times, each time as a
    new phone view. Records of the same picture (`groups`) are never trained apart. With
    `checkpoint_dir`, the weights and optimiser are saved after every epoch; `resume` carries on
    from the last one saved, refusing one saved with different settings (`config`)."""
    import torch
    import torch.nn.functional as F
    from torch.utils.data import DataLoader, Dataset

    if views < 1:
        raise ValueError(f"views must be 1 or more, got {views}")
    if batch < 2:
        raise ValueError(f"batch must be 2 or more (each artwork needs others to be told apart from), got {batch}")
    if tcm_weight < 0:
        raise ValueError(f"tcm_weight must be 0 or more, got {tcm_weight}")
    groups = groups or {}
    picture = {}
    keys = [picture.setdefault(groups.get(artwork_id, artwork_id), len(picture)) for artwork_id, _ in items]
    key_tensor = torch.tensor(keys)

    class Pairs(Dataset):
        def __init__(self, epoch: int):
            self.epoch = epoch

        def __len__(self) -> int:
            return len(items)

        def __getitem__(self, position: int):
            anchor, view = pair(items[position][1], self.epoch, position, strict_images)
            return torch.from_numpy(anchor), torch.from_numpy(view), position

    class Anchors(Dataset):
        def __len__(self) -> int:
            return len(items)

        def __getitem__(self, position: int):
            return torch.from_numpy(embedding.prepare(_read(items[position][1], strict_images)))

    model.to(device)
    logger.info("training %.1f M weights on %d artworks", freeze_early_layers(model, layers) / 1e6, len(items))
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimiser = torch.optim.AdamW(trainable, lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY)
    # Mixed precision only on a CUDA GPU (Kaggle's); elsewhere it trains in full precision.
    use_amp = amp and device.startswith("cuda")
    if amp and not use_amp:
        logger.warning("--amp needs a CUDA device; training in full precision on %s", device)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    def precision():
        return torch.autocast("cuda") if use_amp else contextlib.nullcontext()

    config = dict(config or {})
    first_epoch = 0
    saved = Path(checkpoint_dir) / CHECKPOINT if checkpoint_dir else None
    if resume:
        if saved is None or not saved.exists():
            raise FileNotFoundError(f"nothing to resume: no {CHECKPOINT} in {checkpoint_dir}")
        state = torch.load(saved, map_location=device, weights_only=True)
        if state["config"] != config:
            raise ValueError(f"{saved} was saved with other settings: {state['config']}, now {config}")
        model.load_state_dict(state["model"])
        optimiser.load_state_dict(state["optimiser"])
        scaler.load_state_dict(state["scaler"])
        first_epoch = state["epoch"] + 1
        if state.get("versions") != _versions():
            logger.warning("resuming with other libraries: saved %s, now %s", state.get("versions"), _versions())
        logger.info("resuming after epoch %d of %d", first_epoch, epochs)

    def vectors(pixels):
        return F.normalize(model(pixel_values=pixels.to(device)).last_hidden_state[:, 0], dim=1)

    def catalogue_vectors() -> np.ndarray:
        """The catalogue images' vectors, in full precision so the batches are the same on any GPU."""
        model.eval()
        with torch.no_grad():
            return np.concatenate([vectors(a).float().cpu().numpy() for a in DataLoader(Anchors(), batch_size=batch)])

    for epoch in range(first_epoch, epochs):
        started, contrastive, margin, steps = time.monotonic(), [], [], 0
        look_alikes = catalogue_vectors() if hard_negatives else None
        for repeat in range(views):
            seed = _pass_seed(epoch, views, repeat)
            torch.manual_seed(seed)
            # A single view per artwork keeps the old view seeds.
            dataset = Pairs(epoch if views == 1 else epoch * views + repeat)
            if hard_negatives:
                order = hard_batches(look_alikes, batch, random.Random(seed), keys)  # noqa: S311  # nosec B311
                left_out = len(items) - sum(map(len, order))
                if left_out >= batch:
                    logger.info("look-alike batches left out %d of %d artworks this pass", left_out, len(items))
                loader = DataLoader(dataset, batch_sampler=order)
            else:
                order = torch.Generator().manual_seed(seed)
                loader = DataLoader(dataset, batch_size=batch, shuffle=True, drop_last=True, generator=order)
            model.train()
            for anchors, positives, positions in loader:
                same = same_picture(key_tensor[positions]).to(device)
                with precision():
                    similarity = vectors(positives) @ vectors(anchors).T
                    logits = (similarity / TEMPERATURE).masked_fill(same, float("-inf"))
                    target = torch.arange(len(logits), device=device)
                    info_nce = (F.cross_entropy(logits, target) + F.cross_entropy(logits.T, target)) / 2
                    loss = info_nce
                    if tcm_weight:
                        tcm = tcm_loss(similarity.float(), same, tcm_positive, tcm_negative)
                        loss = loss + tcm_weight * tcm
                        margin.append(tcm.item())
                optimiser.zero_grad()
                scaler.scale(loss).backward()
                scaler.step(optimiser)
                scaler.update()
                contrastive.append(info_nce.item())
                steps += 1
        if not steps:
            raise ValueError(f"epoch {epoch + 1} trained nothing: {len(items)} artworks don't fill a batch of {batch}")
        logger.info(
            "epoch %d: InfoNCE %.3f, TCM %s, %d steps, %.0f s",
            epoch + 1,
            np.mean(contrastive),
            f"{np.mean(margin):.3f}" if margin else "off",
            steps,
            time.monotonic() - started,
        )
        if saved:
            saved.parent.mkdir(parents=True, exist_ok=True)
            partial = saved.with_suffix(".tmp")
            state = {
                "model": model.state_dict(),
                "optimiser": optimiser.state_dict(),
                "scaler": scaler.state_dict(),
                "epoch": epoch,
                "config": config,
                "versions": _versions(),
            }
            torch.save(state, partial)
            partial.replace(saved)  # a run stopped while saving keeps the last whole checkpoint
    return model


def _versions() -> dict[str, str]:
    import torch
    import transformers

    return {"torch": str(torch.__version__), "transformers": transformers.__version__, "cuda": str(torch.version.cuda)}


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


# Fixed in code, not taken from the command line, so no argument can widen them.
ALLOWED_ROOTS = (
    os.path.realpath(Path(__file__).resolve().parents[2] / "data"),
    os.path.realpath("/kaggle"),
)


def confine(path: Path | None) -> Path | None:
    """`path` with links and `..` resolved, if it is inside one of `ALLOWED_ROOTS`; else an error.
    Every file the command reads or writes goes through this, so a mistaken or injected path can't
    reach files elsewhere."""
    if path is None:
        return None
    data_root, kaggle_root = ALLOWED_ROOTS
    real = os.path.realpath(path)
    if os.path.commonpath([data_root, real]) != data_root and os.path.commonpath([kaggle_root, real]) != kaggle_root:
        raise ValueError(f"{path} is outside the allowed folders ({data_root}, {kaggle_root})")
    return Path(real)


def read_confined(path: Path) -> bytes:
    """The content of a file inside one of `ALLOWED_ROOTS`; a ValueError for any other file. The check
    is repeated here, beside the opening, because SonarCloud does not follow it out of `confine`."""
    data_root, kaggle_root = ALLOWED_ROOTS
    real = os.path.realpath(path)
    if not (real.startswith(data_root + os.sep) or real.startswith(kaggle_root + os.sep)):
        raise ValueError(f"{path} is outside the allowed folders ({data_root}, {kaggle_root})")
    with open(real, "rb") as handle:  # noqa: PTH123 - opened by the checked string path
        return handle.read()


def move_confined(source: Path, target: Path) -> None:
    """Rename `source` to `target`, which must be inside one of `ALLOWED_ROOTS`; else a ValueError. The
    check is repeated here for the same reason as in `read_confined`."""
    data_root, kaggle_root = ALLOWED_ROOTS
    real = os.path.realpath(target)
    if not (real.startswith(data_root + os.sep) or real.startswith(kaggle_root + os.sep)):
        raise ValueError(f"{target} is outside the allowed folders ({data_root}, {kaggle_root})")
    os.rename(source, real)  # noqa: PTH104 - renamed to the checked string path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="train, and save the weights here")
    parser.add_argument("--export", type=Path, metavar="WEIGHTS", help="export saved weights to ONNX")
    parser.add_argument("--onnx", type=Path, help="where to write the ONNX file")
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--device", default="cpu", help="cpu, mps or cuda")
    parser.add_argument(
        "--hold-out-seed", type=int, help=f"eval seed whose artworks stay out (default {HOLD_OUT_SEED})"
    )
    parser.add_argument("--base", choices=sorted(BASES), default=DEFAULT_BASE, help="the model to start from")
    parser.add_argument("--base-revision", help="the base's exact Hugging Face commit (needed for dinov3-vits16)")
    parser.add_argument("--layers", type=int, default=LAYERS, help="how many of the last blocks train")
    parser.add_argument("--batch", type=int, default=BATCH)
    parser.add_argument("--views", type=int, default=1, help="phone views of each artwork per epoch")
    parser.add_argument("--hard-negatives", action="store_true", help="batch look-alike artworks together")
    parser.add_argument("--tcm-weight", type=float, default=0.0, help="weight of the TCM margin term; 0: off")
    parser.add_argument("--tcm-positive", type=float, default=TCM_POSITIVE, help="right pairs below this are penalised")
    parser.add_argument("--tcm-negative", type=float, default=TCM_NEGATIVE, help="wrong pairs above this are penalised")
    parser.add_argument("--amp", action="store_true", help="mixed precision (CUDA only)")
    parser.add_argument("--manifest", type=Path, help="train on a kaggle_pack file list, without the databases")
    parser.add_argument("--checkpoint-dir", type=Path, help="save each epoch here, for --resume")
    parser.add_argument("--resume", action="store_true", help="carry on from --checkpoint-dir")
    arguments = parser.parse_args()
    if arguments.resume and not arguments.checkpoint_dir:
        parser.error("--resume needs --checkpoint-dir")
    if arguments.export and not arguments.onnx:
        parser.error("--export needs --onnx")
    for name in ("epochs", "batch", "layers", "views"):
        if getattr(arguments, name) < 1:
            parser.error(f"--{name} must be 1 or more")
    try:
        manifest = confine(arguments.manifest)
        checkpoint_dir = confine(arguments.checkpoint_dir)
        out = confine(arguments.out)
        weights = confine(arguments.export)
        onnx_path = confine(arguments.onnx)
    except ValueError as error:
        parser.error(str(error))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import torch

    if out:
        if manifest:
            items, groups = read_manifest(manifest)
            record = check_holdout(manifest, items, arguments.hold_out_seed)
            seed, manifest_sha = record["seed"], record["manifest_sha256"]
        else:
            settings = Settings()
            seed = HOLD_OUT_SEED if arguments.hold_out_seed is None else arguments.hold_out_seed
            items = catalogue(settings)
            groups = duplicates.load_groups(settings)
            kept_out = held_out(eval_artworks(settings, seed, HOLD_OUT_COUNT), groups)
            items = [(artwork_id, path) for artwork_id, path in items if artwork_id not in kept_out]
            manifest_sha = None
        config = {
            "base": arguments.base,
            "base_revision": arguments.base_revision or BASES[arguments.base][1],
            "layers": arguments.layers,
            "batch": arguments.batch,
            "views": arguments.views,
            "hard_negatives": arguments.hard_negatives,
            "tcm_weight": arguments.tcm_weight,
            "tcm_positive": arguments.tcm_positive,
            "tcm_negative": arguments.tcm_negative,
            "amp": arguments.amp,
            "learning_rate": LEARNING_RATE,
            "hold_out_seed": seed,
            "manifest_sha256": manifest_sha,
            "artworks": len(items),
        }
        model = train(
            load_base(arguments.base, arguments.base_revision),
            items,
            arguments.epochs,
            arguments.batch,
            arguments.device,
            groups=groups,
            layers=arguments.layers,
            views=arguments.views,
            hard_negatives=arguments.hard_negatives,
            tcm_weight=arguments.tcm_weight,
            tcm_positive=arguments.tcm_positive,
            tcm_negative=arguments.tcm_negative,
            amp=arguments.amp,
            checkpoint_dir=checkpoint_dir,
            resume=arguments.resume,
            config=config,
            strict_images=manifest is not None,  # a pack's images were all readable when packed
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        torch.save(model.state_dict(), out)
    if weights:
        model = load_base(arguments.base, arguments.base_revision)
        model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
        logger.info("wrote %s, SHA-256 %s", onnx_path, export(model, onnx_path))


if __name__ == "__main__":
    main()
