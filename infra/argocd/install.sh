#!/usr/bin/env bash
# Argo CD: keeps the test namespace the same as main (#535). Run it on the server, as the login user,
# after infra/k3s/install.sh. docs/argocd.md has every step.
#
#   install.sh install            install or update Argo CD; a rollback stays until resume
#   install.sh status             what runs, and the last versions
#   install.sh page               show the Argo CD page on this server only, until Ctrl+C
#   install.sh rollback <commit>  run another version, and say how long it took
#   install.sh resume             follow main again after a rollback
#   install.sh remove             remove Argo CD; ArtLens keeps running
#
# It never touches the live API. Safe to run again.
set -euo pipefail

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
NAMESPACE=artlens-test   # also in project.yaml and application.yaml
DATA=${ARTLENS_DATA:-$PWD/data}
BRANCH=deploy/test
REPO=https://github.com/Kishor-git22/image-regonization.git
IMAGE=kishor-git22/artlens-api
PORT=${PORT:-8088}
WAIT=${WAIT:-600}   # seconds
# The last version whose downloads were checked by hand. Change these together, with the image digests
# in kustomization.yaml.
ARGOCD_VERSION=v3.6.7
MANIFEST_SHA=4ef58c3726ada9932de025ac6891cf473e2aefacfbf4d70b63a44f287947094f
CLI_SHA=ba0626c66c1edb9f2e0b19ed3bae641c9994c915abb586e3ff226a58bd19034b
export KUBECONFIG=$HOME/.kube/artlens.yaml   # never the one from the shell: it could be another cluster
umask 077

WORK=$(mktemp -d)
trap 'rm -rf -- "$WORK"' EXIT

die() { echo "argocd: $*" >&2; exit 1; }
say() { echo "argocd: $*"; }
argo() { kubectl -n argocd "$@"; }
k() { kubectl -n "$NAMESPACE" "$@"; }
app() { argo get application artlens -o "jsonpath=$1"; }

download() { # address, checksum, file
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c - >/dev/null 2>&1 || die "the download $1 is not the file we checked; nothing was changed"
}

# Argo CD's own parts, as they are sent to the cluster.
manifest() {
  cp infra/argocd/kustomization.yaml "$WORK/"
  download "https://raw.githubusercontent.com/argoproj/argo-cd/$ARGOCD_VERSION/manifests/core-install.yaml" \
    "$MANIFEST_SHA" "$WORK/core-install.yaml"
  kubectl kustomize "$WORK"
}

application() { # branch or commit to follow
  [[ $DATA =~ ^/[A-Za-z0-9._/-]+$ ]] || die "the path $DATA has characters that this script does not accept"
  sed -e "s#SERVER_DATA#$DATA#" -e "s#SERVER_USER#$(stat -c %u "$DATA/images")#" \
    -e "s#SERVER_GROUP#$(stat -c %g "$DATA/images")#" infra/argocd/application.yaml \
    | sed -e "s#targetRevision: $BRANCH\$#targetRevision: $1#"
}

install() {
  [ -d "$DATA/images" ] || die "$DATA has no pictures"
  k get secret artlens-secrets >/dev/null 2>&1 || die "run first: infra/k3s/install.sh artlens"
  [ -n "$(git ls-remote "$REPO" "refs/heads/$BRANCH")" ] \
    || die "the branch $BRANCH does not exist yet: CI makes it after the next merge to main"
  manifest > "$WORK/argocd.yaml"
  # After a rollback it follows a fixed commit. Following the branch again would bring the bad version back.
  local target; target=$(app '{.spec.source.targetRevision}' 2>/dev/null || true)
  [[ $target =~ ^[0-9a-f]{40}$ ]] || target=$BRANCH
  application "$target" > "$WORK/application.yaml"
  kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  # Kubernetes refuses every pod here that asks for admin rights.
  kubectl label namespace argocd --overwrite pod-security.kubernetes.io/enforce=restricted >/dev/null
  argo apply --server-side --force-conflicts -f "$WORK/argocd.yaml" >/dev/null
  kubectl wait --for=condition=Established --timeout=60s crd/applications.argoproj.io crd/appprojects.argoproj.io >/dev/null
  # Before the Application: this limits Argo CD to the test namespace.
  kubectl apply -f infra/argocd/project.yaml >/dev/null
  argo rollout status deployment/argocd-redis --timeout=300s
  argo rollout status deployment/argocd-repo-server --timeout=300s
  argo rollout status statefulset/argocd-application-controller --timeout=300s
  kubectl apply -f "$WORK/application.yaml" >/dev/null
  say "Argo CD runs. It looks for a new version every 3 minutes; see: install.sh status"
  if [ "$target" != "$BRANCH" ]; then say "it stays on $target, as before; to follow main again: install.sh resume"; fi
}

status() {
  echo "follows:  $(app '{.spec.source.targetRevision}')"
  echo "commit:   $(app '{.status.sync.revision}')"
  echo "same as git: $(app '{.status.sync.status}')   health: $(app '{.status.health.status}')"
  app '{range .status.conditions[*]}{.type}: {.message}{"\n"}{end}'
  echo "last versions, the newest last:"
  app '{range .status.history[*]}  {.deployedAt}  {.revision}{"\n"}{end}'
  argo get pods
  local open
  open=$(argo get service -o 'jsonpath={range .items[*]}{.metadata.name} {.spec.type}{"\n"}{end}' | grep -v ' ClusterIP$' || true)
  [ -z "$open" ] || die "WRONG: a part of Argo CD opens a port on this server: $open"
}

# The page is not in the cluster: this command is the page, and it has no login. So it listens on this
# server's own address only, and is gone after Ctrl+C.
page() {
  local cli="$HOME/.cache/artlens/argocd-$ARGOCD_VERSION"
  if ! echo "$CLI_SHA  $cli" | sha256sum -c - >/dev/null 2>&1; then
    say "downloading the Argo CD program (265 MB, once)"
    mkdir -p "$(dirname "$cli")"
    download "https://github.com/argoproj/argo-cd/releases/download/$ARGOCD_VERSION/argocd-linux-amd64" "$CLI_SHA" "$WORK/argocd"
    chmod 700 "$WORK/argocd"
    mv "$WORK/argocd" "$cli"
  fi
  say "on your own computer: ssh -L $PORT:127.0.0.1:$PORT <this server>, then open http://127.0.0.1:$PORT"
  "$cli" admin dashboard --namespace argocd --address 127.0.0.1 --port "$PORT"
}

# Only CI publishes images, and only for a commit of main that passed every check.
published() { # commit
  local token
  token=$(curl -fsS -m 30 "https://ghcr.io/token?scope=repository:$IMAGE:pull" \
    | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["token"])')
  # The token is a public one that anybody gets; it goes through a file all the same.
  printf 'Authorization: Bearer %s\n' "$token" > "$WORK/token"
  curl -fsS -m 30 -o /dev/null -I -H "@$WORK/token" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "https://ghcr.io/v2/$IMAGE/manifests/$1" 2>/dev/null
}

follow() { # branch or commit
  argo patch application artlens --type merge -p "{\"spec\":{\"source\":{\"targetRevision\":\"$1\"}}}" >/dev/null
}

rollback() { # commit
  local commit=${1:-} start
  [[ $commit =~ ^[0-9a-f]{40}$ ]] || die "give a full commit; install.sh status lists the last ones"
  git fetch --quiet "$REPO" main
  git merge-base --is-ancestor "$commit" FETCH_HEAD 2>/dev/null || die "$commit is not a commit of main"
  git cat-file -e "$commit:infra/helm/artlens/Chart.yaml" 2>/dev/null || die "$commit is from before the chart existed"
  published "$commit" || die "$commit has no published image; nothing was changed"

  start=$SECONDS
  follow "$commit"
  # Argo CD still puts back manual changes, now to this commit. New commits wait for resume.
  k wait deployment/artlens-api --timeout="${WAIT}s" \
    --for="jsonpath={.spec.template.spec.containers[0].image}=ghcr.io/$IMAGE:$commit" >/dev/null \
    || die "Argo CD did not change the version in $WAIT s; see: install.sh status"
  k rollout status deployment/artlens-api --timeout="${WAIT}s" \
    || die "$commit does not start; the copy that ran before still answers. See: install.sh status"
  say "runs $commit after $((SECONDS - start)) seconds"
  say "new versions wait until you run: install.sh resume"
}

resume() {
  follow "$BRANCH"
  say "follows main again"
}

remove() {
  echo "This removes Argo CD. ArtLens in $NAMESPACE keeps running as it is."
  echo "Type 'remove argocd' to go on:"
  local answer; read -r answer || true
  [ "$answer" = "remove argocd" ] || die "not confirmed; nothing changed"
  local commit; commit=$(app '{.status.sync.revision}' 2>/dev/null || true)
  argo delete application artlens --ignore-not-found
  kubectl delete namespace argocd --ignore-not-found --timeout=300s
  k delete role,rolebinding argocd --ignore-not-found
  kubectl delete clusterrole,clusterrolebinding argocd-application-controller --ignore-not-found
  kubectl delete crd applications.argoproj.io applicationsets.argoproj.io appprojects.argoproj.io --ignore-not-found
  rm -rf -- "$HOME/.cache/artlens"
  say "removed. ArtLens still runs ${commit:-the same version}"
  say "bring this folder to that commit or a newer one, then run: infra/k3s/install.sh artlens"
}

case "${1:-}" in
  install) install ;;
  manifest) manifest ;;   # for the tests
  status) status ;;
  page) page ;;
  rollback) rollback "${2:-}" ;;
  resume) resume ;;
  remove) remove ;;
  *) die "usage: install.sh install | status | page | rollback <commit> | resume | remove" ;;
esac
