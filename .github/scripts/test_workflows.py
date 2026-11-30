"""Guards for CI and container hardening (#168): credentials, triggers, image pins, secrets."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
COMPOSE = ROOT / "infra" / "docker-compose.yml"


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def triggers(workflow: dict) -> dict:
    # YAML 1.1 reads the bare key `on` as True.
    on = workflow.get("on", workflow.get(True))
    return {on: None} if isinstance(on, str) else dict(on or {})


def writes_contents(workflow: dict, job: dict) -> bool:
    permissions = job.get("permissions", workflow.get("permissions")) or {}
    return permissions == "write-all" or (isinstance(permissions, dict) and permissions.get("contents") == "write")


def checkouts(job: dict):
    return [step for step in job.get("steps", []) if str(step.get("uses", "")).startswith("actions/checkout@")]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_a_checkout_with_write_access_leaves_no_token_on_disk(path):
    workflow = load(path)
    for name, job in workflow.get("jobs", {}).items():
        if not writes_contents(workflow, job):
            continue
        for step in checkouts(job):
            assert (step.get("with") or {}).get("persist-credentials") is False, f"{path.name}: job {name}"


def test_deploy_runs_only_by_hand():
    assert set(triggers(load(ROOT / ".github" / "workflows" / "deploy.yml"))) == {"workflow_dispatch"}


def test_every_compose_image_is_pinned_by_digest():
    for name, service in load(COMPOSE)["services"].items():
        image = service["image"]
        assert "@sha256:" in image and len(image.split("@sha256:")[1]) == 64, f"{name}: {image}"


def test_the_valkey_password_is_never_on_its_command_line():
    valkey = load(COMPOSE)["services"]["valkey"]
    command = " ".join(valkey["command"] if isinstance(valkey["command"], list) else [valkey["command"]])
    assert "--requirepass" not in command
    assert "${VALKEY_PASSWORD" not in command  # compose would paste the value into the arguments
    assert "--aclfile" in command


def test_valkey_still_drops_root_through_the_images_entrypoint():
    valkey = load(COMPOSE)["services"]["valkey"]
    assert valkey["entrypoint"][:2] == ["tini", "--"]
    assert "exec docker-entrypoint.sh valkey-server" in " ".join(valkey["command"])


def test_the_kpi_push_gets_the_token_only_for_that_command():
    job = load(ROOT / ".github" / "workflows" / "kpi.yml")["jobs"]["report"]
    steps = job["steps"]
    commit = next(step for step in steps if step.get("name") == "Commit if anything changed")
    assert "GH_TOKEN" in commit["env"]
    assert "extraheader" in commit["run"] and "push origin HEAD:main" in commit["run"]
    others = [step for step in steps if step is not commit]
    assert all("push origin" not in step.get("run", "") for step in others)
