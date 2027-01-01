"""What the ArtLens chart must always hold (#534). Reads `helm template` output. Run by test_helm_chart.sh."""

import sys

import yaml

DATABASES = {"postgres", "qdrant", "valkey"}
OWNER_PASSWORD = "POSTGRES_PASSWORD"  # the name of a setting, not a password
COMPONENT = "app.kubernetes.io/component"

failures = []


def expect(holds: bool, what: str) -> None:
    if not holds:
        failures.append(what)


def component(item: dict) -> str:
    return item["metadata"]["labels"][COMPONENT]


def check_pod(name: str, pod: dict) -> None:
    """No admin rights, no cluster login, limits on everything."""
    security = pod["securityContext"]
    expect(security["runAsNonRoot"] is True and security["runAsUser"] > 0, f"{name} runs as root")
    expect(security["seccompProfile"] == {"type": "RuntimeDefault"}, f"{name} has no seccomp profile")
    expect(pod["automountServiceAccountToken"] is False, f"{name} gets a login to the cluster")
    expect(pod["enableServiceLinks"] is False, f"{name} gets VALKEY_PORT as an address")
    expect(not pod.get("hostNetwork"), f"{name} uses the server's own network")
    expect(not any("hostPath" in volume for volume in pod.get("volumes", [])), f"{name} mounts the disk itself")
    for container in pod["containers"]:
        locked = container["securityContext"]
        expect(locked["readOnlyRootFilesystem"] and not locked["allowPrivilegeEscalation"], f"{name} is not locked")
        expect(locked["capabilities"] == {"drop": ["ALL"]}, f"{name} keeps admin abilities")
        for kind in ("requests", "limits"):
            expect(set(container["resources"][kind]) == {"cpu", "memory"}, f"{name} has no {kind} for CPU and memory")
        for env in container.get("env", []):
            secret = env["name"].endswith(("PASSWORD", "_KEY", "TOKEN", "AUTH", "SECRET", "DSN"))
            expect(not secret or "secretKeyRef" in env.get("valueFrom", {}), f"{name}: {env['name']} is in plain text")


def check_probes(name: str, container: dict) -> None:
    for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
        expect(probe in container, f"{name} has no {probe}")


def allowed_callers(items: list[dict], database: str) -> set[str]:
    """The parts that some network rule lets into this database."""
    callers = set()
    for policy in (item for item in items if item["kind"] == "NetworkPolicy"):
        labels = policy["spec"]["podSelector"].get("matchLabels", {})
        if labels.get(COMPONENT) not in (None, database):
            continue
        for rule in policy["spec"].get("ingress", []):
            for source in rule.get("from", [{}]):
                selector = source.get("podSelector", {}).get("matchLabels", {})
                callers.add(selector.get(COMPONENT, "anyone") if "namespaceSelector" not in source else "anyone")
    return callers


def check(items: list[dict]) -> list[str]:
    failures.clear()
    expect(not any(item["kind"] == "Secret" for item in items), "the chart contains a Secret")
    services = [item for item in items if item["kind"] == "Service"]
    expect(all(item["spec"]["type"] == "ClusterIP" for item in services), "a Service opens a port on the server")

    sets = {component(item): item for item in items if item["kind"] == "StatefulSet"}
    expect(set(sets) == DATABASES, f"databases: {sorted(sets)}")
    for name, item in sets.items():
        pod = item["spec"]["template"]["spec"]
        check_pod(name, pod)
        check_probes(name, pod["containers"][0])
        expect("@sha256:" in pod["containers"][0]["image"], f"{name}'s image is not pinned")
        expect(len(item["spec"]["volumeClaimTemplates"]) == 1, f"{name} has no disk of its own")
        expect(item["spec"]["persistentVolumeClaimRetentionPolicy"]["whenDeleted"] == "Retain", f"{name}: data is lost")

    api = next(item for item in items if item["kind"] == "Deployment")
    pod = api["spec"]["template"]["spec"]
    container = pod["containers"][0]
    check_pod("api", pod)
    check_probes("api", container)
    expect("replicas" not in api["spec"], "the chart and the autoscaler both set the number of API copies")
    expect("/status" not in str(container["livenessProbe"]), "a database that is down restarts the API")
    expect(container["readinessProbe"]["httpGet"]["path"] == "/status", "the API gets visitors before it is ready")
    env = {entry["name"]: entry for entry in container["env"]}
    expect(OWNER_PASSWORD not in env, "the API gets the database owner's password")
    expect(env["FORWARDED_ALLOW_IPS"]["value"] not in ("*", ""), "visitors can choose their own address")
    catalogue = [mount for mount in container["volumeMounts"] if mount["name"] == "catalogue"]
    expect(catalogue and all(mount["readOnly"] for mount in catalogue), "the API can change the catalogue's files")

    setup = next(item for item in items if item["kind"] == "Job")
    check_pod("setup", setup["spec"]["template"]["spec"])

    scaler = next(item for item in items if item["kind"] == "HorizontalPodAutoscaler")
    expect(scaler["spec"]["scaleTargetRef"]["name"] == api["metadata"]["name"], "the autoscaler scales something else")
    expect(env["API_WORKERS"]["value"] == str(scaler["spec"]["maxReplicas"]), "the copies don't share the error limit")

    deny = [
        item["spec"]
        for item in items
        if item["kind"] == "NetworkPolicy" and item["spec"]["podSelector"] == {} and "ingress" not in item["spec"]
    ]
    expect(any(set(spec["policyTypes"]) == {"Ingress", "Egress"} for spec in deny), "traffic is open by default")
    expect(allowed_callers(items, "postgres") == {"api", "setup"}, "others than the API reach postgres")
    for database in ("qdrant", "valkey"):
        expect(allowed_callers(items, database) == {"api"}, f"others than the API reach {database}")
    disk = next(item for item in items if item["kind"] == "PersistentVolume")
    expect(disk["spec"]["persistentVolumeReclaimPolicy"] == "Retain", "removing the chart deletes the pictures")
    return list(failures)


if __name__ == "__main__":
    wrong = check([item for item in yaml.safe_load_all(sys.stdin) if item])
    print("\n".join(f"FAIL: {what}" for what in wrong))
    sys.exit(1 if wrong else 0)
