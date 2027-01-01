"""Check what infra/argocd sends to the cluster (#535): small, without admin rights, and limited to ArtLens.

python check_argocd.py <argocd.yaml> <application.yaml> <project.yaml> <chart folder>
"""

import re
import sys
from pathlib import Path

import yaml

CHART_KINDS = {
    "ConfigMap": "configmaps",
    "Service": "services",
    "PersistentVolume": "persistentvolumes",
    "PersistentVolumeClaim": "persistentvolumeclaims",
    "Deployment": "deployments",
    "StatefulSet": "statefulsets",
    "Job": "jobs",
    "HorizontalPodAutoscaler": "horizontalpodautoscalers",
    "NetworkPolicy": "networkpolicies",
}
TYPES = {"string": str, "boolean": bool, "integer": int, "object": dict, "array": list}


def schema_problems(value: object, schema: dict, where: str) -> list[str]:
    """Unknown fields, missing fields and wrong types, by Argo CD's own definition."""
    wanted = TYPES.get(schema.get("type", ""))
    if wanted and (not isinstance(value, wanted) or (wanted is int and isinstance(value, bool))):
        return [f"{where}: {value!r} is not a {schema['type']}"]
    problems = []
    if isinstance(value, dict) and "properties" in schema:
        problems += [f"{where}: no {name}" for name in schema.get("required", []) if name not in value]
        for name, item in value.items():
            if name not in schema["properties"]:
                problems.append(f"{where}: Argo CD knows no {name}")
            else:
                problems += schema_problems(item, schema["properties"][name], f"{where}.{name}")
    if isinstance(value, list):
        for item in value:
            problems += schema_problems(item, schema.get("items", {}), f"{where}[]")
    return problems


def install_problems(docs: list[dict]) -> list[str]:
    problems = []
    for doc in docs:
        name = f"{doc['kind']} {doc['metadata']['name']}"
        if "applicationset-controller" in name or "argocd-server" in name:
            problems.append(f"{name} is not needed")
        rules = doc["rules"] if doc["kind"] in {"Role", "ClusterRole"} else []
        if any("*" in rule.get(part, []) for rule in rules for part in ("resources", "verbs")):
            problems.append(f"{name} may do everything")
        if any(
            "persistentvolumes" in rule["resources"]
            and {"update", "patch", "delete"} & set(rule["verbs"])
            and rule.get("resourceNames") != ["artlens-test-artlens-catalogue"]
            for rule in rules
        ):
            problems.append(f"{name} may change the databases' disks")
        if doc["kind"] == "Service" and doc["spec"].get("type", "ClusterIP") != "ClusterIP":
            problems.append(f"{name} opens a port on the server")
        if doc["kind"] not in {"Deployment", "StatefulSet"}:
            continue
        pod = doc["spec"]["template"]["spec"]
        if pod.get("hostNetwork"):
            problems.append(f"{name} uses the server's own network")
        for box in pod["containers"] + pod.get("initContainers", []):
            if "@sha256:" not in box["image"]:
                problems.append(f"{name}: {box['image']} is not fixed by digest")
            if "memory" not in box.get("resources", {}).get("limits", {}):
                problems.append(f"{name}: {box['name']} has no memory limit")
            if any("hostPort" in port for port in box.get("ports", [])):
                problems.append(f"{name}: {box['name']} opens a port on the server")
    return problems


def kind_problems(docs: list[dict], own: list[dict], chart: Path) -> list[str]:
    """Everything the chart makes must be allowed in all three places, or Argo CD stops."""
    find = {(doc["kind"], doc["metadata"]["name"]): doc for doc in docs + own}
    rules = find["Role", "argocd"]["rules"] + find["ClusterRole", "argocd-application-controller"]["rules"]
    writable = {name for rule in rules if "patch" in rule["verbs"] for name in rule["resources"]}
    settings = find["ConfigMap", "argocd-cm"]["data"]["resource.inclusions"]
    watched = {kind for item in yaml.safe_load(settings) for kind in item["kinds"]}
    spec = find["AppProject", "artlens"]["spec"]
    allowed = {item["kind"] for item in spec["clusterResourceWhitelist"] + spec["namespaceResourceWhitelist"]}
    made = set(re.findall(r"^kind: (\w+)$", "".join(f.read_text() for f in chart.glob("templates/*.yaml")), re.M))
    if not made:
        return [f"{chart} has no chart (#534)"]
    problems = [f"{kind}: new in the chart, add it to infra/argocd" for kind in sorted(made - set(CHART_KINDS))]
    for kind in sorted(made & set(CHART_KINDS)):
        places = {"Role": CHART_KINDS[kind] in writable, "inclusions": kind in watched, "AppProject": kind in allowed}
        problems += [f"{kind} is missing in the {place}" for place, ok in places.items() if not ok]
    if writable != {CHART_KINDS[kind] for kind in made & set(CHART_KINDS)}:
        problems.append(f"Argo CD may change more than the chart makes: {sorted(writable)}")
    return problems


def app_problems(app: dict) -> list[str]:
    source, policy = app["spec"]["source"], app["spec"]["syncPolicy"]["automated"]
    values = {item["name"]: item["value"] for item in source["helm"]["parameters"]}
    checks = {
        "it does not follow deploy/test": source["targetRevision"] == "deploy/test",
        "the image is not the chart's own commit": values["api.tag"] == "$ARGOCD_APP_REVISION",
        "manual changes stay": policy == {"prune": True, "selfHeal": True},
        "a value for the server is not filled in": "SERVER_" not in str(app),
        "removing Argo CD would remove ArtLens": "finalizers" not in app["metadata"],
    }
    return [problem for problem, ok in checks.items() if not ok]


def main() -> None:
    docs, apps, own = ([doc for doc in yaml.safe_load_all(Path(p).read_text()) if doc] for p in sys.argv[1:4])
    schemas = {
        doc["spec"]["names"]["kind"]: doc["spec"]["versions"][0]["schema"]["openAPIV3Schema"]
        for doc in docs
        if doc["kind"] == "CustomResourceDefinition"
    }
    problems = install_problems(docs) + kind_problems(docs, own, Path(sys.argv[4])) + app_problems(apps[0])
    for doc in apps + own:
        if doc["kind"] in schemas:
            problems += schema_problems(doc, schemas[doc["kind"]], doc["kind"])
    print("\n".join(problems), end="\n" if problems else "")
    sys.exit(bool(problems))


if __name__ == "__main__":
    main()
