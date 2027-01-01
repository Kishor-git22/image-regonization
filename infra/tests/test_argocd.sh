#!/usr/bin/env bash
# Check the Argo CD setup (#535): the real manifests are small and limited (check_argocd.py), Kubernetes
# accepts them, and install.sh does what it says. The cluster is a stand-in. Needs Docker, kubectl, uv
# and the internet (Argo CD's own manifest). Run: bash infra/tests/test_argocd.sh
# shellcheck disable=SC2015 # "a && b || fail" is meant: fail when a or b is not true
set -euo pipefail

cd "$(dirname "$0")/../.."
CHART=${CHART:-infra/helm/artlens}
KUBECONFORM=ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
install=$PWD/infra/argocd/install.sh

# 1. What the cluster would get.
bash "$install" manifest > "$work/argocd.yaml"
sed -e 's#SERVER_DATA#/srv/data#' -e 's#SERVER_USER#1000#' -e 's#SERVER_GROUP#1000#' infra/argocd/application.yaml > "$work/app.yaml"
check() { uv run python infra/tests/check_argocd.py "$1" "$2" "$3" "$CHART"; }
check "$work/argocd.yaml" "$work/app.yaml" infra/argocd/project.yaml || fail "see above"
# kubeconform has no definition of Argo CD's own kinds; check_argocd.py checks those.
{ cat "$work/argocd.yaml"; echo "---"; cat infra/argocd/project.yaml; } | docker run --rm -i "$KUBECONFORM" -strict \
  -kubernetes-version 1.37.0 -skip CustomResourceDefinition,AppProject || fail "Kubernetes refuses a part"

# The checks themselves notice a mistake.
breaks() { # what, file, sed script
  cp "$work/argocd.yaml" "$work/1"; cp "$work/app.yaml" "$work/2"; cp infra/argocd/project.yaml "$work/3"
  sed -e "$3" "$work/$2" > "$work/broken"
  ! cmp -s "$work/$2" "$work/broken" || fail "the test for '$1' changes nothing"
  mv "$work/broken" "$work/$2"
  ! check "$work/1" "$work/2" "$work/3" > "$work/said" 2>&1 || fail "not noticed: $1"
  ! grep -q Traceback "$work/said" || fail "the check breaks on: $1"
}
breaks "an image without a digest" 1 's/@sha256:[0-9a-f]*//'
breaks "admin rights" 1 's/^  - persistentvolumes$/  - "*"/'
breaks "the databases' disks can be changed" 1 's/^  - artlens-test-artlens-catalogue$/  - postgres/'
breaks "no memory limit" 1 's/memory: 768Mi/pids: 9/'
breaks "main instead of deploy/test" 2 's#deploy/test$#main#'
breaks "a misspelled setting" 2 's/refresh:/refreshh:/'
breaks "manual changes stay" 2 's/selfHeal: true/selfHeal: false/'
breaks "a kind the project does not allow" 3 '/kind: Job}/d'
breaks "a kind Kubernetes does not allow" 3 '/resources: \[jobs\]/d'

# 2. install.sh, with a stand-in for everything outside it. The stand-ins write down what they are asked.
mkdir -p "$work/bin" "$work/data/images" "$work/home"
cat > "$work/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "kubectl $*" >> "$LOG"
case "$*" in
  *"get secret"*) [ -z "${NO_ARTLENS:-}" ] ;;
  *"get application artlens"*targetRevision*) printf '%s' "${FOLLOWS:-}" ;;
  *"get application artlens"*sync.revision*) echo running-commit ;;
  *"get service"*) echo "argocd-redis ${SERVICE_TYPE:-ClusterIP}" ;;
  *" wait deployment/"*) [ -z "${STUCK:-}" ] ;;
  *"application.yaml"*) cat "${@: -1}" > "$LOG.app" ;;
esac
STUB
cat > "$work/bin/git" <<'STUB'
#!/usr/bin/env bash
echo "git $*" >> "$LOG"
case "$1" in
  ls-remote) [ -n "${NO_BRANCH:-}" ] || echo "abc refs/heads/deploy/test" ;;
  merge-base) [ -z "${NOT_ON_MAIN:-}" ] ;;
esac
STUB
cat > "$work/bin/curl" <<'STUB'
#!/usr/bin/env bash
echo "curl $*" >> "$LOG"
case "$*" in
  *ghcr.io/token*) echo '{"token":"t"}' ;;
  *manifests/core-install*|*argocd-linux*) while [ "$1" != -o ]; do shift; done; echo changed > "$2" ;;
  *) [ -z "${NO_IMAGE:-}" ] ;;
esac
STUB
# GNU stat, as on the server.
printf '#!/usr/bin/env bash\necho 1234\n' > "$work/bin/stat"
chmod +x "$work/bin"/*
commit=0123456789abcdef0123456789abcdef01234567
run() { # settings..., -- command...
  local settings=()
  while [ "$1" != -- ]; do settings+=("$1"); shift; done; shift
  : > "$work/log"; rm -f "$work/log.app"
  env PATH="$work/bin:$PATH" LOG="$work/log" HOME="$work/home" KUBECONFIG=/nonexistent ARTLENS_DATA="$work/data" \
    WAIT=1 ${settings[@]+"${settings[@]}"} bash "$install" "$@" > "$work/out" 2>&1
}
asked() { grep -qF -- "$1" "$work/log"; }
says() { grep -qF -- "$1" "$work/out"; }

# A download that is not the checked file stops everything.
! run -- install && says "not the file we checked" && ! asked "kubectl apply" || fail "install accepts a changed download"
! run -- page && says "not the file we checked" || fail "page accepts a changed download"
! run NO_BRANCH=1 -- install && says "does not exist yet" || fail "install without the branch"
! run NO_ARTLENS=1 -- install && says "run first" || fail "install before ArtLens"

# With the checksum check out of the way, the whole install.
printf '#!/usr/bin/env bash\ncat >/dev/null\n' > "$work/bin/sha256sum"; chmod +x "$work/bin/sha256sum"
run -- install || { cat "$work/out"; fail "install"; }
asked "enforce=restricted" || fail "pods with admin rights are not refused"
grep -qF "value: \"$work/data\"" "$work/log.app" && grep -qF 'value: "1234"' "$work/log.app" && ! grep -q "SERVER_[A-Z]*\"" "$work/log.app" \
  || fail "the server's values are not filled in"
grep -q 'targetRevision: deploy/test$' "$work/log.app" || fail "install does not follow main"
run FOLLOWS="$commit" -- install && grep -q "targetRevision: $commit\$" "$work/log.app" && says "install.sh resume" || fail "install undoes a rollback"
! run ARTLENS_DATA="$work/data/../data#x" -- install || fail "a path that could change the file is accepted"

run -- rollback "$commit" || { cat "$work/out"; fail "rollback"; }
asked "\"targetRevision\":\"$commit\"" && asked "rollout status deployment/artlens-api" || fail "rollback does not change the version"
grep -qE "runs $commit after [0-9]+ seconds" "$work/out" || fail "rollback does not say how long it took"
for reason in NO_IMAGE=1 NOT_ON_MAIN=1; do
  ! run "$reason" -- rollback "$commit" && ! asked "patch" || fail "rollback with $reason"
done
! run -- rollback main && ! asked "patch" || fail "rollback to something that is not a commit"
! run STUCK=1 -- rollback "$commit" && says "did not change" || fail "a rollback that hangs looks fine"
run -- resume && asked '"targetRevision":"deploy/test"' || fail "resume"

run -- status || fail "status"
! run SERVICE_TYPE=NodePort -- status && says "WRONG" || fail "status does not see an open port"
! run -- remove < /dev/null && ! asked "delete" || fail "remove does not ask first"
run -- remove <<< "remove argocd" && asked "delete namespace argocd" && ! asked "delete namespace artlens-test" && says "still runs running-commit" || fail "remove"
mkdir -p "$work/home"

# The page answers this server only.
cli="$work/home/.cache/artlens"; mkdir -p "$cli"
version=$(sed -n 's/^ARGOCD_VERSION=//p' "$install")
# shellcheck disable=SC2016 # the stand-in expands these
printf '#!/usr/bin/env bash\necho "argocd $*" >> "$LOG"\n' > "$cli/argocd-$version"; chmod +x "$cli/argocd-$version"
run -- page && asked "admin dashboard --namespace argocd --address 127.0.0.1 --port" || fail "the page is open to the network"
grep -q "newTag: $version$" infra/argocd/kustomization.yaml || fail "install.sh and kustomization.yaml name different versions"

[ "$failures" -eq 0 ] || exit 1
echo "all Argo CD checks passed"
