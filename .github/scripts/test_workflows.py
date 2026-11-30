"""Guards for CI and container hardening (#168): credentials, triggers, image pins, secrets."""

import re
import subprocess
from pathlib import Path, PurePosixPath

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


def test_the_valkey_acl_file_is_private_and_only_in_memory():
    valkey = load(COMPOSE)["services"]["valkey"]
    script = valkey["command"][0]
    acl_file = re.search(r"--aclfile (\S+)", script).group(1)
    # The folder holding the password is a tmpfs, so it is never written to the container's disk.
    assert str(PurePosixPath(acl_file).parent) in valkey.get("tmpfs", [])
    assert "umask 077" in script and f"chown valkey:valkey {acl_file}" in script
    assert valkey["environment"]["VALKEY_PASSWORD"].startswith("${VALKEY_PASSWORD:?")


def test_valkey_refuses_a_password_that_could_change_its_acl_rules():
    script = load(COMPOSE)["services"]["valkey"]["command"][0]
    guard = script.index("*[!A-Za-z0-9]*")
    assert guard < script.index("printf")  # checked before the ACL file is written
    assert "exit 1" in script[guard : script.index("printf")]
    assert '-ge 32 ] || { echo "VALKEY_PASSWORD must be at least 32 characters" >&2; exit 1; }' in script


KPI = ROOT / ".github" / "workflows" / "kpi.yml"


def test_the_job_that_runs_the_kpi_script_cannot_write():
    workflow = load(KPI)
    for name, job in workflow["jobs"].items():
        runs_script = any("kpi_report.py" in step.get("run", "") for step in job.get("steps", []))
        if runs_script:
            assert not writes_contents(workflow, job), f"job {name} runs the script with write access"
    assert "env" not in workflow or "GH_TOKEN" not in workflow["env"]


def test_the_job_that_can_write_runs_no_repository_code():
    workflow = load(KPI)
    writers = {name: job for name, job in workflow["jobs"].items() if writes_contents(workflow, job)}
    assert list(writers) == ["commit"]
    for step in writers["commit"]["steps"]:
        run = step.get("run", "")
        assert ".github/scripts" not in run and "python" not in run and "uv run" not in run and "make " not in run


def test_the_kpi_push_gets_the_token_only_for_that_command():
    job = load(KPI)["jobs"]["commit"]
    assert "GH_TOKEN" not in (job.get("env") or {})
    steps = job["steps"]
    commit = next(step for step in steps if step.get("name") == "Commit if anything changed")
    assert "GH_TOKEN" in commit["env"]
    assert "extraheader" in commit["run"] and "push origin HEAD:main" in commit["run"]
    assert "::add-mask::" in commit["run"]
    others = [step for step in steps if step is not commit]
    assert all("GH_TOKEN" not in (s.get("env") or {}) and "github.token" not in str(s.get("env")) for s in others)
    assert all("push origin" not in s.get("run", "") for s in others)


API_ACL_COMMANDS = {
    "ping", "incr", "incrby", "expire", "smembers", "sadd", "srem", "hget", "hmget", "hset", "hdel",
    "multi", "exec", "discard", "client|setinfo",
}  # fmt: skip


def valkey_script() -> str:
    return load(COMPOSE)["services"]["valkey"]["command"][0]


def test_the_api_valkey_user_gets_only_its_keys_and_commands():
    line = next(line for line in valkey_script().splitlines() if "user artlens_api" in line)
    words = line.split("'")[1].removesuffix("\\n").split()
    assert words[:3] == ["user", "artlens_api", "on"]
    rules = words[4:]  # after the >password placeholder
    assert "resetchannels" in rules and "-@all" in rules
    assert {rule[1:] for rule in rules if rule.startswith("~")} == {"rate:*", "phash:*"}
    assert {rule[1:] for rule in rules if rule.startswith("+")} == API_ACL_COMMANDS
    assert not any(rule.startswith(("&", "+@", "allkeys", "allcommands", "nopass")) for rule in rules)


def test_the_api_valkey_password_is_checked_before_the_acl_file_is_written():
    valkey = load(COMPOSE)["services"]["valkey"]
    script = valkey_script()
    before_write = script[: script.index("printf")]
    assert 'case "$$VALKEY_API_PASSWORD"' in before_write
    assert valkey["environment"]["VALKEY_API_PASSWORD"].startswith("${VALKEY_API_PASSWORD:?")
    assert "VALKEY_API_PASSWORD" not in script.split("exec docker-entrypoint.sh", 1)[1]


@pytest.mark.parametrize(
    ("api_password", "accepted"),
    [("", False), ("a" * 31, False), ("a" * 31 + "-", False), ("aB3" * 10 + "xy", True)],
    ids=["empty", "31 characters", "32 with a dash", "32 letters and digits"],
)
def test_the_password_guard_runs_and_refuses_unsafe_api_passwords(api_password, accepted):
    script = valkey_script()
    guard = script[: script.index("umask")].replace("$$", "$")  # compose's escape for a literal $
    env = {"PATH": "/usr/bin:/bin", "VALKEY_PASSWORD": "Z" * 32, "VALKEY_API_PASSWORD": api_password}
    result = subprocess.run(["/bin/sh", "-c", guard], env=env, capture_output=True, check=False)
    assert (result.returncode == 0) is accepted, result.stderr


def test_ci_generates_the_api_valkey_password():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "VALKEY_PASSWORD VALKEY_API_PASSWORD QDRANT_API_KEY" in ci
    assert "|VALKEY_API_PASSWORD|" in ci
