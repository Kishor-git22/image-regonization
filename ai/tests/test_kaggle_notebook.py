"""The Kaggle notebook script's settings checks (#270). It runs only on Kaggle; its guards run here."""

import importlib.util
from pathlib import Path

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


def test_the_token_reaches_only_the_training_steps(notebook):
    source = SCRIPT.read_text()
    assert "os.environ[" not in source  # never put into the notebook's own environment
    assert source.count("env=token_env") == 2
