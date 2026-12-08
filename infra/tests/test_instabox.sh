#!/usr/bin/env bash
# Test infra/instabox/deploy.sh and the systemd unit (#255), with uv, systemctl and curl stubbed
# and a throwaway git repository standing in for the checkout and origin.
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

# origin with two commits; the checkout starts on the first.
setup() {
  rm -rf "$work/origin.git" "$work/checkout" "$work/calls"
  git init -q --bare -b main "$work/origin.git"
  git_quiet clone "$work/origin.git" "$work/seed"
  (cd "$work/seed" && echo one > app.txt && git_quiet add . && git_quiet commit -m one && git_quiet push origin main)
  git_quiet clone "$work/origin.git" "$work/checkout"
  (cd "$work/seed" && echo two > app.txt && git_quiet commit -am two && git_quiet push origin main)
  rm -rf "$work/seed"
  touch "$work/calls"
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
cat > "$work/curl" <<STUB
#!/usr/bin/env bash
echo "curl \$*" >> "$work/calls"
cat "$work/status_body"
STUB
chmod +x "$work/curl"

run_deploy() {
  ARTLENS_DIR="$work/checkout" GIT=git UV="$work/uv" SYSTEMCTL="$work/systemctl" CURL="$work/curl" \
    ATTEMPTS=2 WAIT_SECONDS=0 bash "$deploy" > "$work/out" 2>&1
}
head_text() { cat "$work/checkout/app.txt"; }

# 1. A good deploy moves to origin/main, runs every step in order and checks /status.
setup
echo '{"status":"ok"}' > "$work/status_body"
if run_deploy; then
  [ "$(head_text)" = "two" ] || fail "good deploy: not at origin/main"
  expected=$'uv sync --all-packages --locked\nuv run python -m artlens_ai.migrate\nuv run pytest -q\nsystemctl restart artlens-api'
  [ "$(grep -v '^curl' "$work/calls")" = "$expected" ] || fail "good deploy: steps were $(cat "$work/calls")"
  grep -q '^curl .*http://127.0.0.1:8000/status' "$work/calls" || fail "good deploy: /status not checked"
else
  fail "good deploy exited non-zero: $(cat "$work/out")"
fi

# 2. Failing tests: nothing is restarted into the new code; the old commit comes back.
setup
FAIL_ON="uv run pytest" run_deploy && fail "failing tests: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "failing tests: not rolled back"
grep -q "rolling back" "$work/out" || fail "failing tests: no rollback message"
[ "$(grep -c '^systemctl restart' "$work/calls")" = "1" ] || fail "failing tests: restart count is not 1 (only the old code)"
[ "$(grep -c '^uv sync' "$work/calls")" = "2" ] || fail "failing tests: dependencies not re-synced for the old code"
last_two=$(grep -E '^(uv sync|systemctl restart)' "$work/calls" | tail -2 | tr '\n' '|')
[ "$last_two" = "uv sync --all-packages --locked|systemctl restart artlens-api|" ] || fail "failing tests: rollback order was $last_two"

# 3. An unhealthy API after restart: rolled back and restarted on the old commit.
setup
echo '{"status":"degraded"}' > "$work/status_body"
run_deploy && fail "unhealthy: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "unhealthy: not rolled back"
[ "$(grep -c '^systemctl restart artlens-api' "$work/calls")" = "2" ] || fail "unhealthy: old code not restarted"
grep -q "still unhealthy" "$work/out" || fail "unhealthy: did not say the rollback is unhealthy too"

# 3b. A rollback step that fails still restarts the old code and says so.
setup
FAIL_ON="uv run pytest" run_deploy || true
setup
cat > "$work/uv" <<STUB
#!/usr/bin/env bash
echo "uv \$*" >> "$work/calls"
case "\$*" in "run pytest"*) exit 1 ;; "sync"*) [ -f "$work/synced" ] && exit 1; touch "$work/synced" ;; esac
STUB
rm -f "$work/synced"
echo '{"status":"ok"}' > "$work/status_body"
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

# 4. Local changes in the checkout: refuse before touching anything.
setup
echo edited > "$work/checkout/app.txt"
run_deploy && fail "local changes: deploy succeeded" || true
[ ! -s "$work/calls" ] || fail "local changes: steps ran anyway"
[ "$(head_text)" = "edited" ] || fail "local changes: the edit was lost"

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
