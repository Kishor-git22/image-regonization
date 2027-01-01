#!/usr/bin/env bash
# ArtLens on Kubernetes (k3s) on our own server, next to the API that runs directly (#534).
# docs/kubernetes.md has every step.
#
#   install.sh cluster        install k3s and Helm, and close the cluster's ports to the network
#   install.sh build          build this commit's API image on this server, for the cluster
#   install.sh artlens        install or update ArtLens in the test namespace
#   install.sh copy-data      copy the live catalogue and search index into the test namespace
#   install.sh check          what runs, and what the network can reach
#   install.sh remove         remove ArtLens and its data from the test namespace
#   install.sh remove-cluster remove k3s and everything in it
#
# It never changes the live API or its databases. copy-data reads them, and makes and deletes one
# snapshot for each search collection. Safe to run again. Run it as the login user; it asks for sudo itself.
set -euo pipefail

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
SUDO=${SUDO-sudo}
DOCKER=${DOCKER:-docker}
ENV_FILE=${ENV_FILE:-.env}
ROOT=${ROOT:-}   # the tests install into a folder instead of /
NAMESPACE=${NAMESPACE:-artlens-test}
DATA=${ARTLENS_DATA:-$PWD/data}
RELEASE=artlens
SECRET=artlens-secrets
MIN_FREE_GB=15   # also in docs/kubernetes.md
IMAGE=ghcr.io/kishor-git22/artlens-api
# The last version whose download was checked by hand. Change a version and its checksum together.
K3S_VERSION=v1.37.4+k3s1
K3S_SHA=ad6b0a993104a25431e33689048daa021c446e0dbe084da22ab3efe4cea65107
K3S_SETUP_SHA=ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b
HELM_VERSION=v4.3.3
HELM_SHA=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
# Always this file: "cluster" writes it and "remove-cluster" deletes it, so it must never be another cluster's.
export KUBECONFIG=$HOME/.kube/artlens.yaml
umask 077

WORK=""
FORWARDS=()
LIVE_SNAPSHOT=""   # "collection name" of a snapshot on the live Qdrant that is not deleted yet
cleanup() {
  if [ -n "$LIVE_SNAPSHOT" ]; then delete_live_snapshot || say "delete this snapshot on the live Qdrant by hand: $LIVE_SNAPSHOT" >&2; fi
  if [ "${#FORWARDS[@]}" -gt 0 ]; then kill "${FORWARDS[@]}" 2>/dev/null || true; fi
  if [ -n "$WORK" ]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT

die() { echo "k3s: $*" >&2; exit 1; }
say() { echo "k3s: $*"; }
workdir() { [ -n "$WORK" ] || WORK=$(mktemp -d -p "${STAGING:-/var/tmp}"); }
k() { kubectl -n "$NAMESPACE" "$@"; }
# Argo CD (#535) keeps the namespace the same as git, so it would undo what artlens and remove do.
argocd_runs() { kubectl -n argocd get application artlens >/dev/null 2>&1; }
without_argocd() { ! argocd_runs || die "Argo CD runs this namespace; first: infra/argocd/install.sh remove"; }

download() { # address, checksum, file
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum --check --quiet || die "the download $1 is not the file we checked; nothing was installed"
}

cluster() {
  [ "$(whoami)" != root ] || die "run this as the login user, not root"
  [ "$(uname -m)" = x86_64 ] || die "the pinned downloads are for x86_64 servers"
  local tool
  for tool in curl nft python3 openssl; do command -v "$tool" >/dev/null || die "$tool is not installed"; done
  workdir
  local release="https://github.com/k3s-io/k3s/releases/download/${K3S_VERSION/+/%2B}"
  say "downloading k3s $K3S_VERSION and Helm $HELM_VERSION"
  download "$release/k3s" "$K3S_SHA" "$WORK/k3s"
  download "https://raw.githubusercontent.com/k3s-io/k3s/${K3S_VERSION/+/%2B}/install.sh" "$K3S_SETUP_SHA" "$WORK/setup.sh"
  download "https://get.helm.sh/helm-$HELM_VERSION-linux-amd64.tar.gz" "$HELM_SHA" "$WORK/helm.tar.gz"
  tar -xzf "$WORK/helm.tar.gz" -C "$WORK" linux-amd64/helm

  # The firewall first, so the cluster's ports are never open to the network, not even for a moment.
  $SUDO install -D -m 644 infra/k3s/firewall.nft "$ROOT/etc/artlens/k3s-firewall.nft"
  $SUDO install -D -m 644 infra/k3s/artlens-k3s-firewall.service "$ROOT/etc/systemd/system/artlens-k3s-firewall.service"
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable artlens-k3s-firewall
  $SUDO systemctl restart artlens-k3s-firewall || die "the firewall did not start; k3s was not installed"

  # Readable, with no secret in it: kubectl reads it too and warns on every call if it can't.
  $SUDO install -D -m 644 infra/k3s/config.yaml "$ROOT/etc/rancher/k3s/config.yaml"
  $SUDO install -D -m 755 "$WORK/linux-amd64/helm" "$ROOT/usr/local/bin/helm"
  $SUDO install -D -m 755 "$WORK/k3s" "$ROOT/usr/local/bin/k3s"
  # Started here and not by k3s's setup, which would not notice a changed config.yaml.
  $SUDO env INSTALL_K3S_SKIP_DOWNLOAD=true INSTALL_K3S_SKIP_START=true sh "$WORK/setup.sh"
  $SUDO systemctl restart k3s

  mkdir -p "$(dirname "$KUBECONFIG")"
  for _ in $(seq 30); do $SUDO test -s "$ROOT/etc/rancher/k3s/k3s.yaml" && break; sleep 2; done
  $SUDO cat "$ROOT/etc/rancher/k3s/k3s.yaml" > "$KUBECONFIG"
  chmod 600 "$KUBECONFIG"
  for _ in $(seq 60); do [ -n "$(kubectl get nodes -o name 2>/dev/null)" ] && break; sleep 2; done
  kubectl wait --for=condition=Ready node --all --timeout=180s
  say "the cluster runs, and starts by itself after a restart"
}

# The commit's image, when CI has not published it: for a branch that is being tested.
build() {
  local tag; tag=$(git rev-parse HEAD)
  [ -z "$(git status --porcelain -- Dockerfile backend ai pyproject.toml uv.lock)" ] \
    || die "the code has changes that are not committed, so the image would not be commit $tag"
  $DOCKER build --build-arg "APT_DATE=$(date +%F)" --tag "$IMAGE:$tag" .
  $DOCKER save "$IMAGE:$tag" | $SUDO k3s ctr --namespace k8s.io images import -
  say "the cluster has the image of commit $tag"
}

# The namespace's own passwords, made here and kept only in the cluster, encrypted. They reach kubectl
# through its standard input, never as an argument.
secrets() {
  if k get secret "$SECRET" >/dev/null 2>&1; then return 0; fi
  # All are made before the Secret is: if one fails, there is no Secret with an empty password.
  local name values=""
  for name in POSTGRES_PASSWORD API_POSTGRES_PASSWORD VALKEY_PASSWORD VALKEY_API_PASSWORD QDRANT_API_KEY HEALTH_TOKEN; do
    values+="$name=$(openssl rand -hex 32)"$'\n'
  done
  printf '%s' "$values" | k create secret generic "$SECRET" --from-env-file=/dev/stdin
}

artlens() {
  without_argocd
  local tag=${TAG:-}
  [ -n "$tag" ] || tag=$(git rev-parse HEAD)
  [[ $tag =~ ^[0-9a-f]{40}$ ]] || die "TAG must be a full commit, for example $(git rev-parse HEAD)"
  # Kubernetes would make a missing folder itself, empty and in the live data. The list is values.yaml's.
  local folder
  for folder in images keypoints keypoints-lowres vocabulary models; do
    [ -d "$DATA/$folder" ] || die "$DATA has no folder $folder"
  done
  kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  # Kubernetes refuses every pod here that asks for admin rights.
  kubectl label namespace "$NAMESPACE" --overwrite pod-security.kubernetes.io/enforce=restricted >/dev/null
  secrets
  # After Argo CD is removed, its parts have no Helm owner: take them over.
  helm upgrade --install "$RELEASE" infra/helm/artlens --namespace "$NAMESPACE" --wait --timeout 10m \
    --take-ownership --force-conflicts \
    --set-string "api.tag=$tag" --set-string "catalogue.path=$DATA" \
    --set "api.user=$(stat -c %u "$DATA/images")" --set "api.group=$(stat -c %g "$DATA/images")"
  say "ArtLens runs in the namespace $NAMESPACE"
}

env_value() { grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true; }
json() { python3 -I -c "import json,sys; d=json.load(sys.stdin); $1"; }
valid_name() { [[ $1 =~ ^[A-Za-z0-9_.-]+$ && $1 != *..* ]] || die "unexpected name from Qdrant: $1"; }

forward() { # part, port here, port there
  if (: < "/dev/tcp/127.0.0.1/$2") 2>/dev/null; then die "port $2 on this server is already in use"; fi
  # kubectl itself and not k: cleanup must stop this process, not a shell around it.
  kubectl -n "$NAMESPACE" port-forward --address 127.0.0.1 "service/$RELEASE-$1" "$2:$3" >/dev/null &
  FORWARDS+=("$!")
  for _ in $(seq 50); do (: < "/dev/tcp/127.0.0.1/$2") 2>/dev/null && return 0; sleep 0.2; done
  die "can't reach $1 in the cluster"
}

delete_live_snapshot() {
  local collection name; read -r collection name <<< "$LIVE_SNAPSHOT"
  curl -fsS -m 120 -H "@$WORK/live" -X DELETE "$LIVE/collections/$collection/snapshots/$name?wait=true" >/dev/null \
    && LIVE_SNAPSHOT=""
}

copy_data() {
  workdir
  local key collection collections name new=http://127.0.0.1:26333 port free
  port=$(env_value QDRANT_PORT); LIVE=http://127.0.0.1:${port:-6333}
  # The keys go to curl in files, never as arguments.
  key=$(env_value QDRANT_API_KEY); [[ $key =~ ^[[:graph:]]+$ ]] || die "QDRANT_API_KEY in $ENV_FILE is missing"
  printf 'api-key: %s\n' "$key" > "$WORK/live"
  key=$(k get secret "$SECRET" -o 'jsonpath={.data.QDRANT_API_KEY}' | base64 -d || true); [ -n "$key" ] || die "run first: install.sh artlens"
  printf 'api-key: %s\n' "$key" > "$WORK/new"
  unset key
  # Before anything is changed. Not inside the loop's "done < <(...)", which would hide a failure.
  collections=$(curl -fsS -m 60 -H "@$WORK/live" "$LIVE/collections" | json 'print("\n".join(c["name"] for c in d["result"]["collections"]))')
  [ -n "$collections" ] || die "the live Qdrant has no search collections"

  # Each search collection is on the disk several times for a moment. A full disk would stop the live databases.
  free=$(df -Pk "$WORK" | awk 'NR == 2 { print int($4 / 1048576) }')
  [ "$free" -ge "$MIN_FREE_GB" ] || die "only $free GB of disk is free, and the copy needs $MIN_FREE_GB; nothing was copied"

  say "copying the catalogue"
  # shellcheck disable=SC2016 # the containers' shells expand these, not this one
  $DOCKER compose --env-file "$ENV_FILE" -f infra/docker-compose.yml exec -T postgres \
    sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-acl' > "$WORK/catalogue.dump"
  # shellcheck disable=SC2016
  k exec -i "statefulset/$RELEASE-postgres" -- \
    sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-acl --single-transaction' \
    < "$WORK/catalogue.dump"
  rm -f -- "$WORK/catalogue.dump"

  # Not 16333: the Qdrant of the CI tests uses that one (infra/ci-slot.sh).
  forward qdrant 26333 6333
  while read -r collection; do
    valid_name "$collection"
    say "copying the search collection $collection"
    name=$(curl -fsS -m 1800 -H "@$WORK/live" -X POST "$LIVE/collections/$collection/snapshots?wait=true" | json 'print(d["result"]["name"])')
    valid_name "$name"
    LIVE_SNAPSHOT="$collection $name"
    curl -fsS -m 1800 -H "@$WORK/live" -o "$WORK/snapshot" "$LIVE/collections/$collection/snapshots/$name"
    delete_live_snapshot
    curl -fsS -m 1800 -H "@$WORK/new" -X POST -F "snapshot=@$WORK/snapshot" \
      "$new/collections/$collection/snapshots/upload?wait=true&priority=snapshot" >/dev/null
    rm -f -- "$WORK/snapshot"
  done <<< "$collections"

  # The copied tables have no rights for the API's user yet: run the setup job again.
  k delete job -l app.kubernetes.io/component=setup --ignore-not-found >/dev/null
  if argocd_runs; then
    # Argo CD makes the deleted job again by itself. Helm would put back the version it last installed.
    local job
    for _ in $(seq 60); do
      job=$(k get job -l app.kubernetes.io/component=setup -o name || true)
      [ -z "$job" ] || break
      sleep 2
    done
    [ -n "$job" ] || die "Argo CD did not make the setup job again in 2 minutes; see infra/argocd/install.sh status, then run copy-data again"
  else
    helm upgrade "$RELEASE" infra/helm/artlens --namespace "$NAMESPACE" --reuse-values --wait --timeout 10m >/dev/null
  fi
  k wait --for=condition=Complete job -l app.kubernetes.io/component=setup --timeout=300s >/dev/null
  k exec "deployment/$RELEASE-api" -- python -m artlens_ai.build_index --refill-cache
  k rollout restart "deployment/$RELEASE-api" >/dev/null
  k rollout status "deployment/$RELEASE-api" --timeout=300s
  say "the test namespace has its own copy of the catalogue"
}

bad=0
report() { # what, got, wanted
  if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "WRONG $1: $2, expected $3"; bad=1; fi
}

check() {
  local name
  for name in artlens-k3s-firewall k3s; do
    report "$name starts at boot" "$(systemctl is-enabled "$name" 2>/dev/null || true)" enabled
    report "$name runs" "$(systemctl is-active "$name" 2>/dev/null || true)" active
  done
  report "the firewall rules are in place" \
    "$($SUDO nft list table inet artlens_k3s 2>/dev/null | grep -c ' drop$' || true)" 2
  report "passwords are stored encrypted" \
    "$($SUDO k3s secrets-encrypt status 2>/dev/null | sed -n 's/^Encryption Status: //p')" Enabled
  report "no Service opens a port on this server" \
    "$({ kubectl get service -A -o 'jsonpath={range .items[*]}{.spec.type}{"\n"}{end}' || echo unknown; } | grep -cvE '^(ClusterIP)?$' || true)" 0
  for name in postgres qdrant valkey; do
    report "$name is ready" "$(k get statefulset "$RELEASE-$name" -o 'jsonpath={.status.readyReplicas}' 2>/dev/null || true)" 1
  done
  report "the API is ready" "$(k get deployment "$RELEASE-api" -o 'jsonpath={.status.conditions[?(@.type=="Available")].status}' 2>/dev/null || true)" True
  report "the autoscaler sees the load" "$(k get hpa "$RELEASE-api" -o 'jsonpath={.status.conditions[?(@.type=="ScalingActive")].status}' 2>/dev/null || true)" True
  # A taste of the network rules. infra/tests/check_helm_chart.py checks all of them.
  report "the API reaches the databases" "$(reach "deployment/$RELEASE-api" postgres:5432 qdrant:6333 valkey:6379)" "yes yes yes"
  report "a database can't call out" "$(k exec "statefulset/$RELEASE-postgres" -- sh -c "nc -z -w 3 $RELEASE-valkey 6379 && echo yes || echo no" 2>/dev/null || true)" no
  if [ "$bad" = 1 ]; then die "something above is WRONG"; fi
  say "from another computer, this must fail: nc -z -w 3 <this server's address> 6443"
}

reach() { # pod, name:port...
  local pod=$1; shift
  k exec "$pod" -- python -c '
import socket, sys
def ask(target):
    host, port = target.split(":")
    try:
        socket.create_connection((host, int(port)), 3).close()
        return "yes"
    except OSError:
        return "no"
print(*[ask(target) for target in sys.argv[1:]])' "${@/#/$RELEASE-}" 2>/dev/null || true
}

confirm() { # what to type
  echo "Type '$1' to go on:"
  local answer; read -r answer || true
  [ "$answer" = "$1" ] || die "not confirmed; nothing changed"
}

remove() {
  without_argocd
  echo "This deletes the namespace $NAMESPACE: its databases, passwords and logs. The live API is not touched."
  confirm "remove $NAMESPACE"
  helm uninstall "$RELEASE" --namespace "$NAMESPACE" --ignore-not-found --wait
  kubectl delete namespace "$NAMESPACE" --wait --timeout=300s
  say "removed. The pictures and keypoints in $DATA are still there."
}

# What Kubernetes has mounted in its own folders on this server. The pictures are among these mounts.
mounted() { awk '$2 ~ "^/var/lib/(kubelet|rancher)/" { print $2 }' "$ROOT/proc/self/mounts"; }

remove_cluster() {
  echo "This removes k3s and everything in it. The live API, Docker and $DATA are not touched."
  confirm "remove the cluster"
  # The pods see the real pictures through mounts in /var/lib/kubelet, and k3s's two scripts delete that
  # folder with rm -rf. So stop k3s and unmount everything there first, and go on only when nothing is left.
  $SUDO systemctl stop k3s
  local path left
  for path in $(mounted | sort -r); do $SUDO umount "$path" || true; done
  left=$(mounted)
  [ -z "$left" ] || die "still mounted in the cluster: $left. Nothing was deleted; restart the server and try again"
  $SUDO "$ROOT/usr/local/bin/k3s-killall.sh"
  $SUDO "$ROOT/usr/local/bin/k3s-uninstall.sh"
  $SUDO systemctl disable --now artlens-k3s-firewall
  $SUDO nft delete table inet artlens_k3s 2>/dev/null || true
  rm -f -- "$KUBECONFIG"
  say "the cluster is gone"
}

case "${1:-}" in
  cluster) cluster ;;
  build) build ;;
  artlens) artlens ;;
  copy-data) copy_data ;;
  check) check ;;
  remove) remove ;;
  remove-cluster) remove_cluster ;;
  *) die "usage: install.sh cluster | build | artlens | copy-data | check | remove | remove-cluster" ;;
esac
