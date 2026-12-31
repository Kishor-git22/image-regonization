#!/usr/bin/env bash
# Tests a built API image (#533): non-root, a working health check, and nothing in it that belongs
# outside (settings, secrets, the model, catalogue pictures, keypoints).
# Run: bash infra/tests/test_api_image.sh <image>
set -euo pipefail

image="${1:?usage: test_api_image.sh <image>}"
name="artlens-image-test-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
inside() { docker run --rm --network none --entrypoint sh "$image" -c "$1"; }

[ "$(docker image inspect -f '{{.Config.User}}' "$image")" = "10001:10001" ] || fail "the image does not run as user 10001"
[ "$(inside 'id -u')" = "10001" ] || fail "a container runs as root"
health="$(docker image inspect -f '{{json .Config.Healthcheck}}' "$image")"
[[ "$health" == *"/status"* ]] || fail "no health check: $health"
! docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$image" | grep -qiE '^[^=]*(PASSWORD|SECRET|TOKEN|API_KEY|DSN)' \
  || fail "the image sets a secret in its environment"

# Files that the installed packages bring themselves are fine; the list is exact on purpose.
# Searched as root, so nothing hides in a folder the API's user cannot open.
found="$(docker run --rm --network none --user 0 --entrypoint sh "$image" -c "find / -xdev \( -path /proc -o -path /sys -o -path /etc/ssl -o -path /usr/share \) -prune -o -type f \
  \( -name '.env*' -o -name '*.onnx' -o -name '*.npz' -o -name '*.jpg' -o -name '*.jpeg' -o -name '*.png' \
     -o -name '*.pem' -o -name '*.key' -o -name '*.log' -o -name '*.sql.gz' \) -print 2>/dev/null" || true)"
unexpected="$(grep -vE '^/var/log/|/idlelib/Icons/|/onnxruntime/datasets/|/numpy/lib/tests/data/|/(certifi/cacert\.pem|grpc/_cython/_credentials/roots\.pem|artlens_ai/aic_caption\.png)$' <<< "$found" | sed '/^$/d' || true)"
[ -z "$unexpected" ] || fail "files that belong outside the image:"$'\n'"$unexpected"
[ -z "$(inside 'ls -A /data')" ] || fail "/data is not empty"
inside 'test ! -w /opt/artlens && test ! -e /usr/local/bin/uv' || fail "the API can change its own code, or uv is in the image"

! docker run --rm --network none "$image" >/dev/null 2>&1 || fail "it starts without any settings"

# Made-up settings and no databases: the API starts (it keeps its log in /data), says "degraded", and the health check sees it.
docker run -d --name "$name" --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /data:uid=10001,gid=10001 \
  -e POSTGRES_DB=none -e API_POSTGRES_PASSWORD=none -e VALKEY_PASSWORD=none -e VALKEY_API_PASSWORD=none \
  -e QDRANT_API_KEY=none "$image" >/dev/null
ask='import urllib.request, urllib.error
try: print(urllib.request.urlopen("http://127.0.0.1:8001/status", timeout=8).read().decode())
except urllib.error.HTTPError as error: print(error.code, error.read().decode())'
answer=""
for _ in $(seq 30); do
  answer="$(docker exec "$name" python -c "$ask" 2>/dev/null)" && break
  sleep 1
done
[ "$answer" = '503 {"status":"degraded"}' ] || { fail "unexpected /status without databases: '$answer'"; docker logs "$name" 2>&1 | tail -20; }
check="$(docker image inspect -f '{{index .Config.Healthcheck.Test 3}}' "$image")"
# It must fail because of that answer, not because of a wrong port or a mistake in the check itself.
if reason="$(docker exec "$name" python -c "$check" 2>&1)"; then
  fail "the health check passes although the databases are down"
elif [[ "$reason" != *"HTTP Error 503"* ]]; then
  fail "the health check does not reach the API: $(tail -1 <<< "$reason")"
fi

[ "$failures" -eq 0 ] || exit 1
echo "all API image checks passed ($(docker image inspect -f '{{.Size}}' "$image" | awk '{printf "%.0f MB", $1 / 1e6}'))"
