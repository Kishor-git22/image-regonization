#!/usr/bin/env bash
# Manual deploy on the InstaBox machine (#255), the same steps as .github/workflows/deploy.yml:
# update to origin/main, install, migrate, test against the live services, restart the API and
# check /status. If any step fails, go back to the commit that was running and restart it.
#
# Run on the machine, from anywhere:  bash infra/instabox/deploy.sh
# Migrations are not undone by a rollback; write them so the previous code still runs on them.
set -euo pipefail

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
GIT=${GIT:-git}
UV=${UV:-uv}
SYSTEMCTL=${SYSTEMCTL:-sudo systemctl}
CURL=${CURL:-curl}
SERVICE=${SERVICE:-artlens-api}
STATUS_URL=${STATUS_URL:-http://127.0.0.1:8000/status}
ATTEMPTS=${ATTEMPTS:-20}
WAIT_SECONDS=${WAIT_SECONDS:-3}

if [ -n "$($GIT status --porcelain --untracked-files=no)" ]; then
  echo "deploy: the checkout has local changes; commit or remove them first" >&2
  exit 1
fi

previous=$($GIT rev-parse HEAD)

healthy() {
  for attempt in $(seq 1 "$ATTEMPTS"); do
    if $CURL -fsS --max-time 5 "$STATUS_URL" | grep -q '"status":"ok"'; then
      echo "deploy: healthy after $attempt attempt(s)"
      return 0
    fi
    sleep "$WAIT_SECONDS"
  done
  return 1
}

rollback() {
  # Every step is tried even if one fails, so the old code is always restarted.
  trap - ERR
  set +e
  echo "deploy: failed, rolling back to $previous" >&2
  $GIT reset --hard "$previous" || echo "deploy: rollback: git reset failed" >&2
  $UV sync --all-packages --locked || echo "deploy: rollback: uv sync failed" >&2
  $SYSTEMCTL restart "$SERVICE" || echo "deploy: rollback: restart failed" >&2
  if healthy; then
    echo "deploy: rolled back to $previous and healthy" >&2
  else
    echo "deploy: rolled back to $previous but the API is still unhealthy; check: journalctl -u $SERVICE" >&2
  fi
  exit 1
}
# Nothing has changed until the merge, so a failed fetch or merge just stops, leaving the
# running API alone.
if ! $GIT fetch origin main || ! $GIT merge --ff-only origin/main; then
  echo "deploy: could not update to origin/main; nothing changed" >&2
  exit 1
fi

trap rollback ERR
$UV sync --all-packages --locked
$UV run python -m artlens_ai.migrate
ARTLENS_INTEGRATION=1 $UV run pytest -q
$SYSTEMCTL restart "$SERVICE"
healthy || false

trap - ERR
echo "deploy: now at $($GIT rev-parse --short HEAD) (was ${previous:0:7})"
