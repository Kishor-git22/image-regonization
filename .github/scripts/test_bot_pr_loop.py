"""Bot pull requests never make more bot pull requests (#397).

The KPI workflow must skip pushes from merging a KPI or a release PR, and release-please must skip
pushes from merging a KPI PR; both must still run after a real merge. The skip conditions are read
from the workflows themselves (each `contains`/`startsWith` on the head commit message).
"""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
OWNER = "Kishor-git22"
CLAUSE = re.compile(
    r"(contains|startsWith)\(github\.event\.head_commit\.message, "
    r"(?:'([^']+)'|format\('\{0\}([^']+)', github\.repository_owner\))\)"
)
GUARD = "!(github.event_name == 'push' && ("

REAL_MERGE = "Merge pull request #390 from Kishor-git22/feat/386-api-error-tracking\n\nfeat(api): send errors"
REAL_SQUASH = "feat(api): send unhandled errors to GlitchTip (#390)"
RELEASE_MERGE = (
    "Merge pull request #394 from Kishor-git22/release-please--branches--main--components--artlens"
    "\n\nchore: release 1.53.1"
)
RELEASE_SQUASH = "chore: release 1.53.1 (#394)"
KPI_MERGE = "Merge pull request #393 from Kishor-git22/kpi/update\n\nchore(kpi): update the KPI report"
KPI_SQUASH = "chore(kpi): update the KPI report (#393)"
# A real chore that only mentions a release or the KPI report still counts as real.
REAL_CHORE = "chore: bump the KPI settings for chore(kpi): releases"
REAL_CHORE_RELEASE = "chore: release checklist for the app stores (#400)"
REAL_KPI_BRANCH = "Merge pull request #401 from Kishor-git22/feat/kpi/update-labels\n\nfeat: KPI labels"
REAL_FORK = "Merge pull request #402 from someone/kpi/update\n\nfix: typo"


def skipped(workflow: str, job: str, message: str) -> bool:
    """True if the job's `if` skips a push with this head commit message."""
    text = (WORKFLOWS / workflow).read_text()
    block = text[text.index(f"\n  {job}:") :]
    condition = next(line for line in block.splitlines() if line.strip().startswith("if:"))
    assert GUARD in condition, "the skip must be a negated, push-only group"
    clauses = CLAUSE.findall(condition[condition.index(GUARD) :])
    assert clauses, f"{workflow}:{job} has no skip clauses"
    values = [(kind, literal or OWNER + owned) for kind, literal, owned in clauses]
    return any(message.startswith(value) if kind == "startsWith" else value in message for kind, value in values)


@pytest.mark.parametrize(
    ("message", "skip"),
    [
        (REAL_MERGE, False),
        (REAL_SQUASH, False),
        (REAL_CHORE, False),
        (REAL_CHORE_RELEASE, False),
        (REAL_KPI_BRANCH, False),
        (REAL_FORK, False),
        (KPI_MERGE, True),
        (KPI_SQUASH, True),
        (RELEASE_MERGE, True),
    ],
)
def test_kpi_report_runs_only_after_a_real_merge(message, skip):
    assert skipped("kpi.yml", "report", message) is skip


@pytest.mark.parametrize(
    ("message", "skip"),
    [
        (REAL_MERGE, False),
        (REAL_SQUASH, False),
        (REAL_CHORE, False),
        (REAL_KPI_BRANCH, False),
        (KPI_MERGE, True),
        (KPI_SQUASH, True),
        # Merging the release PR must still run release-please: that is what tags and releases it.
        (RELEASE_MERGE, False),
        (RELEASE_SQUASH, False),
    ],
)
def test_release_please_skips_only_kpi_merges(message, skip):
    assert skipped("release.yml", "release-please", message) is skip


def test_the_kpi_report_has_no_schedule():
    assert "schedule" not in yaml.safe_load((WORKFLOWS / "kpi.yml").read_text())[True]
