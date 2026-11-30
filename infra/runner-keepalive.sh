#!/usr/bin/env bash
# Make the self-hosted GitHub runners on this Mac restart themselves.
#
#   bash infra/runner-keepalive.sh
#
# `./svc.sh install` writes each runner's LaunchAgent with RunAtLoad but no KeepAlive, so a
# runner that exits (for example after its GitHub session expires while the Mac sleeps) stays
# offline. This sets KeepAlive (restart whenever it exits) and ThrottleInterval (at most once
# every 30 s) on every artlens-mac runner's plist, then reloads the ones it changed.
# Safe to run again (it also loads any runner that isn't loaded); run it after re-installing a
# runner. `./svc.sh stop` still stops a runner (it unloads the service, and KeepAlive applies
# only to a loaded one).
# Run it while the runners are idle: reloading a runner ends any job it is running, and the
# changed runners are reloaded one after another.
set -euo pipefail

agents="${1:-$HOME/Library/LaunchAgents}"
# PLISTBUDDY and LAUNCHCTL are test hooks (the test points them at stubs); leave them unset.
plistbuddy="${PLISTBUDDY:-/usr/libexec/PlistBuddy}"
launchctl="${LAUNCHCTL:-launchctl}"
throttle=30

changed=0

set_key() { # plist key type value: makes the key exactly this value; any PlistBuddy failure aborts
  local plist="$1" key="$2" type="$3" value="$4" current
  current=$("$plistbuddy" -c "Print :$key" "$plist" 2>/dev/null || true)
  if [ "$current" = "$value" ]; then
    return 0
  fi
  if [ -n "$current" ]; then
    # Present with another value or type (KeepAlive can be a dict): replace it outright.
    "$plistbuddy" -c "Delete :$key" "$plist"
  fi
  "$plistbuddy" -c "Add :$key $type $value" "$plist"
  changed=1
}

found=0
failed=0
for plist in "$agents"/actions.runner.*.artlens-mac*.plist; do
  [ -e "$plist" ] || continue
  found=$((found + 1))
  changed=0
  set_key "$plist" KeepAlive bool true
  set_key "$plist" ThrottleInterval integer "$throttle"
  name=$(basename "$plist" .plist)
  if [ "$changed" -eq 1 ]; then
    # Unload first: launchctl load on a loaded service doesn't pick up the new settings.
    "$launchctl" unload "$plist" 2>/dev/null || true
    if ! "$launchctl" load "$plist"; then
      echo "$name: load failed; run this again to load it" >&2
      failed=1
      continue
    fi
    echo "$name: now restarts itself (reloaded)"
  elif ! "$launchctl" list "$name" > /dev/null 2>&1; then
    if ! "$launchctl" load "$plist"; then
      echo "$name: load failed; run this again to load it" >&2
      failed=1
      continue
    fi
    echo "$name: already restarts itself; was not loaded, loaded now"
  else
    echo "$name: already restarts itself"
  fi
done

if [ "$found" -eq 0 ]; then
  echo "No artlens-mac runner LaunchAgents in $agents" >&2
  exit 1
fi
# Every runner was tried; report a failed load only now, so one failure never skips the rest.
[ "$failed" -eq 0 ] || exit 1
