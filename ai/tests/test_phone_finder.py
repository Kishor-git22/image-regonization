"""The iPhone's own recognition (#271) against the Python it must agree with.

Compiles the app's Swift files and compares their answers with `embedding.prepare` and
`phone_catalogue`. Needs a Mac with Xcode's tools, so CI on Linux skips it: run it on a Mac
after changing either side.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from artlens_ai import embedding, phone_catalogue
from helpers_ai import artwork

MODULE = Path(__file__).parents[2] / "mobile/modules/artwork-finder"
PARTS = ("FinderError", "PhotoInput", "Catalogue", "Recogniser")
SWIFTC = shutil.which("swiftc")

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or SWIFTC is None, reason="needs a Mac with Swift")


@pytest.fixture(scope="module")
def check(tmp_path_factory):
    program = tmp_path_factory.mktemp("swift") / "check"
    files = [MODULE / f"ios/{part}.swift" for part in PARTS] + [MODULE / "check/main.swift"]
    built = subprocess.run([SWIFTC, "-O", "-o", program, *files], capture_output=True, text=True, timeout=300)  # noqa: S603 - our own files
    assert built.returncode == 0, built.stderr

    def run(*arguments, fails=False):
        done = subprocess.run([program, *arguments], capture_output=True, timeout=60)  # noqa: S603 - our own program
        assert (done.returncode != 0) is fails, done.stderr
        return done.stderr.decode() if fails else done.stdout

    return run


def picture(width, height):
    return cv2.resize(artwork(3), (width, height), interpolation=cv2.INTER_CUBIC)


# Upload sizes, both ways round; one under 768; exact halves; sizes that only just shrink; the smallest allowed.
SIZES = [
    (1024, 768),
    (683, 1024),
    (1024, 1024),
    (1024, 401),
    (700, 500),
    (448, 448),
    (767, 225),
    (224, 224),
    (224, 300),
]


@pytest.mark.parametrize("size", SIZES)
def test_a_photo_is_prepared_exactly_as_the_model_learned_it(check, tmp_path, size):
    photo = tmp_path / "photo.png"  # PNG, so both sides start from the same pixels
    cv2.imwrite(str(photo), picture(*size))
    found = np.frombuffer(check("prepare", photo), "<f4").reshape(3, embedding.SIDE, embedding.SIDE)
    # One step of 255 is about 0.017 here. A few pixels may round the other way, never more. (Shrinking
    # by exactly half leaves many averages ending in .5, which OpenCV rounds up for that size alone.)
    difference = np.abs(found - embedding.prepare(cv2.imread(str(photo))))
    assert difference.max() < 0.018
    assert (difference > 0.001).mean() < (0.2 if size == (448, 448) else 0.01)


def test_a_jpeg_is_prepared_almost_the_same(check, tmp_path):
    """Apple's and OpenCV's JPEG readers differ by a step or two of 255."""
    photo = tmp_path / "photo.jpg"
    cv2.imwrite(str(photo), picture(1024, 768), [cv2.IMWRITE_JPEG_QUALITY, 60])
    found = np.frombuffer(check("prepare", photo), "<f4").reshape(3, embedding.SIDE, embedding.SIDE)
    assert np.abs(found - embedding.prepare(cv2.imread(str(photo)))).mean() < 0.005


@pytest.mark.parametrize("size", [(200, 900), (100, 100), (1024, 200)])
def test_a_photo_that_would_need_enlarging_is_left_to_the_server(check, tmp_path, size):
    photo = tmp_path / "photo.png"
    cv2.imwrite(str(photo), picture(*size))
    assert "smaller than 224" in check("prepare", photo, fails=True)


def test_a_photo_stored_turned_is_left_to_the_server(check, tmp_path):
    """OpenCV turns it upright, the phone would not. The app's own photos are always upright."""
    photo = tmp_path / "photo.jpg"
    data = cv2.imencode(".jpg", picture(700, 500))[1].tobytes()
    # The smallest EXIF block: one entry, orientation (0x0112) = 6.
    tiff = b"MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
    exif = b"Exif\0\0" + tiff
    photo.write_bytes(data[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + data[2:])
    assert cv2.imread(str(photo)).shape[:2] == (700, 500)
    assert "not upright" in check("prepare", photo, fails=True)


def test_a_file_that_is_no_picture_is_refused(check, tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"not a picture")
    assert "not a readable picture" in check("prepare", tmp_path / "photo.jpg", fails=True)


def packed(count=50):
    vectors = np.random.default_rng(1).normal(size=(count, embedding.DIM)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return phone_catalogue.pack([f"met:{number}" for number in range(count)], vectors, "a" * 64), vectors


def test_the_closest_artwork_is_the_one_python_finds(check, tmp_path):
    catalogue, vectors = packed()
    photos = vectors[::5] + np.random.default_rng(2).normal(scale=0.03, size=(10, embedding.DIM)).astype(np.float32)
    (tmp_path / "catalogue.bin").write_bytes(phone_catalogue.to_bytes(catalogue))
    (tmp_path / "photos").write_bytes((photos * 7).astype("<f4").tobytes())  # any length: it is made 1 first
    lines = check("search", tmp_path / "catalogue.bin", tmp_path / "photos").decode().split("\n")[:-1]
    scores = catalogue.scores(photos / np.linalg.norm(photos, axis=1, keepdims=True))
    assert len(lines) == 10
    for line, row in zip(lines, scores, strict=True):
        artwork_id, similarity, lead = line.split()
        second, best = np.sort(row)[-2:]
        assert artwork_id == catalogue.ids[int(row.argmax())]
        assert float(similarity) == pytest.approx(best, abs=1e-5)
        assert float(lead) == pytest.approx(best - second, abs=1e-5)


DAMAGE = {
    "empty": lambda data: b"",
    "another file": lambda data: b"NOTLENS1" + data[8:],
    "cut short": lambda data: data[:-1],
    "too long": lambda data: data + b"\0",
    "header longer than the file": lambda data: data[:8] + b"\xff\xff\xff\xff" + data[12:],
    "another format": lambda data: data.replace(b'"format":1', b'"format":2'),
    "an artwork twice": lambda data: data.replace(b'"met:10"', b'"met:11"'),
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_a_damaged_artwork_file_is_refused(check, tmp_path, damage):
    data = phone_catalogue.to_bytes(packed()[0])
    (tmp_path / "catalogue.bin").write_bytes(damage(data))
    (tmp_path / "photos").write_bytes(b"")
    assert "artwork file can't be used" in check("search", tmp_path / "catalogue.bin", tmp_path / "photos", fails=True)


def test_missing_files_are_named(check, tmp_path):
    assert "artwork file can't be used: missing" in check("find", tmp_path, "photo.jpg", fails=True)
    (tmp_path / "catalogue.bin").write_bytes(phone_catalogue.to_bytes(packed()[0]))
    assert "model can't be used: missing" in check("find", tmp_path, "photo.jpg", fails=True)


# A stand-in for the real model, small enough for git: same input and output names and sizes, but its
# 384 numbers are just the average of each 28 x 14 patch. Made with coremltools 9.0:
#   x = mb.avg_pool(x=pixel_values, kernel_sizes=[28, 14], strides=[28, 14], pad_type="valid")
#   mb.reshape(x=x, shape=[1, 384], name="embedding")
# and user_defined_metadata["onnx_sha256"] = "a" * 64. Zipped, because the package holds an empty folder
# and one named Data, and git keeps neither here.
TINY = Path(__file__).parent / "fixtures/tiny-phone.mlpackage.zip"


def patches(photo):
    ready = embedding.prepare(cv2.imread(str(photo)))
    vector = ready.reshape(3, 8, 28, 16, 14).mean(axis=(2, 4)).ravel()
    return vector / np.linalg.norm(vector)


def put(folder, photos, sha):
    """The phone's folder with a model and an artwork file, both made with `sha`."""
    shutil.rmtree(folder / "model.mlpackage", ignore_errors=True)
    shutil.unpack_archive(TINY, folder / "model.mlpackage")
    (spec,) = (folder / "model.mlpackage").rglob("*.mlmodel")
    spec.write_bytes(spec.read_bytes().replace(b"a" * 64, sha.encode()))
    vectors = np.array([patches(photo) for photo in photos], np.float32)
    catalogue = phone_catalogue.pack([f"met:{number}" for number in range(len(photos))], vectors, sha)
    (folder / "catalogue.bin").write_bytes(phone_catalogue.to_bytes(catalogue))
    return catalogue


@pytest.fixture
def photos(tmp_path):
    paths = [tmp_path / f"{number}.png" for number in range(4)]
    for number, path in enumerate(paths):
        cv2.imwrite(str(path), artwork(number, (500, 700)))
    return paths


def test_photos_are_recognised_with_a_model(check, tmp_path, photos):
    catalogue = put(tmp_path, photos, "a" * 64)
    lines = check("find", tmp_path, *photos, "missing.jpg").decode().splitlines()
    for number, photo in enumerate(photos):
        artwork_id, similarity, lead = lines[number].split()
        second, best = np.sort(catalogue.scores(patches(photo)[None])[0])[-2:]
        assert artwork_id == f"met:{number}"
        assert float(similarity) == pytest.approx(best, abs=0.001)
        assert float(lead) == pytest.approx(best - second, abs=0.002)
    assert "not a readable picture" in lines[4]  # one bad photo does not stop the next scan


def test_the_compiled_model_is_kept_and_reused(check, tmp_path, photos):
    put(tmp_path, photos, "a" * 64)
    check("find", tmp_path, photos[0])
    before = (tmp_path / "model.mlmodelc").stat().st_ino
    shutil.rmtree(tmp_path / "model.mlpackage")  # not needed any more
    assert check("find", tmp_path, photos[0]).startswith(b"met:0 ")
    assert (tmp_path / "model.mlmodelc").stat().st_ino == before


def test_a_new_model_and_artwork_file_replace_the_old(check, tmp_path, photos):
    put(tmp_path, photos, "a" * 64)
    check("find", tmp_path, photos[0])
    put(tmp_path, photos, "b" * 64)
    assert check("find", tmp_path, photos[1]).startswith(b"met:1 ")


def test_a_broken_compiled_copy_is_made_again(check, tmp_path, photos):
    put(tmp_path, photos, "a" * 64)
    (tmp_path / "model.mlmodelc").mkdir()
    assert check("find", tmp_path, photos[2]).startswith(b"met:2 ")


def test_a_model_and_artwork_file_that_do_not_belong_together_are_refused(check, tmp_path, photos):
    put(tmp_path, photos, "a" * 64)
    path = tmp_path / "catalogue.bin"
    path.write_bytes(path.read_bytes().replace(b"a" * 64, b"b" * 64))
    assert "not the one the artwork file was made with" in check("find", tmp_path, photos[0], fails=True)
