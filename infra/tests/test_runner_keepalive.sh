#!/usr/bin/env bash
# Test infra/runner-keepalive.sh on copies of runner plists, with launchctl stubbed.
# Run: bash infra/tests/test_runner_keepalive.sh   (needs macOS's PlistBuddy; skipped elsewhere)
set -euo pipefail

if [ ! -x /usr/libexec/PlistBuddy ]; then
  echo "runner-keepalive: skipped (no PlistBuddy on this machine)"
  exit 0
fi

script="$(cd "$(dirname "$0")/.." && pwd)/runner-keepalive.sh"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

runner_plist() { # path label
  cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>$2</string>
    <key>RunAtLoad</key>
    <true/>
    <key>WorkingDirectory</key>
    <string>/tmp/runner</string>
  </dict>
</plist>
PLIST
}

agents="$work/agents"
mkdir -p "$agents"
for name in artlens-mac artlens-mac-2; do
  runner_plist "$agents/actions.runner.Owner-repo.$name.plist" "actions.runner.Owner-repo.$name"
done
runner_plist "$agents/com.example.other.plist" "com.example.other"
cp "$agents/com.example.other.plist" "$work/other.before"

calls="$work/launchctl-calls"
loaded="$work/loaded" # labels the stub treats as loaded
touch "$loaded"
cat > "$work/launchctl" <<STUB
#!/usr/bin/env bash
echo "\$*" >> "$calls"
case "\$1" in
  list) grep -qx "\$2" "$loaded" ;;
  load) basename "\$2" .plist >> "$loaded" ;;
esac
STUB
chmod +x "$work/launchctl"

get() { /usr/libexec/PlistBuddy -c "Print :$2" "$1"; }

LAUNCHCTL="$work/launchctl" bash "$script" "$agents" > "$work/first.out"
for name in artlens-mac artlens-mac-2; do
  plist="$agents/actions.runner.Owner-repo.$name.plist"
  [ "$(get "$plist" KeepAlive)" = "true" ] || fail "$name: KeepAlive not set"
  [ "$(get "$plist" ThrottleInterval)" = "30" ] || fail "$name: ThrottleInterval not 30"
  [ "$(get "$plist" RunAtLoad)" = "true" ] || fail "$name: RunAtLoad changed"
  [ "$(get "$plist" WorkingDirectory)" = "/tmp/runner" ] || fail "$name: WorkingDirectory changed"
done
[ "$(grep -c '^load ' "$calls")" -eq 2 ] || fail "expected both runners reloaded once"
cmp -s "$agents/com.example.other.plist" "$work/other.before" || fail "a non-runner plist was changed"

# Running again changes nothing and reloads nothing.
: > "$calls"
LAUNCHCTL="$work/launchctl" bash "$script" "$agents" > "$work/second.out"
! grep -qE '^(load|unload) ' "$calls" || fail "second run reloaded a runner"
[ "$(grep -c 'already restarts itself' "$work/second.out")" -eq 2 ] || fail "second run did not report both as done"

# A runner whose plist is already right but which isn't loaded (a reload that failed) is loaded.
: > "$calls"
grep -v "artlens-mac-2" "$loaded" > "$work/still" || true
mv "$work/still" "$loaded"
LAUNCHCTL="$work/launchctl" bash "$script" "$agents" > "$work/third.out"
[ "$(grep -c '^load ' "$calls")" -eq 1 ] || fail "the unloaded runner was not loaded again"
grep -q "artlens-mac-2: already restarts itself; was not loaded, loaded now" "$work/third.out" || fail "no load report"

# Existing keys with other values or types are replaced: KeepAlive as a dict, ThrottleInterval 10.
odd="$agents/actions.runner.Owner-repo.artlens-mac-3.plist"
runner_plist "$odd" "actions.runner.Owner-repo.artlens-mac-3"
/usr/libexec/PlistBuddy -c "Add :KeepAlive dict" -c "Add :KeepAlive:SuccessfulExit bool false" -c "Add :ThrottleInterval integer 10" "$odd"
LAUNCHCTL="$work/launchctl" bash "$script" "$agents" > /dev/null
[ "$(get "$odd" KeepAlive)" = "true" ] || fail "a dict KeepAlive was not replaced with true"
[ "$(get "$odd" ThrottleInterval)" = "30" ] || fail "ThrottleInterval 10 was not set to 30"

# Only KeepAlive missing (ThrottleInterval already 30) still counts as a change and reloads.
# It is already loaded, so it must be unloaded before it is loaded again (or the change is ignored).
only="$agents/actions.runner.Owner-repo.artlens-mac-4.plist"
runner_plist "$only" "actions.runner.Owner-repo.artlens-mac-4"
/usr/libexec/PlistBuddy -c "Add :ThrottleInterval integer 30" "$only"
echo "actions.runner.Owner-repo.artlens-mac-4" >> "$loaded"
: > "$calls"
LAUNCHCTL="$work/launchctl" bash "$script" "$agents" > "$work/fourth.out"
[ "$(get "$only" KeepAlive)" = "true" ] || fail "KeepAlive missing alone was not added"
grep -q "artlens-mac-4: now restarts itself (reloaded)" "$work/fourth.out" || fail "KeepAlive-only change was not reloaded"
unload_at=$(grep -n "^unload $only\$" "$calls" | cut -d: -f1 || true)
load_at=$(grep -n "^load $only\$" "$calls" | cut -d: -f1 || true)
[ -n "$unload_at" ] && [ -n "$load_at" ] && [ "$unload_at" -lt "$load_at" ] || fail "a loaded runner was not unloaded before it was loaded"

# A PlistBuddy failure stops the script with an error instead of reporting success.
cat > "$work/broken-plistbuddy" <<'STUB'
#!/usr/bin/env bash
case "$1 $2" in "-c Print"*) exit 1 ;; *) exit 1 ;; esac
STUB
chmod +x "$work/broken-plistbuddy"
fresh="$work/fresh"
mkdir -p "$fresh"
runner_plist "$fresh/actions.runner.Owner-repo.artlens-mac.plist" "actions.runner.Owner-repo.artlens-mac"
if PLISTBUDDY="$work/broken-plistbuddy" LAUNCHCTL="$work/launchctl" bash "$script" "$fresh" > "$work/broken.out" 2>&1; then
  fail "a PlistBuddy failure was reported as success"
fi
grep -q "restarts itself" "$work/broken.out" && fail "a failed edit printed a success line"

# A failed load is reported, the next runner is still handled, and the script exits non-zero.
two="$work/two"
mkdir -p "$two"
for name in artlens-mac artlens-mac-2; do
  runner_plist "$two/actions.runner.Owner-repo.$name.plist" "actions.runner.Owner-repo.$name"
done
cat > "$work/launchctl-first-load-fails" <<STUB
#!/usr/bin/env bash
echo "\$*" >> "$calls"
case "\$1 \$2" in
  "load "*artlens-mac.plist) exit 1 ;;
esac
exit 0
STUB
chmod +x "$work/launchctl-first-load-fails"
: > "$calls"
if LAUNCHCTL="$work/launchctl-first-load-fails" bash "$script" "$two" > "$work/load.out" 2> "$work/load.err"; then
  fail "a failed load was reported as success"
fi
grep -q "artlens-mac: load failed" "$work/load.err" || fail "the failed load was not reported"
grep -q "artlens-mac: now restarts itself" "$work/load.out" && fail "a failed load printed a success line"
grep -q "artlens-mac-2: now restarts itself (reloaded)" "$work/load.out" || fail "the runner after a failed load was skipped"
grep -q "^load $two/actions.runner.Owner-repo.artlens-mac-2.plist\$" "$calls" || fail "the second runner was not loaded"

# A folder with no runners is an error, not a silent success.
mkdir -p "$work/empty"
if LAUNCHCTL="$work/launchctl" bash "$script" "$work/empty" 2> /dev/null; then
  fail "no runners should exit non-zero"
fi

if [ "$failures" -ne 0 ]; then
  echo "$failures runner-keepalive check(s) failed"
  exit 1
fi
echo "runner-keepalive: all checks passed"
