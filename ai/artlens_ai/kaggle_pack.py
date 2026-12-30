"""Pack the catalogue for training ArtLens-1 on a Kaggle GPU (#270).

    uv run python -m artlens_ai.kaggle_pack --out data/kaggle/artlens-train
    kaggle datasets create -p data/kaggle/artlens-train     # private by default

Writes `manifest.csv` (artwork id, image path, duplicate group) and `images/`, every indexed
artwork except the seed-41 eval's and their duplicate records, as `train.py` leaves out today, and
`holdout.json`: the seed, the held-out ids and the manifest's SHA-256, which training checks. Images are shrunk to
at most `--side` pixels on the long side (never enlarged): 1024 keeps zoomed views as sharp as
search sees them (it works at 768) and cuts the 7.4 GB catalogue to about 1.5 GB. Only our own
CC0 catalogue images are packed; nothing else from the databases leaves the machine.
"""

import argparse
import csv
import json
import logging
import re
import sys
from pathlib import Path

import cv2

from artlens_ai import duplicates, embedding, train
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

SIDE = 1024
QUALITY = 92
# Artwork ids become file names, so only plain ones are packed (met:40424, aic:113615).
SAFE_ID = re.compile(r"[a-z]+:[A-Za-z0-9._-]+")
# A Kaggle dataset id, owner/slug, as `kaggle datasets create` expects it.
KAGGLE_ID = re.compile(r"[A-Za-z0-9-]+/[a-z0-9-]{5,50}")


def file_name(artwork_id: str) -> str:
    if not SAFE_ID.fullmatch(artwork_id) or artwork_id.split(":", 1)[1] in {".", ".."}:
        raise ValueError(f"unexpected artwork id {artwork_id!r}")
    return artwork_id.replace(":", "_") + ".jpg"


def shrink(image, side: int = SIDE):
    height, width = image.shape[:2]
    scale = side / max(height, width)
    if scale >= 1:
        return image
    return cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)


def pack(
    items: list[tuple[str, Path]], out: Path, side: int = SIDE, groups: dict[str, str] | None = None
) -> dict[str, int]:
    """Write the images and manifest for `items`, with each one's duplicate group. Returns what was
    packed and skipped."""
    groups = groups or {}
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    counts = {"packed": 0, "unreadable": 0, "bad_id": 0}
    with (out / "manifest.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(train.MANIFEST_FIELDS)
        for artwork_id, path in items:
            try:
                name = file_name(artwork_id)
            except ValueError:
                logger.warning("skipped %r: not a plain artwork id", artwork_id)
                counts["bad_id"] += 1
                continue
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if image is None:
                logger.warning("skipped %s: could not read %s", artwork_id, path)
                counts["unreadable"] += 1
                continue
            if not cv2.imwrite(str(images / name), shrink(image, side), [cv2.IMWRITE_JPEG_QUALITY, QUALITY]):
                raise OSError(f"could not write {images / name}")
            writer.writerow([artwork_id, f"images/{name}", groups.get(artwork_id, "")])
            counts["packed"] += 1
    return counts


def write_holdout(out: Path, seed: int, kept_out: set[str]) -> None:
    """holdout.json: what this pack leaves out and the manifest it was written with."""
    record = {
        "seed": seed,
        "held_out": sorted(kept_out),
        "manifest_sha256": embedding.sha256(out / "manifest.csv"),
    }
    (out / train.HOLDOUT_FILE).write_text(json.dumps(record, indent=2) + "\n")


def write_metadata(out: Path, kaggle_id: str) -> None:
    """dataset-metadata.json for `kaggle datasets create`."""
    if not KAGGLE_ID.fullmatch(kaggle_id):
        raise ValueError(f"expected a Kaggle dataset id like owner/artlens-train, got {kaggle_id!r}")
    metadata = {"title": "ArtLens training catalogue", "id": kaggle_id, "licenses": [{"name": "CC0-1.0"}]}
    (out / "dataset-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="an empty folder to write the dataset to")
    parser.add_argument("--side", type=int, default=SIDE, help="longest image side, in pixels")
    parser.add_argument("--hold-out-seed", type=int, default=train.HOLD_OUT_SEED)
    parser.add_argument("--kaggle-id", help="owner/slug: also write dataset-metadata.json")
    parser.add_argument("--allow-skips", action="store_true", help="pack even if some images can't be read")
    arguments = parser.parse_args()
    if arguments.out.exists() and any(arguments.out.iterdir()):
        parser.error(f"{arguments.out} is not empty")
    if arguments.side < embedding.SIDE:
        parser.error(f"--side must be at least {embedding.SIDE}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    settings = Settings()
    items = train.catalogue(settings)
    expected = train.eval_artworks(settings, arguments.hold_out_seed, train.HOLD_OUT_COUNT)
    groups = duplicates.families(*duplicates.load_links(settings))
    kept_out = train.held_out(expected, groups)
    items = [(artwork_id, path) for artwork_id, path in items if artwork_id not in kept_out]
    counts = pack(items, arguments.out, arguments.side, groups)
    skipped = counts["unreadable"] + counts["bad_id"]
    if not counts["packed"] or (skipped and not arguments.allow_skips):
        # No holdout.json: training refuses this pack, so a bad one can't be uploaded and used.
        sys.exit(f"kaggle_pack: {counts}; fix the images (or pass --allow-skips) and pack again")
    write_holdout(arguments.out, arguments.hold_out_seed, kept_out)
    if arguments.kaggle_id:
        write_metadata(arguments.out, arguments.kaggle_id)
    logger.info("packed %s into %s (%d held out)", counts, arguments.out, len(kept_out))


if __name__ == "__main__":
    main()
