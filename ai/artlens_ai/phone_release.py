"""Put the phone's files in one folder, ready to publish, and check that they belong together (#271).

    uv run python -m artlens_ai.phone_release --model data/models/artlens-phone.mlpackage \
        --catalogue data/models/artlens-catalogue.bin --artworks data/models/artlens-artworks.json \
        --out data/models/phone-release

The files come from ai/phone/export_coreml.py, `artlens_ai.phone_catalogue` and
`artlens_api.phone_artworks`. The folder also gets the DINOv3 licence, which must go with the model,
and `files.json`: for each file the phone downloads, its place on the phone, size and SHA-256. The
app's download step, not written yet, is meant to keep its own copy of `files.json` and accept only
these files.

Nothing is written unless the model and the catalogue file are from the same training run and every
artwork has its details. This command publishes nothing.
"""

import argparse
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path

from artlens_ai import embedding, phone_catalogue, train

logger = logging.getLogger(__name__)

FORMAT = 1
LICENCE = Path(__file__).parents[1] / "phone/DINOV3_LICENSE.md"
# The Core ML model file keeps its own notes as name and value, each with its length before it.
MADE_FROM = re.compile(rb"\x0a\x0bonnx_sha256\x12\x40([0-9a-f]{64})")


def model_sha256(model: Path) -> str:
    """The training run's ONNX file the model was made from, as export_coreml.py stored it."""
    specs = list(model.rglob("*.mlmodel"))
    found = set(MADE_FROM.findall(specs[0].read_bytes())) if len(specs) == 1 else set()
    if len(found) != 1:
        raise ValueError(f"{model} is not a model made by ai/phone/export_coreml.py")
    return found.pop().decode()


def _complete(artwork_id: str, entry: object) -> bool:
    """Whether the app can show this entry: the same must-haves as readArtwork in mobile/src/api.ts."""
    artwork = entry.get("artwork") if isinstance(entry, dict) else None
    if not isinstance(artwork, dict):
        return False
    named = all(isinstance(artwork.get(field), str) and artwork[field] for field in ("title", "source"))
    return named and artwork.get("id") == artwork_id and artwork.get("image_url") == f"/v1/artworks/{artwork_id}/image"


def details(data: bytes, ids: list[str]) -> bytes:
    """The details of exactly the artworks the phone can recognise. Raises ValueError when any is missing."""
    try:
        body = json.loads(data)
        artworks = body["artworks"]
        valid = body["format"] == FORMAT and isinstance(artworks, dict)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("the artwork details file is broken") from exc
    if not valid:
        raise ValueError("the artwork details file has another format")
    missing = [artwork_id for artwork_id in ids if not _complete(artwork_id, artworks.get(artwork_id))]
    if missing:
        raise ValueError(f"{len(missing)} artworks have no usable details, such as {', '.join(missing[:5])}")
    kept = {"format": FORMAT, "artworks": {artwork_id: artworks[artwork_id] for artwork_id in ids}}
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":")).encode()


def build(model: Path, catalogue: Path, artworks: Path, out: Path) -> list[dict]:
    """Fill `out`, which must be an empty folder. Returns what `files.json` lists."""
    packed = phone_catalogue.from_bytes(train.read_confined(catalogue))
    if model_sha256(model) != packed.model_sha256:
        raise ValueError("the model and the catalogue file are from different training runs")
    # A link could bring a file from outside the data folder into what gets published.
    if any(path.is_symlink() for path in model.rglob("*")):
        raise ValueError(f"{model} has links in it; the exporter makes none")
    # Where each file goes on the phone (see mobile/src/phoneScan.ts). A release holds no folders, so
    # each file is published under its own name alone.
    # Hidden files, such as Finder's .DS_Store, are not part of the model.
    parts = [path for path in model.rglob("*") if path.is_file() and not path.name.startswith(".")]
    places = {f"model.mlpackage/{path.relative_to(model)}": path for path in parts}
    names = {place: place.rpartition("/")[2] for place in places}
    if len(set(names.values())) != len(names):
        raise ValueError("two files of the model have the same name")
    for place, path in places.items():
        shutil.copyfile(path, out / names[place])
    shutil.copyfile(catalogue, out / "catalogue.bin")
    (out / "artworks.json").write_bytes(details(train.read_confined(artworks), packed.ids))
    names |= {"catalogue.bin": "catalogue.bin", "artworks.json": "artworks.json"}
    files = [
        {
            "name": name,
            "place": place,
            "bytes": (out / name).stat().st_size,
            "sha256": embedding.sha256(out / name),
        }
        for place, name in sorted(names.items())
    ]
    (out / "files.json").write_text(json.dumps(files, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(LICENCE, out / LICENCE.name)
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", type=Path, required=True, help="the .mlpackage of ai/phone/export_coreml.py")
    parser.add_argument("--catalogue", type=Path, required=True, help="the file of artlens_ai.phone_catalogue")
    parser.add_argument("--artworks", type=Path, required=True, help="the file of artlens_api.phone_artworks")
    parser.add_argument("--out", type=Path, required=True, help="the folder to make")
    arguments = parser.parse_args()
    try:
        model = train.confine(arguments.model)
        catalogue = train.confine(arguments.catalogue)
        artworks = train.confine(arguments.artworks)
        out = train.confine(arguments.out)
    except ValueError as exc:
        parser.error(str(exc))
    if out.exists():
        parser.error(f"{out} exists already; move it away first")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    out.parent.mkdir(parents=True, exist_ok=True)
    # In the data folder itself, a fixed place on the same disk, so the finished folder is only renamed.
    with tempfile.TemporaryDirectory(dir=train.ALLOWED_ROOTS[0], prefix=".phone-release-") as work:
        ready = Path(work) / "ready"
        ready.mkdir()
        try:
            files = build(model, catalogue, artworks, ready)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"not written: {exc}") from exc
        train.move_confined(ready, out)
    logger.info("wrote %s: %d files, %.1f MB to download", out, len(files), sum(f["bytes"] for f in files) / 1e6)


if __name__ == "__main__":
    main()
