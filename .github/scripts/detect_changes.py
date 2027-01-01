"""Decide which test targets a CI run needs, from the files it changed.

    git diff --name-only BASE...HEAD | python .github/scripts/detect_changes.py
    python .github/scripts/detect_changes.py --full

Prints `run_full=`, `targets=` (a JSON list) and `has_tests=` (any Python target) lines for $GITHUB_OUTPUT.

Rules, in order, for each changed file:
  - the model comparison's data runs the script tests, which load it
  - other docs and tooling that no test covers are ignored
  - a security-sensitive file forces a full run
  - a shared file (dependencies, services, CI itself) forces a full run
  - the part of ai/ that the KPI script imports also runs the script tests: it must need no installed packages
  - backend/ tests the api; ai/ tests ai and the api, because the API imports the AI package
  - mobile/ tests the phone app; website/ tests the website (#273)
  - the app files that the website's tests read also test the website
  - the published Android app also runs the script tests, which check its size and libraries (#490)
  - anything else forces a full run: an unknown path is never silently left untested
"""

import json
import re
import sys

# The model comparison's data (#429): the script tests load it, so a bad file never reaches main.
MODEL_DATA = "docs/kpi/models/"
# The script tests check that a filled-in template passes the "Who can see it" and "Flow diagrams" checks.
PR_TEMPLATE = ".github/pull_request_template.md"
# kpi_report.py imports these with the runner's own Python (#448).
KPI_IMPORTS = {"ai/artlens_ai/__init__.py", "ai/artlens_ai/release_notes.py"}
# The website's tests read these: the API's former addresses (#531) and the map of India.
WEBSITE_READS = {"mobile/src/settings.ts", "mobile/src/indiaMap.ts"}
# infra/tests/test_android_apk.sh checks this file (#490).
PUBLISHED_APK = "website/downloads/ArtLens.apk"
ALL_TARGETS = ("ai", "api", "ci", "mobile", "website")
# Targets the Python test job runs; the phone app and the website have their own jobs.
PYTHON_TARGETS = frozenset({"ai", "api", "ci"})

IGNORED = re.compile(
    r"(\.md$|^docs/|^LICENSE$"
    r"|^\.gitignore$|^\.pre-commit-config\.yaml$|^\.github/dependabot\.yml$|^\.github/workflows/deploy\.yml$"
    # Release bookkeeping: what the release pull request changes, and the release workflow.
    r"|^version\.txt$|^\.release-please-manifest\.json$|^release-please-config\.json$|^\.github/workflows/release\.yml$)"
)
# Authentication, upload validation, the database role, migrations, and outbound downloads.
SENSITIVE = re.compile(
    r"^(backend/artlens_api/(main|config|ratelimit|catalog)\.py$"
    r"|ai/artlens_ai/(setup_api_user|images|db|settings)\.py$"
    r"|ai/artlens_ai/migrations/)"
)
SHARED = re.compile(
    r"^(pyproject\.toml$|uv\.lock$|\.python-version$|\.env\.example$|Makefile$|\.audit-allowlist\.json$"
    r"|infra/|scripts/|\.github/workflows/ci\.yml$|\.github/scripts/)"
)
MODULES = {"backend/": "api", "ai/": "ai", "mobile/": "mobile", "website/": "website"}
# Changing a module also tests the modules that depend on it.
DEPENDENTS = {"ai": {"api"}}


def decide(files: list[str], full: bool = False) -> tuple[bool, list[str]]:
    """Return (run_full, targets) for a list of changed paths."""
    if full:
        return True, list(ALL_TARGETS)
    targets: set[str] = set()
    for path in (line.strip() for line in files):
        if path.startswith(MODEL_DATA) or path == PR_TEMPLATE:
            targets.add("ci")
            continue
        if not path or IGNORED.search(path):
            continue
        if SENSITIVE.search(path) or SHARED.search(path):
            return True, list(ALL_TARGETS)
        if path in KPI_IMPORTS or path == PUBLISHED_APK:
            targets.add("ci")
        if path in WEBSITE_READS:
            targets.add("website")
        module = next((name for prefix, name in MODULES.items() if path.startswith(prefix)), None)
        if module is None:
            return True, list(ALL_TARGETS)
        targets |= {module, *DEPENDENTS.get(module, set())}
    return False, sorted(targets)


def main() -> None:
    full = "--full" in sys.argv[1:]
    files = [] if full else sys.stdin.read().splitlines()
    run_full, targets = decide(files, full)
    print(f"run_full={str(run_full).lower()}")
    print(f"targets={json.dumps(targets, separators=(',', ':'))}")
    print(f"has_tests={str(bool(PYTHON_TARGETS & set(targets))).lower()}")


if __name__ == "__main__":
    main()
