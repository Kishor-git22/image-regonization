#!/usr/bin/env bash
# Check the ArtLens chart (#534): it renders, Kubernetes accepts every part, and it keeps its promises
# (check_helm_chart.py). Needs Docker and uv. Run: bash infra/tests/test_helm_chart.sh
set -euo pipefail

cd "$(dirname "$0")/../.."
HELM=alpine/helm:4.3.3@sha256:7a67b35df96f2ebc295072d4748a82853224c8ea70eed5aaddc107482d0589ba
KUBECONFORM=ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e
VERSION=1.37.0
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
# The chart goes in and out through pipes, so this also works where Docker can't see this folder.
helm() { tar -cf - -C infra/helm artlens | docker run --rm -i --network none --entrypoint sh "$HELM" -c \
  'mkdir /tmp/c && tar -xf - -C /tmp/c && cd /tmp/c && exec helm "$@"' sh "$@"; }
needed=(--set-string "api.tag=$(printf 'a%.0s' {1..40})" --set-string "catalogue.path=/srv/data")

helm lint artlens --strict "${needed[@]}" > "$work/lint" 2>&1 || { cat "$work/lint"; fail "helm lint"; }
helm template artlens artlens -n artlens-test "${needed[@]}" > "$work/plain.yaml"
helm template artlens artlens -n artlens-test "${needed[@]}" --set 'api.allowNamespaces={edge}' --set api.allowWeb=true > "$work/open.yaml"
for file in plain open; do
  docker run --rm -i "$KUBECONFORM" -strict -kubernetes-version "$VERSION" < "$work/$file.yaml" || fail "$file: Kubernetes refuses it"
  uv run python infra/tests/check_helm_chart.py < "$work/$file.yaml" || fail "$file: see above"
done

# Anything new in the setup job makes a new job: Kubernetes refuses to change one.
job() { helm template artlens artlens "${needed[@]}" "$@" | grep -oE 'artlens-setup-[0-9a-f]{8}' | sort -u; }
first=$(job)
[ "$first" = "$(job --set api.replicas.max=3)" ] || fail "a change elsewhere makes a new setup job"
for change in api.user=1001 postgres.owner=other secretName=other; do
  [ "$first" != "$(job --set "$change")" ] || fail "$change does not make a new setup job"
done
# So does a changed start script for Valkey.
grep -qF "checksum/start: $(python3 -I -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' infra/helm/artlens/files/valkey-start.sh)" "$work/plain.yaml" \
  || fail "a changed start script does not start Valkey again"

# The checks themselves notice a mistake.
breaks() { # what, sed script
  sed -e "$2" "$work/plain.yaml" > "$work/broken.yaml"
  ! cmp -s "$work/plain.yaml" "$work/broken.yaml" || fail "the test for '$1' changes nothing"
  ! uv run python infra/tests/check_helm_chart.py < "$work/broken.yaml" > /dev/null || fail "not noticed: $1"
}
breaks "a port on the server" 's/type: ClusterIP/type: NodePort/'
breaks "admin rights" 's/runAsNonRoot: true/runAsNonRoot: false/'
breaks "a file system that can be changed" 's/readOnlyRootFilesystem: true/readOnlyRootFilesystem: false/'
breaks "setup reaches qdrant" '/name: artlens-qdrant$/,/^---/ s/component: api/component: setup/'

! helm template artlens artlens --set-string catalogue.path=/srv/data > /dev/null 2>&1 || fail "it renders without a commit"
! helm template artlens artlens --set-string api.tag=abc > /dev/null 2>&1 || fail "it renders without a data folder"

# Valkey's rules are the same as in docker-compose.yml.
rules() { grep -oE '(default|artlens_api) on >%s [^\\]*' "$1"; }
[ "$(rules infra/helm/artlens/files/valkey-start.sh)" = "$(rules infra/docker-compose.yml)" ] || fail "Valkey's rules differ"
# So are the images.
while read -r image; do
  grep -qF "image: $image" infra/helm/artlens/values.yaml || fail "the chart runs another version than $image"
done < <(grep -oE '(qdrant/qdrant|postgres|valkey/valkey):[^ ]+@sha256:[0-9a-f]+' infra/docker-compose.yml)

# install.sh checks that each folder of the catalogue is there.
folders=$(sed -n 's/^  folders: \[\(.*\)\]$/\1/p' infra/helm/artlens/values.yaml | tr -d ,)
grep -qF "for folder in $folders; do" infra/k3s/install.sh || fail "install.sh checks other folders than the chart mounts: $folders"

# The real Valkey with its start script, locked as in the cluster.
valkey=$(grep -oE 'valkey/valkey:[^ ]+' infra/helm/artlens/values.yaml)
start() { # the API's password, command...
  local password=$1; shift
  tar -cf - -C infra/helm/artlens/files valkey-start.sh | docker run --rm -i --network none --user 999:1000 --read-only --cap-drop ALL \
    --security-opt no-new-privileges --tmpfs /tmp --tmpfs /storage:uid=999,gid=1000 \
    -e VALKEY_PASSWORD="$(printf 'a%.0s' $(seq 32))" -e VALKEY_API_PASSWORD="$password" \
    --entrypoint sh "$valkey" -c "tar -xf - -C /tmp; $*" 2>&1
}
# shellcheck disable=SC2016 # the container's shell expands these
answer=$(start "$(printf 'b%.0s' $(seq 32))" '(sh /tmp/valkey-start.sh > /tmp/log &)
  for _ in $(seq 50); do REDISCLI_AUTH=$VALKEY_PASSWORD valkey-cli ping 2>/dev/null | grep -q PONG && break; sleep 0.1; done
  export REDISCLI_AUTH=$VALKEY_API_PASSWORD; valkey-cli --user artlens_api incr rate:x; valkey-cli --user artlens_api get rate:x
  valkey-cli --user artlens_api flushall; unset REDISCLI_AUTH; valkey-cli ping')
[[ "$answer" == *1*NOPERM*NOPERM*NOAUTH* ]] || fail "Valkey's users: $answer"
[[ "$(start 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb nopass' 'sh /tmp/valkey-start.sh')" == *"letters and digits only"* ]] || fail "an unsafe password starts Valkey"
[[ "$(start short 'sh /tmp/valkey-start.sh')" == *"at least 32"* ]] || fail "a short password starts Valkey"

[ "$failures" -eq 0 ] || exit 1
echo "all Helm chart checks passed"
