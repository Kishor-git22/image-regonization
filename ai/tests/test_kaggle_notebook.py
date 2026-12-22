"""The Kaggle notebook script's settings checks (#270). It runs only on Kaggle; its guards run here."""

import ast
import importlib.util
import re
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "kaggle" / "train.py"


@pytest.fixture(scope="module")
def notebook():
    spec = importlib.util.spec_from_file_location("kaggle_notebook", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GOOD = "0123456789abcdef0123456789abcdef01234567"


def test_good_settings_pass(notebook):
    assert notebook.problems(GOOD, "dinov2-small", "", "dinov2-baseline") == []
    assert notebook.problems(GOOD, "dinov3-vits16", "abc", "dinov3-hard") == []


@pytest.mark.parametrize(
    ("commit", "base", "revision", "run_name", "message"),
    [
        ("", "dinov2-small", "", "x", "COMMIT"),
        ("main", "dinov2-small", "", "x", "COMMIT"),
        (GOOD.upper(), "dinov2-small", "", "x", "COMMIT"),
        (GOOD, "dinov3-vits16", "", "x", "BASE_REVISION"),
        (GOOD, "resnet", "", "x", "BASE"),
        (GOOD, "dinov2-small", "", "../out", "RUN"),
        (GOOD, "dinov2-small", "", "", "RUN"),
    ],
)
def test_bad_settings_are_named(notebook, commit, base, revision, run_name, message):
    assert any(message in problem for problem in notebook.problems(commit, base, revision, run_name))


def test_the_script_stops_before_doing_anything_with_bad_settings(notebook, monkeypatch):
    monkeypatch.setattr(notebook, "run", lambda *a, **k: pytest.fail("nothing may run"))
    with pytest.raises(SystemExit, match="COMMIT"):
        notebook.main()


@pytest.fixture
def kaggle(notebook, monkeypatch, tmp_path):
    """Good settings, with /kaggle inside tmp_path and every command recorded instead of run."""
    commands = []
    monkeypatch.setattr(notebook, "COMMIT", GOOD)
    monkeypatch.setattr(notebook, "DATASET", "/kaggle/input/datasets/me/artlens-train")
    monkeypatch.setattr(notebook, "Path", lambda path: tmp_path / str(path).lstrip("/"))
    monkeypatch.setattr(notebook, "run", lambda *command, env=None: commands.append(" ".join(command)))
    monkeypatch.setattr(notebook.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="torch==1\n"))
    pack = tmp_path / "kaggle/input/datasets/me/artlens-train"
    pack.mkdir(parents=True)
    (tmp_path / "kaggle/working").mkdir()
    (pack / "manifest.csv").write_text("id,path,group\n")
    (pack / "holdout.json").write_text('{"manifest_sha256": "abc", "seed": 41}')
    return SimpleNamespace(commands=commands, pack=pack, working=tmp_path / "kaggle/working")


@pytest.mark.parametrize("name", ["manifest.csv", "holdout.json"])
def test_a_missing_dataset_stops_the_run_before_anything_is_installed(notebook, kaggle, name):
    (kaggle.pack / name).unlink()
    with pytest.raises(SystemExit, match=f"no {name} in /kaggle/input/datasets/me/artlens-train"):
        notebook.main()
    assert kaggle.commands == []


def test_kaggles_torchvision_is_removed_after_the_install_and_before_training(notebook, kaggle):
    notebook.main()

    def step(text):
        return next(i for i, command in enumerate(kaggle.commands) if text in command)

    last_install = max(i for i, command in enumerate(kaggle.commands) if " install " in command)
    removal = step("uninstall --system torchvision torchaudio")
    assert last_install < removal < step(notebook.CHECK_MODEL) < step("artlens_ai.train --manifest")
    assert "pack manifest abc hold-out seed 41" in (kaggle.working / notebook.RUN / "run.txt").read_text()


def test_the_default_dataset_path_is_kaggles_current_layout(notebook):
    assert notebook.DATASET.startswith("/kaggle/input/datasets/")


def test_the_token_reaches_only_the_training_steps(notebook):
    source = SCRIPT.read_text()
    assert "os.environ[" not in source  # never put into the notebook's own environment
    assert source.count("env=token_env") == 2


# Import name -> the distribution that provides it. `pydantic` comes with pydantic-settings, which requires it.
DISTRIBUTIONS = {
    "PIL": "pillow",
    "cv2": "opencv-python-headless",
    "httpx": "httpx",
    "numpy": "numpy",
    "onnx": "onnx",
    "onnxruntime": "onnxruntime",
    "psycopg": "psycopg",
    "pydantic": "pydantic-settings",
    "pydantic_settings": "pydantic-settings",
    "qdrant_client": "qdrant-client",
    "redis": "redis",
    "torch": "torch",
    "transformers": "transformers",
}


def test_every_import_is_a_declared_dependency():
    """Kaggle installs only artlens-ai's own dependencies (not the workspace's), so an undeclared one
    (redis, #270) fails the GPU run at import time. Every third-party import must be declared."""
    root = SCRIPT.parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    specs = project["dependencies"] + [s for extra in project["optional-dependencies"].values() for s in extra]

    def normal(name):  # PEP 503: Pillow, opencv_python_headless and opencv-python-headless are the same
        return re.sub(r"[-_.]+", "-", name).lower()

    declared = {normal(re.split(r"[\[<>=!~; ]", spec, maxsplit=1)[0]) for spec in specs}
    imported = set()
    for path in (root / "artlens_ai").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
    third_party = {name for name in imported if name not in sys.stdlib_module_names and name != "artlens_ai"}
    unknown = sorted(third_party - DISTRIBUTIONS.keys())
    assert not unknown, f"add these imports to DISTRIBUTIONS and ai/pyproject.toml: {unknown}"
    missing = sorted({normal(DISTRIBUTIONS[name]) for name in third_party} - declared)
    assert not missing, f"imported but not declared in ai/pyproject.toml: {missing}"
