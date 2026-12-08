#!/usr/bin/env bash
# Test infra/instabox/deploy.sh and the systemd unit (#255), with gh, uv, systemctl and curl
# stubbed and a throwaway git repository standing in for the checkout and origin.
# Run: bash infra/tests/test_instabox.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
deploy="$here/instabox/deploy.sh"
unit="$here/instabox/artlens-api.service"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

git_quiet() { git -c user.name=t -c user.email=t@example.com "$@" >/dev/null 2>&1; }

# origin with two commits; the checkout starts on the first. Only the second passed CI.
setup() {
  rm -rf "$work/origin.git" "$work/seed" "$work/checkout" "$work/calls" "$work/curl_count" "$work/passed"
  git init -q --bare -b main "$work/origin.git"
  git_quiet clone "$work/origin.git" "$work/seed"
  (cd "$work/seed" && echo one > app.txt && git_quiet add . && git_quiet commit -m one && git_quiet push origin main)
  git_quiet clone "$work/origin.git" "$work/checkout"
  (cd "$work/seed" && echo two > app.txt && git_quiet commit -am two && git_quiet push origin main)
  git -C "$work/seed" rev-parse HEAD > "$work/passed"
  touch "$work/calls"
  echo '{"status":"ok"}' > "$work/status_body"
  echo 0 > "$work/degraded_first"
  echo 404 > "$work/health_code"
}
# One more commit on origin that has no CI result, like the KPI bot's.
push_unchecked() {
  (cd "$work/seed" && echo "$1" > app.txt && git_quiet commit -am "$1" && git_quiet push origin main)
}

# Stubs record each call; FAIL_ON makes the stub whose call matches it exit 1.
stub() { # name
  cat > "$work/$1" <<STUB
#!/usr/bin/env bash
echo "$1 \$*" >> "$work/calls"
if [ -n "\${FAIL_ON:-}" ] && [[ "$1 \$*" == *"\$FAIL_ON"* ]]; then exit 1; fi
STUB
  chmod +x "$work/$1"
}
stub uv
stub systemctl
# gh: a commit passed CI when its sha is listed in $work/passed. Logged apart from the steps.
cat > "$work/gh" <<STUB
#!/usr/bin/env bash
echo "gh \$*" >> "$work/gh_calls"
sha=\$(echo "\$2" | sed -E 's#.*/commits/([0-9a-f]+)/.*#\1#')
if grep -qx "\$sha" "$work/passed"; then echo 1; else echo 0; fi
STUB
chmod +x "$work/gh"
# curl: /status answers degraded for the first N calls (N in degraded_first), then status_body.
# A call with -w (the public /health check) prints the code in health_code.
cat > "$work/curl" <<STUB
#!/usr/bin/env bash
echo "curl \$*" >> "$work/calls"
case "\$*" in *"-w"*) cat "$work/health_code"; exit 0 ;; esac
n=\$(( \$(cat "$work/curl_count" 2>/dev/null || echo 0) + 1 )); echo \$n > "$work/curl_count"
if [ "\$n" -le "\$(cat "$work/degraded_first")" ]; then echo '{"status":"degraded"}'; else cat "$work/status_body"; fi
STUB
chmod +x "$work/curl"

run_deploy() {
  ARTLENS_DIR="$work/checkout" GIT=git GH="$work/gh" UV="$work/uv" SYSTEMCTL="$work/systemctl" \
    CURL="$work/curl" ATTEMPTS="${ATTEMPTS:-2}" WAIT_SECONDS=0 bash "$deploy" > "$work/out" 2>&1
}
head_text() { cat "$work/checkout/app.txt"; }
steps() { grep -v '^curl' "$work/calls" || true; }
status_checks() { grep -c '^curl .*/status' "$work/calls" || true; }

# 1. A good deploy moves to the commit that passed CI, runs every step in order and checks /status.
#    No tests run on the box.
setup
if run_deploy; then
  [ "$(head_text)" = "two" ] || fail "good deploy: not at the commit that passed CI"
  expected=$'uv sync --all-packages --locked\nuv run python -m artlens_ai.migrate\nsystemctl restart artlens-api'
  [ "$(steps)" = "$expected" ] || fail "good deploy: steps were $(cat "$work/calls")"
  grep -q '^curl .*http://127.0.0.1:8000/status' "$work/calls" || fail "good deploy: /status not checked"
  grep -q "pytest" "$work/calls" && fail "good deploy: ran tests on the box" || true
  grep -q "check_name=CI%20status" "$work/gh_calls" || fail "good deploy: CI result not looked up"
else
  fail "good deploy exited non-zero: $(cat "$work/out")"
fi

# 1b. The newest commit has no CI result (a KPI bot commit): deploy the newest one that passed.
setup
push_unchecked three
run_deploy || fail "unchecked newest: deploy failed: $(cat "$work/out")"
[ "$(head_text)" = "two" ] || fail "unchecked newest: deployed $(head_text), not the commit that passed CI"

# 1c. Nothing passed CI: stop before changing anything.
setup
: > "$work/passed"
run_deploy && fail "nothing passed: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "nothing passed: the checkout moved"
[ -z "$(steps)" ] || fail "nothing passed: steps ran: $(steps)"
grep -q "passed CI; nothing changed" "$work/out" || fail "nothing passed: no message"

# 1d. Already at the newest commit that passed: nothing restarts.
setup
git -C "$work/checkout" pull -q --ff-only
run_deploy || fail "up to date: exited non-zero: $(cat "$work/out")"
[ -z "$(steps)" ] || fail "up to date: steps ran: $(steps)"
grep -q "nothing to do" "$work/out" || fail "up to date: no message"

# 2. A failing migration: the old commit comes back and only the old code is restarted.
setup
FAIL_ON="uv run python -m artlens_ai.migrate" run_deploy && fail "failing step: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "failing step: not rolled back"
grep -q "rolling back" "$work/out" || fail "failing step: no rollback message"
[ "$(grep -c '^systemctl restart' "$work/calls")" = "1" ] || fail "failing step: restart count is not 1 (only the old code)"
[ "$(grep -c '^uv sync' "$work/calls")" = "2" ] || fail "failing step: dependencies not re-synced for the old code"
last_two=$(grep -E '^(uv sync|systemctl restart)' "$work/calls" | tail -2 | tr '\n' '|')
[ "$last_two" = "uv sync --all-packages --locked|systemctl restart artlens-api|" ] || fail "failing step: rollback order was $last_two"

# 3. An unhealthy API after restart: rolled back and restarted on the old commit. Each health
#    check tries exactly ATTEMPTS times: once for the new code, once after the rollback.
setup
echo '{"status":"degraded"}' > "$work/status_body"
ATTEMPTS=3 run_deploy && fail "unhealthy: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "unhealthy: not rolled back"
[ "$(grep -c '^systemctl restart artlens-api' "$work/calls")" = "2" ] || fail "unhealthy: old code not restarted"
[ "$(status_checks)" = "6" ] || fail "unhealthy: /status tried $(status_checks) times, not 2 x 3"
grep -q "still unhealthy" "$work/out" || fail "unhealthy: did not say the rollback is unhealthy too"

# 3a. Slow to start: degraded twice, then ok. The retry waits for it and the deploy succeeds.
setup
echo 2 > "$work/degraded_first"
ATTEMPTS=5 run_deploy || fail "slow start: deploy failed: $(cat "$work/out")"
[ "$(status_checks)" = "3" ] || fail "slow start: /status tried $(status_checks) times, not 3"
grep -q "healthy after 3 attempt(s)" "$work/out" || fail "slow start: wrong attempt count"
grep -q "rolling back" "$work/out" && fail "slow start: rolled back" || true

# 3b. A rollback step that fails still restarts the old code and says so.
setup
cat > "$work/uv" <<STUB
#!/usr/bin/env bash
echo "uv \$*" >> "$work/calls"
case "\$*" in "run python"*) exit 1 ;; "sync"*) [ -f "$work/synced" ] && exit 1; touch "$work/synced" ;; esac
STUB
rm -f "$work/synced"
run_deploy && fail "failing rollback step: deploy succeeded" || true
grep -q "^systemctl restart artlens-api" "$work/calls" || fail "failing rollback step: old code not restarted"
grep -q "rollback: uv sync failed" "$work/out" || fail "failing rollback step: the failure was not reported"
stub uv

# 3c. A fetch that fails changes nothing and restarts nothing.
setup
git -C "$work/checkout" remote set-url origin "$work/missing.git"
run_deploy && fail "fetch failure: deploy succeeded" || true
[ ! -s "$work/calls" ] || fail "fetch failure: steps ran: $(cat "$work/calls")"
grep -q "nothing changed" "$work/out" || fail "fetch failure: no message"
grep -q "rolling back" "$work/out" && fail "fetch failure: claimed a rollback" || true

# 3d. A checkout that diverged from origin (a local commit): the merge refuses, nothing changes.
setup
(cd "$work/checkout" && echo local > other.txt && git_quiet add . && git_quiet commit -m local)
before=$(git -C "$work/checkout" rev-parse HEAD)
run_deploy && fail "diverged: deploy succeeded" || true
[ ! -s "$work/calls" ] || fail "diverged: steps ran: $(cat "$work/calls")"
[ "$(git -C "$work/checkout" rev-parse HEAD)" = "$before" ] || fail "diverged: HEAD moved"
grep -q "nothing changed" "$work/out" || fail "diverged: no message"
grep -q "rolling back" "$work/out" && fail "diverged: claimed a rollback" || true

# 4. Local changes in the checkout: refuse before touching anything.
setup
echo edited > "$work/checkout/app.txt"
run_deploy && fail "local changes: deploy succeeded" || true
[ ! -s "$work/calls" ] || fail "local changes: steps ran anyway"
[ "$(head_text)" = "edited" ] || fail "local changes: the edit was lost"

# 4b. With PUBLIC_URL set, a public /health that isn't 404 fails the deploy loudly.
setup
echo 200 > "$work/health_code"
PUBLIC_URL=https://box.example run_deploy && fail "public health: deploy succeeded" || true
grep -q "https://box.example/health answered 200, not 404" "$work/out" || fail "public health: no warning"
grep -q "instabox port unpublish artlens 8000" "$work/out" || fail "public health: no way out given"
setup
PUBLIC_URL=https://box.example run_deploy || fail "hidden health: deploy failed: $(cat "$work/out")"
grep -q '^curl .*https://box.example/health' "$work/calls" || fail "hidden health: not checked"

# 5. The unit: placeholders for the install, hardening on, no secrets.
for key in NoNewPrivileges=yes ProtectSystem=strict "ReadWritePaths=@DIR@/data" PrivateTmp=yes "CapabilityBoundingSet=" "User=@USER@" "--host @HOST@"; do
  grep -qF -- "$key" "$unit" || fail "unit: missing $key"
done
grep -qiE "password|secret=|api_key|token" "$unit" && fail "unit: looks like it holds a secret" || true
grep -qE "^User=root" "$unit" && fail "unit: runs as root" || true

if [ "$failures" -gt 0 ]; then
  echo "instabox: $failures failure(s)"
  exit 1
fi
echo "instabox: all checks passed"
