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

# 3aa. A standby (#711) is asked itself, not through Caddy, which passes on to our own server. A copy that is
#      too old doesn't stop the update that the next copy may need; a service that is down still does.
too_old='{"status":"degraded","copy":"missing or too old"}'
for line in STANDBY=true 'STANDBY="true"'; do
  setup; echo "$line" > "$work/checkout/.env"; echo "$too_old" > "$work/status_body"
  run_deploy || fail "standby, old copy: deploy failed: $(cat "$work/out")"
  [ "$(head_text)" = "two" ] || fail "standby, old copy: rolled back"
  grep -q "no scans until the next copy" "$work/out" || fail "standby, old copy: silent about it"
  grep -q '^curl .*http://127.0.0.1:8001/status' "$work/calls" || fail "standby: asked $(grep '^curl' "$work/calls")"
done
setup; echo "STANDBY=true" > "$work/checkout/.env"; echo '{"status":"degraded"}' > "$work/status_body"
run_deploy && fail "standby, a service down: deploy succeeded" || true
[ "$(head_text)" = "one" ] || fail "standby, a service down: not rolled back"
for line in STANDBY=false "#STANDBY=true" STANDBY=; do
  setup; echo "$line" > "$work/checkout/.env"; echo "$too_old" > "$work/status_body"
  run_deploy && fail "'$line', no copy: deploy succeeded" || true
  grep -q '^curl .*http://127.0.0.1:8000/status' "$work/calls" || fail "'$line': asked another address"
done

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
for key in NoNewPrivileges=yes ProtectSystem=strict "ReadWritePaths=@DIR@/data" PrivateTmp=yes "CapabilityBoundingSet=" "User=@USER@" \
  "--host 127.0.0.1 --port 8001" "--forwarded-allow-ips 127.0.0.1" "--workers 1"; do
  grep -qF -- "$key" "$unit" || fail "unit: missing $key"
done
# Behind Caddy (#163): the API is never reachable from outside, and never trusts everyone.
grep -q "^ExecStart=.*--host 0\.0\.0\.0" "$unit" && fail "unit: API listens beyond loopback" || true
grep -q "@HOST@" "$unit" && fail "unit: listen address still a placeholder" || true
grep "^ExecStart=" "$unit" | grep -qE -- "--forwarded-allow-ips[ =]['\"]?\*" && fail "unit: trusts X-Forwarded-For from anyone" || true

# 6. The Caddyfile (#163): the one way in, body cap, headers, the caller's address replaced.
caddy="$here/instabox/Caddyfile"
for key in "http://:8000 {" "bind @HOST@" "trusted_proxies static @TRUSTED@" "trusted_proxies_strict" \
  "max_size 81MiB" "> 84934656" 'Strict-Transport-Security "max-age=31536000"' 'X-Content-Type-Options "nosniff"' \
  "-Server" "reverse_proxy 127.0.0.1:8001 {" "header_up X-Forwarded-For {client_ip}" "header_up -Forwarded" \
  "header_up -X-Real-IP" "handle_errors 413 {" "admin off" "log default {"; do
  grep -qF -- "$key" "$caddy" || fail "caddy: missing $key"
done
# Every error answer, not only the API's, carries HSTS: one per handle_errors block plus the site's.
[ "$(grep -c 'Strict-Transport-Security' "$caddy")" -ge 3 ] || fail "caddy: an error answer lacks HSTS"
grep -qE "trusted_proxies static .*(127\.|0\.0\.0\.0/0|private_ranges)" "$caddy" && fail "caddy: trusts loopback or everyone" || true
grep -q "header_up +X-Forwarded-For" "$caddy" && fail "caddy: appends to the caller's X-Forwarded-For" || true
# The runbook's TRUSTED check (docs/instabox.md step 8), run as written against good and bad ranges.
check="$work/trusted_check.py"
sed -n "/<<'TRUSTED_CHECK'/,/^TRUSTED_CHECK$/p" "$here/../docs/instabox.md" | sed '1d;$d' > "$check"
[ -s "$check" ] || fail "trusted: check not found in the runbook"
for good in "" "10.0.0.1" "10.0.0.0/8" "10.0.0.0/8 172.16.0.0/12" "192.168.1.0/24" "fd00::/32"; do
  python3 "$check" "$good" 2>/dev/null || fail "trusted: refused $good"
done
for bad in "10.0.0.0/0" "0.0.0.0/0" "0::/0" "64.0.0.0/2" "127.0.0.0/8" "::1/128" "::ffff:127.0.0.1/128" \
  "::ffff:7f00:1/128" "8.8.8.0/24" "10.0.0.1/8" "10.0.0.0/8;rm" "fc00::/7" "0.0.0.0/32"; do
  python3 "$check" "$bad" 2>/dev/null && fail "trusted: accepted $bad"
done

# The runbook's way back without Caddy (docs/instabox.md "If Caddy misbehaves") must match the unit,
# or its sed silently changes nothing and the API stays on 8001 with nobody in front.
runbook="$here/../docs/instabox.md"
grep -q "^### If Caddy misbehaves" "$runbook" || fail "recovery: section missing"
pattern=$(sed -n 's/.*sudo sed -i "s#\([^#]*\)#.*/\1/p' "$runbook")
[ -n "$pattern" ] || fail "recovery: sed not found"
grep -qF -- "$pattern" "$unit" || fail "recovery: sed doesn't match the unit's ExecStart"
grep -q "systemctl disable --now caddy" "$runbook" || fail "recovery: caddy not stopped"
grep -q -- "--port 8000 --no-proxy-headers" "$runbook" || fail "recovery: forwarded headers still trusted without Caddy"

# The install as run on the box (11 Dec): no Debian-11-only packages, and the API is restarted
# before Caddy, or the old API keeps port 8000 and Caddy fails to start.
grep -q "debian-keyring" "$runbook" && fail "install: debian-keyring is not on Debian 13" || true
grep -q "sudo apt-get update" "$runbook" || fail "install: package lists not refreshed"
api_line=$(grep -n "sudo systemctl restart artlens-api" "$runbook" | head -1 | cut -d: -f1)
caddy_line=$(grep -n "sudo systemctl restart caddy" "$runbook" | head -1 | cut -d: -f1)
[ -n "$api_line" ] || fail "install: API not restarted onto port 8001"
[ -n "$caddy_line" ] && [ "${api_line:-0}" -lt "$caddy_line" ] || fail "install: Caddy restarted before the API moved"

# The 81 MiB in bytes, and above the API's own largest body (10 photos of 8 MiB + 256 KiB).
[ $((81 * 1024 * 1024)) -eq 84934656 ] || fail "caddy: size in bytes doesn't match 81 MiB"
[ 84934656 -gt $((10 * 8 * 1024 * 1024 + 256 * 1024)) ] || fail "caddy: cap below the API's batch limit"
grep -qiE "password|secret=|api_key|token" "$unit" && fail "unit: looks like it holds a secret" || true
grep -qE "^User=root" "$unit" && fail "unit: runs as root" || true

if [ "$failures" -gt 0 ]; then
  echo "instabox: $failures failure(s)"
  exit 1
fi
echo "instabox: all checks passed"
