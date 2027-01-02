#!/usr/bin/env bash
# Manual deploy on the InstaBox machine (#255): move to the newest origin/main commit that passed
# CI, install, migrate, restart the API and check /status. If any step after the move fails, go
# back to the commit that was running and restart it.
#
# Only commits whose "CI status" check passed are deployed, so code nobody reviewed never runs
# here. The tests are not run on the box: CI already ran them, and they'd run against live data.
#
# Run on the machine, from anywhere:  bash infra/instabox/deploy.sh
# Optional: PUBLIC_URL=https://8000-<id>.<domain> also checks the world still gets 404 on /health.
# Migrations are not undone by a rollback; write them so the previous code still runs on them.
# On InstaBox as a standby (STANDBY=true in .env, #711) port 8000 leads to our own server, so the API itself
# is asked. One whose copy is missing or too old counts as healthy: the next copy may need this very version.
set -euo pipefail

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
GIT=${GIT:-git}
GH=${GH:-gh}
UV=${UV:-uv}
SYSTEMCTL=${SYSTEMCTL:-sudo systemctl}
CURL=${CURL:-curl}
REPO=${REPO:-Kishor-git22/image-regonization}
SERVICE=${SERVICE:-artlens-api}
STANDBY=no
if grep -qE '^STANDBY=["'\'']?true["'\'']?$' .env 2>/dev/null; then STANDBY=yes; fi
if [ "$STANDBY" = yes ]; then STATUS_URL=${STATUS_URL:-http://127.0.0.1:8001/status}; fi
STATUS_URL=${STATUS_URL:-http://127.0.0.1:8000/status}
PUBLIC_URL=${PUBLIC_URL:-}
ATTEMPTS=${ATTEMPTS:-20}
WAIT_SECONDS=${WAIT_SECONDS:-3}
LOOKBACK=${LOOKBACK:-20}

if [ -n "$($GIT status --porcelain --untracked-files=no)" ]; then
  echo "deploy: the checkout has local changes; commit or remove them first" >&2
  exit 1
fi

previous=$($GIT rev-parse HEAD)

healthy() {
  local body
  for attempt in $(seq 1 "$ATTEMPTS"); do
    # Without -f: what a standby says about its copy comes with a 503.
    body=$($CURL -sS --max-time 5 "$STATUS_URL") || body=""
    if [[ $body == *'"status":"ok"'* ]]; then
      echo "deploy: healthy after $attempt attempt(s)"
      return 0
    fi
    if [ "$STANDBY" = yes ] && [[ $body == *'"copy":"missing or too old"'* ]]; then
      echo "deploy: healthy after $attempt attempt(s), but it answers no scans until the next copy: sudo systemctl start artlens-backup@copy"
      return 0
    fi
    sleep "$WAIT_SECONDS"
  done
  return 1
}

# The /health details must never reach the internet. Checked on every deploy, not only once.
health_hidden() {
  [ -z "$PUBLIC_URL" ] && return 0
  local code
  code=$($CURL -s -o /dev/null -w '%{http_code}' --max-time 10 "$PUBLIC_URL/health" || true)
  if [ "$code" != "404" ]; then
    echo "deploy: $PUBLIC_URL/health answered $code, not 404: the service details may be public." >&2
    echo "deploy: unpublish port 8000 now (Mac: instabox port unpublish artlens 8000); see docs/instabox.md step 7" >&2
    return 1
  fi
}

ci_passed() { # sha
  local passed
  passed=$($GH api "repos/$REPO/commits/$1/check-runs?check_name=CI%20status" \
    --jq '[.check_runs[] | select(.conclusion == "success")] | length') || return 1
  [ "${passed:-0}" -gt 0 ] 2>/dev/null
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

# Nothing has changed until the merge, so a failed fetch, lookup or merge just stops, leaving
# the running API alone.
if ! $GIT fetch origin main; then
  echo "deploy: could not fetch origin/main; nothing changed" >&2
  exit 1
fi
target=""
for sha in $($GIT rev-list --max-count="$LOOKBACK" origin/main); do
  if ci_passed "$sha"; then
    target=$sha
    break
  fi
done
if [ -z "$target" ]; then
  echo "deploy: no commit in the last $LOOKBACK on origin/main passed CI; nothing changed" >&2
  exit 1
fi
if [ "$target" = "$previous" ]; then
  echo "deploy: already at ${target:0:7}, the newest commit that passed CI; nothing to do"
  health_hidden
  exit 0
fi
if ! $GIT merge --ff-only "$target"; then
  echo "deploy: could not move to ${target:0:7} (has the checkout diverged?); nothing changed" >&2
  exit 1
fi

trap rollback ERR
$UV sync --all-packages --locked
$UV run python -m artlens_ai.migrate
$SYSTEMCTL restart "$SERVICE"
healthy || false

trap - ERR
echo "deploy: now at ${target:0:7}, which passed CI (was ${previous:0:7})"
health_hidden
