#!/usr/bin/env bash
# Print the CI test services' compose project and ports for one runner.
# artlens-mac-2 .. artlens-mac-9 get their own slot; every other name
# (artlens-mac, GitHub's runners, anything unexpected) gets slot 1.
# The Mac's own services (5433, 6380, 6333) are never used.
set -euo pipefail

runner="${1:-}"
slot=1
case "$runner" in
  artlens-mac-[2-9]) slot="${runner##*-}" ;;
esac
step=$(( (slot - 1) * 10 ))

echo "COMPOSE_PROJECT_NAME=artlens-ci-${slot}"
echo "POSTGRES_PORT=$((15433 + step))"
echo "VALKEY_PORT=$((16380 + step))"
echo "QDRANT_PORT=$((16333 + step))"
echo "QDRANT_URL=http://127.0.0.1:$((16333 + step))"
