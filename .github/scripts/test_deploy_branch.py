"""The CI step that moves deploy/test (#535), run with the real git against a repository on disk."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CI = yaml.safe_load((Path(__file__).parents[1] / "workflows" / "ci.yml").read_text())
JOB = CI["jobs"]["deploy-test"]
SCRIPT = JOB["steps"][-1]["run"]
GIT, BASH = shutil.which("git"), shutil.which("bash")


def git(folder: Path, *args: str) -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        [GIT, *settings, *args], cwd=folder, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A server with main at three commits, and a clone of it: (clone, commits)."""
    clone = tmp_path / "clone"
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", "server")
    git(tmp_path, "init", "--quiet", "-b", "main", "clone")
    git(clone, "remote", "add", "origin", str(tmp_path / "server"))
    commits = []
    for number in range(3):
        git(clone, "commit", "--quiet", "--allow-empty", "-m", str(number))
        commits.append(git(clone, "rev-parse", "HEAD"))
    git(clone, "push", "--quiet", "origin", "main")
    return clone, commits


def move(clone: Path, commit: str) -> int:
    env = {**os.environ, "GITHUB_SHA": commit, "GH_TOKEN": "not-a-token"}
    # The same shell as GitHub's runners use for a step.
    return subprocess.run([BASH, "-e", "-c", SCRIPT], cwd=clone, env=env, capture_output=True).returncode


def deployed(clone: Path) -> str:
    return git(clone, "ls-remote", "origin", "refs/heads/deploy/test").split("\t")[0]


def test_the_first_run_makes_the_branch_and_the_next_moves_it(repo):
    clone, commits = repo
    for commit in (commits[0], commits[2]):
        assert move(clone, commit) == 0
        assert deployed(clone) == commit


def test_an_older_run_that_finishes_last_changes_nothing(repo):
    clone, commits = repo
    assert move(clone, commits[2]) == 0
    assert move(clone, commits[1]) == 0
    assert deployed(clone) == commits[2]


def test_a_branch_that_left_main_is_an_error_and_is_not_overwritten(repo):
    clone, commits = repo
    git(clone, "checkout", "--quiet", "-b", "other", commits[0])
    git(clone, "commit", "--quiet", "--allow-empty", "-m", "not on main")
    other = git(clone, "rev-parse", "HEAD")
    git(clone, "push", "--quiet", "origin", "other:refs/heads/deploy/test")
    assert move(clone, commits[2]) != 0
    assert deployed(clone) == other


def test_only_a_published_image_moves_the_branch():
    """The image is published only on main, after CI status passed."""
    assert JOB["needs"] == "publish-image"
    assert "needs.publish-image.result == 'success'" in JOB["if"]
    publish = CI["jobs"]["publish-image"]
    assert "ci-status" in publish["needs"]
    for part in (
        "needs.ci-status.result == 'success'",
        "github.ref == 'refs/heads/main'",
        "github.event_name == 'push'",
    ):
        assert part in publish["if"]


def test_no_other_ci_job_may_write_to_the_repository():
    writers = [name for name, job in CI["jobs"].items() if (job.get("permissions") or {}).get("contents") == "write"]
    assert writers == ["deploy-test"]
    assert CI["permissions"] == {"contents": "read"}
