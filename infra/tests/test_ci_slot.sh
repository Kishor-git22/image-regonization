#!/usr/bin/env bash
# Table test for infra/ci-slot.sh. Run: bash infra/tests/test_ci_slot.sh
set -euo pipefail

script="$(cd "$(dirname "$0")/.." && pwd)/ci-slot.sh"
failures=0

expect() {
  local runner="$1" project="$2" pg="$3" valkey="$4" qdrant="$5"
  local want got
  want="COMPOSE_PROJECT_NAME=${project}
POSTGRES_PORT=${pg}
VALKEY_PORT=${valkey}
QDRANT_PORT=${qdrant}
QDRANT_URL=http://127.0.0.1:${qdrant}"
  got="$(bash "$script" "$runner")"
  if [ "$got" != "$want" ]; then
    echo "FAIL '${runner}': got:"; echo "$got"
    failures=$((failures + 1))
  fi
}

expect "artlens-mac"       artlens-ci-1 15433 16380 16333
expect "artlens-mac-2"     artlens-ci-2 15443 16390 16343
expect "artlens-mac-3"     artlens-ci-3 15453 16400 16353
expect "artlens-mac-9"     artlens-ci-9 15513 16460 16413
expect "artlens-mac-0"     artlens-ci-1 15433 16380 16333
expect "artlens-mac-1"     artlens-ci-1 15433 16380 16333
expect "artlens-mac-10"    artlens-ci-1 15433 16380 16333
expect ""                  artlens-ci-1 15433 16380 16333
expect "GitHub Actions 2"  artlens-ci-1 15433 16380 16333

# Slots 1-9 never share a port, and never use the Mac's own services' ports.
ports="$(for n in artlens-mac artlens-mac-{2..9}; do
  bash "$script" "$n" | grep -E '_PORT=' | cut -d= -f2
done)"
if [ -n "$(echo "$ports" | sort | uniq -d)" ]; then
  echo "FAIL: two slots share a port"; failures=$((failures + 1))
fi
if echo "$ports" | grep -qxE '5433|6380|6333'; then
  echo "FAIL: a slot uses the Mac's own service ports"; failures=$((failures + 1))
fi

if [ "$failures" -ne 0 ]; then
  echo "$failures ci-slot check(s) failed"; exit 1
fi
echo "ci-slot: all checks passed"
