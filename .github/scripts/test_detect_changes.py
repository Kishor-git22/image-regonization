import subprocess
import sys
from pathlib import Path

import pytest
from detect_changes import ALL_TARGETS, decide

FULL = (True, list(ALL_TARGETS))


@pytest.mark.parametrize(
    "files",
    [
        ["README.md"],
        ["docs/MASTER_PLAN.md", "README.md"],
        ["LICENSE"],
        [".github/dependabot.yml", ".pre-commit-config.yaml"],
        [".github/workflows/deploy.yml"],
        # What a release pull request changes, so releasing never runs the test suite.
        ["CHANGELOG.md", "version.txt", ".release-please-manifest.json"],
        ["release-please-config.json", ".github/workflows/release.yml"],
        # What the daily KPI job commits.
        ["README.md", "docs/kpi/README.md", "docs/kpi/recognition.csv", "docs/kpi/recall.svg"],
        [],
        ["", "  "],
    ],
)
def test_docs_and_tooling_only_run_no_tests(files):
    assert decide(files) == (False, [])


def test_a_new_model_result_runs_the_script_tests_that_load_it():
    assert decide(["docs/kpi/models/dinov3-strong.json", "docs/kpi/README.md"]) == (False, ["ci"])


def test_a_change_to_the_pull_request_template_runs_the_script_tests():
    assert decide([".github/pull_request_template.md", "README.md"]) == (False, ["ci"])


@pytest.mark.parametrize("path", ["mobile/src/settings.ts", "mobile/src/indiaMap.ts"])
def test_an_app_file_that_the_website_tests_read_tests_both(path):
    assert decide([path]) == (False, ["mobile", "website"])


def test_a_backend_change_tests_the_api_only():
    assert decide(["backend/artlens_api/health.py", "backend/tests/test_health.py"]) == (False, ["api"])


def test_an_ai_change_also_tests_the_api_that_imports_it():
    assert decide(["ai/artlens_ai/vocabulary.py"]) == (False, ["ai", "api"])


def test_docs_alongside_code_do_not_widen_the_run():
    assert decide(["backend/artlens_api/health.py", "README.md"]) == (False, ["api"])


@pytest.mark.parametrize(
    "path",
    [
        "backend/artlens_api/main.py",
        "backend/artlens_api/config.py",
        "backend/artlens_api/ratelimit.py",
        "backend/artlens_api/catalog.py",
        "ai/artlens_ai/setup_api_user.py",
        "ai/artlens_ai/images.py",
        "ai/artlens_ai/db.py",
        "ai/artlens_ai/settings.py",
        "ai/artlens_ai/migrations/002_anything.sql",
    ],
)
def test_a_security_sensitive_change_runs_everything(path):
    assert decide([path]) == FULL


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        ".env.example",
        "Makefile",
        ".audit-allowlist.json",
        "infra/docker-compose.yml",
        "scripts/build-android-apk.sh",
        ".github/workflows/ci.yml",
        ".github/scripts/detect_changes.py",
    ],
)
def test_a_shared_change_runs_everything(path):
    assert decide([path]) == FULL


@pytest.mark.parametrize("path", ["websites/index.html", "data/something", "newfolder/x.py", "setup.cfg"])
def test_an_unknown_path_runs_everything_rather_than_nothing(path):
    assert decide([path]) == FULL


def test_one_sensitive_file_among_many_still_runs_everything():
    assert decide(["README.md", "backend/artlens_api/health.py", "backend/artlens_api/main.py"]) == FULL


def test_full_flag_runs_everything_regardless_of_files():
    assert decide(["README.md"], full=True) == FULL


def run_script(stdin: str, *args: str) -> dict[str, str]:
    script = Path(__file__).with_name("detect_changes.py")
    output = subprocess.run(
        [sys.executable, str(script), *args], input=stdin, capture_output=True, text=True, check=True
    ).stdout
    return dict(line.split("=", 1) for line in output.splitlines())


def test_output_is_github_output_format():
    assert run_script("ai/artlens_ai/search.py\n") == {
        "run_full": "false",
        "targets": '["ai","api"]',
        "has_tests": "true",
    }


def test_output_for_a_docs_only_change_has_no_tests():
    assert run_script("README.md\n") == {"run_full": "false", "targets": "[]", "has_tests": "false"}


def test_output_with_the_full_flag():
    assert run_script("", "--full") == {
        "run_full": "true",
        "targets": '["ai","api","ci","mobile","website"]',
        "has_tests": "true",
    }


def test_a_website_change_tests_the_website_only():
    assert decide(["website/index.html", "website/data/catalogue.json", "website/tests/site.spec.ts"]) == (
        False,
        ["website"],
    )
    assert run_script("website/app.js\n") == {"run_full": "false", "targets": '["website"]', "has_tests": "false"}


def test_a_new_android_app_also_runs_the_script_test_that_checks_it():
    assert run_script("website/downloads/ArtLens.apk\nwebsite/data/android.json\n") == {
        "run_full": "false",
        "targets": '["ci","website"]',
        "has_tests": "true",
    }


def test_the_website_export_tool_tests_the_ai_package():
    assert decide(["ai/artlens_ai/export_website.py"]) == (False, ["ai", "api"])


@pytest.mark.parametrize("path", ["ai/artlens_ai/release_notes.py", "ai/artlens_ai/__init__.py"])
def test_what_the_kpi_script_imports_also_runs_the_script_tests(path):
    assert decide([path]) == (False, ["ai", "api", "ci"])


def test_a_mobile_change_tests_the_app_only():
    assert decide(["mobile/App.tsx", "mobile/src/api.ts", "mobile/package-lock.json"]) == (False, ["mobile"])


def test_a_mobile_only_change_needs_no_python_test_job():
    assert run_script("mobile/src/api.ts\n") == {"run_full": "false", "targets": '["mobile"]', "has_tests": "false"}


def test_mobile_and_backend_together_run_both():
    assert run_script("mobile/src/api.ts\nbackend/artlens_api/health.py\n") == {
        "run_full": "false",
        "targets": '["api","mobile"]',
        "has_tests": "true",
    }
