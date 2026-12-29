"""Pack every museum artwork's ArtLens-1 vector into one small file for the phone (#271).

    uv run python -m artlens_ai.phone_catalogue --onnx data/kaggle/runs/dinov3-strong/dinov3-strong/artlens-1.onnx \
        --images data/images --out data/models/artlens-catalogue.bin

The phone turns a photo into a vector itself (ai/phone/export_coreml.py) and looks for the closest
artwork in this file. `--onnx` must be the file of the same training run as the phone's model.
Nothing is written unless the packed vectors recognise test photos as well as the full ones.

The file, all numbers little-endian:

    8 bytes      ARTLENS1
    4 bytes      length of the header, unsigned
    header       JSON: format, model_sha256, count, dim and ids; spaces at the end keep the rest aligned
    count x 4    one 32-bit float per artwork, its scale
    count x dim  8-bit signed numbers, in the order of ids

An artwork's score against a photo's unit-length vector is scale x (its numbers . the photo's vector).
"""

import argparse
import json
import logging
import struct
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from artlens_ai import embedding, train, views

logger = logging.getLogger(__name__)

MAGIC = b"ARTLENS1"
FORMAT = 1
# Only the museums' open-access pictures. A gallery's uploads are its own and never go in the file.
MUSEUMS = ("aic", "met")
# How far packing may move a score. On 10,046 artworks and 1,407 photos the most was 0.0025.
MAX_SCORE_CHANGE = 0.01
TEST_ARTWORKS = 100
TEST_SEED = 271_000
WORKERS = 4


@dataclass(frozen=True)
class Catalogue:
    ids: list[str]
    scales: np.ndarray  # count
    numbers: np.ndarray  # count x dim, 8-bit
    model_sha256: str

    def scores(self, vectors: np.ndarray) -> np.ndarray:
        """Each photo vector's score against every artwork, as the phone works it out."""
        return (vectors @ self.numbers.T.astype(np.float32)) * self.scales


def pack(ids: list[str], vectors: np.ndarray, model_sha256: str) -> Catalogue:
    """Unit vectors as 8-bit numbers, each artwork with its own scale."""
    if len(ids) != len(vectors) or not ids:
        raise ValueError(f"{len(ids)} ids for {len(vectors)} vectors")
    if len(set(ids)) != len(ids):
        raise ValueError("an artwork is listed twice")
    largest = np.abs(vectors).max(axis=1)
    if not np.isfinite(vectors).all() or not (largest > 0).all():
        raise ValueError("an artwork has an empty or broken vector")
    scales = (largest / 127).astype("<f4")
    return Catalogue(list(ids), scales, np.round(vectors / scales[:, None]).astype(np.int8), model_sha256)


def to_bytes(catalogue: Catalogue) -> bytes:
    count, dim = catalogue.numbers.shape
    about = {"format": FORMAT, "model_sha256": catalogue.model_sha256, "count": count, "dim": dim}
    header = json.dumps({**about, "ids": catalogue.ids}, separators=(",", ":")).encode()
    header += b" " * (-(len(MAGIC) + 4 + len(header)) % 4)
    scales, numbers = catalogue.scales.astype("<f4").tobytes(), catalogue.numbers.tobytes()
    return MAGIC + struct.pack("<I", len(header)) + header + scales + numbers


def from_bytes(data: bytes) -> Catalogue:
    """The catalogue in a file's bytes. Raises ValueError on anything but a whole, valid file."""
    start = len(MAGIC) + 4
    if len(data) < start or data[: len(MAGIC)] != MAGIC:
        raise ValueError("not an ArtLens catalogue file")
    (length,) = struct.unpack_from("<I", data, len(MAGIC))
    try:
        header = json.loads(data[start : start + length])
        ids, count, dim = header["ids"], header["count"], header["dim"]
        model_sha256 = header["model_sha256"]
        kinds = all(type(number) is int for number in (header["format"], count, dim))
        kinds = kinds and isinstance(ids, list) and isinstance(model_sha256, str)
        valid = kinds and all(isinstance(artwork_id, str) for artwork_id in ids)
        valid = valid and header["format"] == FORMAT and len(set(ids)) == len(ids) == count > 0 and dim > 0
        size = start + length + count * 4 + count * dim
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("the catalogue file's header is broken") from exc
    if not valid or len(data) != size:
        raise ValueError("the catalogue file is incomplete or of another format")
    scales = np.frombuffer(data, "<f4", count, start + length)
    if not np.isfinite(scales).all() or not (scales > 0).all():
        raise ValueError("the catalogue file has a broken scale")
    numbers = np.frombuffer(data, np.int8, count * dim, start + length + count * 4).reshape(count, dim)
    return Catalogue(ids, scales, numbers, model_sha256)


def artworks(images: Path) -> dict[str, Path]:
    """Every museum artwork's id and picture, in id order."""
    found = {f"{museum}:{path.stem}": path for museum in MUSEUMS for path in (images / museum).glob("*.jpg")}
    if not found:
        raise ValueError(f"no artworks in {images}: expected the folders {' and '.join(MUSEUMS)}")
    return dict(sorted(found.items()))


def _read(path: Path) -> np.ndarray:
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f"{path} can't be read as a picture")
    return image


def _in_order[Item, Done](work: Callable[[Item], Done], items: Iterable[Item]) -> Iterator[Done]:
    """`work` on several items at once, answers in order, with only a few pictures in memory."""
    with ThreadPoolExecutor(WORKERS) as pool:
        waiting: deque = deque()
        for item in items:
            waiting.append(pool.submit(work, item))
            if len(waiting) >= WORKERS * 4:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()


def load(onnx: Path) -> Callable[[np.ndarray], np.ndarray]:
    """The model as a function from a prepared picture to its unit-length vector."""
    import onnxruntime

    session = onnxruntime.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])

    def embed(ready: np.ndarray) -> np.ndarray:
        output = session.run(None, {"pixel_values": ready[None].astype(np.float32)})[0][0]
        norm = np.linalg.norm(output)
        if not np.isfinite(norm) or norm == 0:
            raise ValueError("the model gave an empty vector")
        return (output / norm).astype(np.float32)

    return embed


def catalogue_vectors(embed: Callable[[np.ndarray], np.ndarray], pictures: dict[str, Path]) -> np.ndarray:
    vectors = []
    for ready in _in_order(lambda path: embedding.prepare(_read(path)), pictures.values()):
        vectors.append(embed(ready))
        if len(vectors) % 1000 == 0:
            logger.info("%d of %d artworks", len(vectors), len(pictures))
    return np.array(vectors)


def photo_vectors(
    embed: Callable[[np.ndarray], np.ndarray], pictures: dict[str, Path], count: int = TEST_ARTWORKS
) -> tuple[list[int], np.ndarray]:
    """Every kind of view of `count` artworks spread over the catalogue: which artwork, and its vector."""
    paths = list(pictures.values())
    chosen = sorted({round(place) for place in np.linspace(0, len(paths) - 1, min(count, len(paths)))})

    def photos(place: int) -> list[np.ndarray]:
        image = _read(paths[place])
        first = TEST_SEED + place * len(views.VIEW_TYPES)
        return [embedding.prepare(views.make(image, kind, first + n)) for n, kind in enumerate(views.VIEW_TYPES)]

    expected, vectors = [], []
    for place, group in zip(chosen, _in_order(photos, chosen), strict=True):
        expected += [place] * len(group)
        vectors += [embed(ready) for ready in group]
    return expected, np.array(vectors)


def problems(catalogue: Catalogue, vectors: np.ndarray, expected: list[int], photos: np.ndarray) -> list[str]:
    """What the packed catalogue does worse than the full vectors, on test photos."""
    full, packed = photos @ vectors.T, catalogue.scores(photos)
    before, after = (int((scores.argmax(axis=1) == expected).sum()) for scores in (full, packed))
    change = float(np.abs(full - packed).max())
    logger.info("right artwork first: %d of %d photos, %d before packing", after, len(expected), before)
    logger.info("largest score change: %.4f", change)
    found = []
    if after < before:
        found.append(f"recognises {after} test photos, {before} before packing")
    if not change <= MAX_SCORE_CHANGE:
        found.append(f"a score moved by {change:.4f}, more than {MAX_SCORE_CHANGE}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--onnx", type=Path, required=True, help="the training run's ONNX file")
    parser.add_argument("--images", type=Path, required=True, help="the folder with the museums' pictures")
    parser.add_argument("--out", type=Path, required=True, help="the file to write")
    arguments = parser.parse_args()
    try:
        onnx, images, out = (train.confine(path) for path in (arguments.onnx, arguments.images, arguments.out))
    except ValueError as exc:
        parser.error(str(exc))
    if out.exists():
        parser.error(f"{out} exists already; move it away first")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    pictures, embed = artworks(images), load(onnx)
    vectors = catalogue_vectors(embed, pictures)
    data = to_bytes(pack(list(pictures), vectors, embedding.sha256(onnx)))
    # Checked on the bytes as the phone will read them, not on what we meant to write.
    wrong = problems(from_bytes(data), vectors, *photo_vectors(embed, pictures))
    if wrong:
        raise SystemExit(f"not written: {'; '.join(wrong)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    partial.write_bytes(data)
    partial.rename(out)
    logger.info(
        "wrote %s: %d artworks, %.1f MB, SHA-256 %s", out, len(pictures), len(data) / 1e6, embedding.sha256(out)
    )


if __name__ == "__main__":
    main()
