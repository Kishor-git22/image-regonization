"""The iPhone export script's own rules (#271). Core ML runs only on a Mac, so the converter is faked."""

import contextlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "phone" / "export_coreml.py"


@pytest.fixture
def export():
    spec = importlib.util.spec_from_file_location("export_coreml", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def step(name, op_type):
    return SimpleNamespace(name=name, op_type=op_type)


def test_only_the_steps_before_the_first_gelu_stay_in_32_bit(export):
    may_use_16_bit = export.FirstAttentionIn32Bit()
    steps = [("a", "matmul"), ("b", "softmax"), ("c", "gelu"), ("d", "matmul"), ("e", "gelu"), ("f", "layer_norm")]
    assert [may_use_16_bit(step(*each)) for each in steps] == [False, False, True, True, True, True]


def test_a_step_asked_about_again_later_keeps_its_answer(export):
    may_use_16_bit = export.FirstAttentionIn32Bit()
    first = step("a", "matmul")
    assert may_use_16_bit(first) is False
    may_use_16_bit(step("b", "gelu"))
    assert may_use_16_bit(first) is False


def test_stored_numbers_do_not_need_32_bit(export):
    assert export.FirstAttentionIn32Bit()(step("weight", "const")) is True


def test_agreement_is_1_for_the_same_direction_whatever_the_length_or_shape(export):
    vector = np.array([[1.0, 2.0, 3.0]], np.float32)
    assert export.agreement(vector, vector[0] * 5) == pytest.approx(1)
    assert export.agreement(vector, -vector) == pytest.approx(-1)


@pytest.mark.parametrize("broken", [[np.nan, 1, 1], [np.inf, 1, 1], [0, 0, 0], [1, 1]])
def test_a_broken_vector_never_agrees(export, broken):
    assert export.agreement(np.ones(3), np.array(broken, np.float32)) == -1


def test_every_chip_must_be_close_enough(export):
    good = export.MIN_AGREEMENT
    assert export.disagreements({"a": good, "b": 1.0}) == []
    assert export.disagreements({"a": 0.43, "b": 1.0, "c": float("nan")}) == ["a: 0.4300", "c: nan"]


def _pictures(folder: Path, count: int) -> None:
    folder.mkdir()
    for number in range(count):
        cv2.imwrite(str(folder / f"{number}.jpg"), np.full((240, 260, 3), 20 * number + 10, np.uint8))


def test_the_same_pictures_are_used_every_time_with_black_and_white(export, tmp_path):
    _pictures(tmp_path / "images", 6)
    (tmp_path / "images" / "broken.jpg").write_bytes(b"not a picture")
    first, second = (export.pictures(tmp_path / "images", 4) for _ in range(2))
    assert len(first) == 6
    assert {picture.shape for picture in first} == {(1, 3, 224, 224)}
    assert all(np.array_equal(a, b) for a, b in zip(first, second, strict=True))
    assert first[0].max() < 0 < first[1].min()  # black, then white


def test_too_few_pictures_is_an_error(export, tmp_path):
    _pictures(tmp_path / "images", 2)
    with pytest.raises(ValueError, match="only 2 readable pictures"):
        export.pictures(tmp_path / "images", 3)


def test_one_wrong_picture_on_one_chip_is_that_chips_result(export, monkeypatch):
    pictures = [np.full((1, 3, 2, 2), number, np.float32) for number in range(1, 21)]
    right = np.array([[1.0, 2.0]], np.float32)

    class Phone:
        def __init__(self, package, compute_units):
            self.units = compute_units

        def predict(self, given):
            wrong = self.units == "CPU_AND_NE" and given["pixel_values"][0, 0, 0, 0] == 7
            return {"embedding": np.array([[2.0, -1.0]], np.float32) if wrong else right}

    core_ml = SimpleNamespace(
        models=SimpleNamespace(MLModel=Phone),
        ComputeUnit={units: units for units in ("CPU_AND_NE", "CPU_AND_GPU", "CPU_ONLY")},
    )
    session = SimpleNamespace(run=lambda outputs, given: [right])
    monkeypatch.setitem(sys.modules, "coremltools", core_ml)
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(InferenceSession=lambda path, providers: session))
    worst = export.compare(Path("p"), Path("o"), pictures)
    assert worst == pytest.approx({"Neural Engine": 0, "graphics chip": 1, "processor": 1})
    assert export.disagreements(worst) == ["Neural Engine: 0.0000"]


@pytest.mark.parametrize("kinds, works", [(["matmul", "gelu"], True), (["matmul", "relu"], False)])
def test_a_model_without_the_expected_step_is_refused(export, monkeypatch, tmp_path, kinds, works):
    saved = {}

    class Package:
        user_defined_metadata = saved

        def save(self, path):
            saved["path"] = path

    def convert(traced, compute_precision, **_):
        for number, kind in enumerate(kinds):
            compute_precision(step(str(number), kind))
        return Package()

    core_ml = SimpleNamespace(
        convert=convert,
        TensorType=lambda **_: None,
        target=SimpleNamespace(iOS17=17),
        transform=SimpleNamespace(FP16ComputePrecision=lambda op_selector: op_selector),
    )
    torch = SimpleNamespace(
        nn=SimpleNamespace(Module=type("Module", (), {"eval": lambda self: self})),
        no_grad=contextlib.nullcontext,
        jit=SimpleNamespace(trace=lambda *_, **__: None),
        randn=lambda *_: None,
    )
    dinov3 = SimpleNamespace(eager_attention_forward="the library's own")
    monkeypatch.setitem(sys.modules, "coremltools", core_ml)
    monkeypatch.setitem(sys.modules, "torch", torch)
    for name in ("transformers", "transformers.models"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    monkeypatch.setitem(sys.modules, "transformers.models.dinov3_vit", SimpleNamespace(modeling_dinov3_vit=dinov3))
    if works:
        export.convert(None, tmp_path / "m.mlpackage", {"weights_sha256": "abc"})
        assert saved == {"weights_sha256": "abc", "path": str(tmp_path / "m.mlpackage")}
    else:
        with pytest.raises(ValueError, match="no `gelu` step"):
            export.convert(None, tmp_path / "m.mlpackage", {})
        assert saved == {}
    assert dinov3.eager_attention_forward == "the library's own"


@pytest.fixture
def run(export, monkeypatch, tmp_path):
    """Runs the command with a stand-in converter, whose chips agree as much as the test says."""
    out = tmp_path / "models" / "phone.mlpackage"

    def convert(model, package, made_from):
        assert set(made_from) == {"weights_sha256", "onnx_sha256"}
        package.mkdir()
        (package / "model.bin").write_bytes(b"model")

    run_folder = tmp_path / "run"
    run_folder.mkdir()
    for name in ("weights.pt", "artlens-1.onnx"):
        (run_folder / name).write_bytes(name.encode())

    def start(worst, target=out):
        monkeypatch.setattr(export, "pictures", lambda folder: [])
        monkeypatch.setattr(export, "load", lambda weights: None)
        monkeypatch.setattr(export, "convert", convert)
        monkeypatch.setattr(export, "compare", lambda package, onnx, inputs: worst)
        monkeypatch.setattr(sys, "argv", ["export", "--run", str(run_folder), "--images", "i", "--out", str(target)])
        export.main()

    return start, out


def test_the_model_is_written_when_every_chip_agrees(run):
    start, out = run
    start({"Neural Engine": 0.9999, "processor": 0.9998})
    assert (out / "model.bin").read_bytes() == b"model"
    assert [path.name for path in out.parent.iterdir()] == [out.name]  # no half copy left behind


def test_leftovers_of_an_interrupted_copy_never_reach_the_model(run):
    start, out = run
    partial = out.with_name(out.name + ".partial")
    partial.mkdir(parents=True)
    (partial / "old.bin").write_bytes(b"old")
    start({"processor": 1.0})
    assert [path.name for path in out.iterdir()] == ["model.bin"]


def test_nothing_is_written_when_one_chip_is_wrong(run):
    start, out = run
    with pytest.raises(SystemExit, match=r"not written.*Neural Engine: 0\.4300"):
        start({"Neural Engine": 0.43, "processor": 0.9998})
    assert not out.exists()


def test_an_existing_model_is_never_replaced(run):
    start, out = run
    out.mkdir(parents=True)
    with pytest.raises(SystemExit):
        start({"processor": 1.0})
    assert list(out.iterdir()) == []


def test_the_output_must_be_a_core_ml_package(run, tmp_path):
    start, _ = run
    with pytest.raises(SystemExit):
        start({"processor": 1.0}, tmp_path / "phone.onnx")
    assert not (tmp_path / "phone.onnx").exists()
