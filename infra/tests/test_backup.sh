#!/usr/bin/env bash
# Test infra/instabox/backup.sh and its systemd units (#28), with docker, curl, restic and
# systemctl stubbed: a fake Postgres and Qdrant answer, and restic "stores" into a local folder.
# Run: bash infra/tests/test_backup.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
script="$here/instabox/backup.sh"
top=$(mktemp -d)
work="$top/stubs"   # each part below works in a folder of its own, with these stubs
trap 'rm -rf -- "$top"' EXIT
python=$(python3 -c 'import sys; print(sys.executable)')   # the Mac's own /usr/bin/python3 starts slowly
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

QDRANT_SECRET=qdrant-secret-value-1234
RESTIC_SECRET=restic-secret-value-5678
B2_SECRET=b2-secret-value-9012
PING_ID=fake-ping-id

mkdir -p "$work/bin" "$work/repo"
cat > "$work/bin/docker" <<'EOF'
#!/bin/bash
# Fake docker: compose exec / exec run the given "sh -c" script against a fake Postgres.
echo "docker $*" >> "$W/calls"
cmd="${*: -1}"
case "$*" in
  *" ps -q "*) echo cid ;;
  "ps -aq "*) cat "$W/old_containers" 2>/dev/null ;;
  "network ls "*) cat "$W/old_networks" 2>/dev/null ;;
  "inspect "*) echo sha256:image ;;
  "run "*) echo container-id ;;
  "port "*) echo 127.0.0.1:55555 ;;
  "rm "*|"network "*) ;;
  *) case "$cmd" in
       *pg_dumpall*) echo "-- globals" ;;
       *"cat /tmp/artlens-backup.dump"*) [ -f "$W/pg_dump_empty" ] || echo "DUMP" ;;
       *"pg_dump -U"*) echo "LIVE-DUMP" ;;
       *'echo "$POSTGRES_USER"'*) echo artlens ;;
       *'echo "$POSTGRES_DB"'*) echo artlens ;;
       *"FROM schema_migrations"*) cat "$W/migrations" ;;
       *"FROM artworks"*) cat "$W/artworks_here" ;;
       *"psql -X -q -At"*) sql=$(cat)
                            if [[ $sql == *pg_export_snapshot* ]]; then
                              [[ $sql == *'--snapshot="$SNAP"'* ]] || echo "dump not in the snapshot" >&2
                              cat "$W/pg_live"
                            elif [[ "$*" == *" exec -i "* ]]; then cat "$W/pg_verify"; else cat "$W/pg_live"; fi ;;
       *pg_restore*) cat > "$W/pg_restored"; [ ! -f "$W/pg_restore_fails" ] ;;
       *"psql -X -q -U"*) cat >/dev/null ;;
       *pg_isready*) ;;
     esac ;;
esac
EOF
cat > "$work/bin/curl" <<'EOF'
#!/bin/bash
# Fake Qdrant API (live on 6333, the throwaway copy on 55555) and ping monitor (-K config).
echo "curl $*" >> "$W/calls"
method=GET; out=""; url=""; code=""
while [ $# -gt 0 ]; do
  case "$1" in
    -X) method=$2; shift ;;
    -o) out=$2; shift ;;
    -K) cat "$2" >> "$W/pings"; exit 0 ;;
    -w) code=$(cat "$W/delete_code" 2>/dev/null || echo 200); shift ;;
    -H|-d|-F|-m|--retry) shift ;;
    http*) url=$1 ;;
  esac
  shift
done
side=live; [[ $url == *:55555* ]] && side=verify
count() { # pops the next value from count_seq_<side>_<name> if there is one
  local seq="$W/count_seq_${side}_$1"
  if [ -s "$seq" ]; then head -n 1 "$seq"; sed -i.bak 1d "$seq"; else cat "$W/count_${side}_$1"; fi
}
case "$method $url" in
  "GET "*/collections) cat "$W/collections" ;;
  "POST "*/points/count) n=${url%/points/count}; n=${n##*/}; echo "{\"result\":{\"count\":$(count "$n")}}" ;;
  "POST "*/snapshots/upload*) echo '{}' ;;
  "POST "*/snapshots?wait=true) n=${url%/snapshots*}; n=${n##*/}; echo "{\"result\":{\"name\":\"$n-1-2026.snapshot\"}}" ;;
  "GET "*/snapshots/*) [ ! -f "$W/download_fails" ] || exit 22; echo SNAP > "$out" ;;
  "DELETE "*) [ -z "$code" ] || { printf '%s' "$code"; exit 0; }
              [ ! -f "$W/delete_fails" ] || exit 22
              echo '{}' ;;
  "GET "*/aliases) echo '{"result":{"aliases":[]}}' ;;
  "GET https://standby.example/health") [ ! -f "$W/standby_asleep" ] || exit 28 ;;
  *) echo "unexpected curl $method $url" >&2; exit 22 ;;
esac
EOF
cat > "$work/bin/restic" <<'EOF'
#!/bin/bash
echo "restic $*" >> "$W/calls"
# A lock: $W/lock holds its JSON. With $W/lock_stays, "unlock" finds that it is not stale yet.
# Like the real one (0.16.4): forget, prune and check want an exclusive lock, which any other refuses; the
# rest share the repository, unless the lock there is exclusive.
locked() { # text of the locks that refuse this command
  if [ -f "$W/lock" ] && grep -q "$1" "$W/lock"; then echo "Fatal: unable to create lock in backend: repository is already locked" >&2; exit 1; fi
}
case "$1" in
  forget|prune) locked "" ;;
  check) [[ "$*" == *--no-lock* ]] || locked "" ;;
  backup|restore|stats|snapshots) locked '"exclusive": true' ;;
esac
case "$1" in
  cat) if [ "$2" = lock ]; then [ ! -f "$W/lock_unreadable" ] || exit 1; cat "$W/lock"; else [ -f "$W/repo/config" ]; fi ;;
  list) [ -f "$W/repo/config" ] || { echo "Fatal: wrong password or no key found" >&2; exit 1; }
        [ ! -f "$W/lock" ] || echo 0123abcd ;;
  unlock) [ -f "$W/lock_stays" ] || rm -f "$W/lock" ;;
  init) touch "$W/repo/config" ;;
  backup) [ ! -f "$W/restic_backup_fails" ] || exit 1
          [ ! -s "$W/restic_fails_times" ] || { sed -i.bak 1d "$W/restic_fails_times"; exit 1; }
          [ ! -f "$W/hold" ] || sleep 60
          rm -rf "$W/repo/current"; cp -R "${*: -1}" "$W/repo/current" ;;
  dump) cat "$W/repo/current/$(basename "${*: -1}")" ;;
  ls) [ ! -f "$W/ls_fails" ] || exit 1   # like the real one: the snapshot, the folder, then its files
      echo '{"struct_type":"snapshot"}'; echo '{"name":"pictures","type":"dir","struct_type":"node"}'
      find "$W/repo/current/pictures" -type f | sed 's|.*/\(.*\)|{"name":"\1","type":"file","struct_type":"node"}|' ;;
  restore) target=${*: -1}
           if [[ "$*" == *"/current/pictures --delete "* ]]; then   # one folder, made the same as in the backup
             [ ! -f "$W/pictures_fail" ] || exit 1
             find "$target" -type f -delete; cp -R "$W/repo/current/pictures/." "$target/"; exit
           fi
           mkdir -p "$target/var/tmp/x"; cp -R "$W/repo/current" "$target/var/tmp/x/current"
           [[ "$*" != *"--exclude "*"/current/pictures "* ]] || find "$target/var/tmp/x/current/pictures" -delete ;;
  stats) if [[ "$*" == *raw-data* ]]; then echo "{\"total_size\": $(cat "$W/repo_bytes")}"; else echo '{"total_size": 1048576}'; fi ;;
  snapshots) [ ! -f "$W/no_snapshot" ] || { echo "[]"; exit; }
             printf '[{"time": "%s", "id": "%s", "paths": ["%s/stage/current"]}]' "$(cat "$W/snapshot_time")" "$(cat "$W/snapshot_id")" "$W" ;;
  forget) [ ! -s "$W/forget_fails_times" ] || { sed -i.bak 1d "$W/forget_fails_times"; exit 1; } ;;
esac
EOF
printf '#!/bin/sh\n' > "$work/bin/sync"   # the Mac's would wait for the whole disk
cat > "$work/bin/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$W/calls"
[ -f "$W/api_active" ]
EOF
cat > "$work/bin/index" <<'EOF'
#!/bin/bash
# In place of artlens_ai.standby_copy: the note that the copy is complete.
echo "index $*" >> "$W/calls"
[ ! -f "$W/index_fails" ] || exit 1
echo "{\"snapshot\": \"$1\", \"failed\": $(cat "$W/failed_pictures" 2>/dev/null || echo 0)}" > "$W/checkout/data/standby.json"
[ ! -f "$W/failed_pictures" ] || exit 1
EOF
chmod +x "$work/bin/"*

setup() {
  rm -rf "$work/checkout" "$work/stage" "$work/repo/current" "$work/pings"
  rm -f "$work"/count_seq_* "$work/restic_backup_fails" "$work/download_fails" "$work/pg_dump_empty" "$work/api_active" "$work/hold"
  rm -f "${work:?}"/pg_restore* "${work:?}/pictures_fail" "${work:?}/index_fails" "${work:?}/no_snapshot" "${work:?}/standby_asleep"
  rm -f "$work"/old_* "$work"/lock* "$work"/delete_* "$work"/*_fails_times
  : > "$work/calls"
  touch "$work/repo/config"
  mkdir -p "$work/checkout/infra" "$work/home/.config" "$work/checkout/data/contributions/2026-12-31-abc"
  echo VISITOR-PHOTO > "$work/checkout/data/contributions/2026-12-31-abc/photo.jpg"
  mkdir -p "$work/checkout/data/images/gallery" "$work/checkout/data/images/met"
  echo UPLOADED > "$work/checkout/data/images/gallery/a.jpg"; echo MUSEUM > "$work/checkout/data/images/met/1.jpg"
  echo abcdef0123456789 > "$work/snapshot_id"
  mkdir -m 700 "$work/stage"
  printf 'QDRANT_API_KEY="%s"\nQDRANT_PORT=6333\n' "$QDRANT_SECRET" > "$work/checkout/.env"
  printf 'RESTIC_REPOSITORY=s3:s3.eu-central-003.backblazeb2.com/bucket/artlens\nRESTIC_PASSWORD=%s\nAWS_ACCESS_KEY_ID=id123\nAWS_SECRET_ACCESS_KEY=%s\nAWS_DEFAULT_REGION=eu-central-003\nBACKUP_PING_URL=https://hc.example/%s\n' \
    "$RESTIC_SECRET" "$B2_SECRET" "$PING_ID" > "$work/home/.config/artlens-backup.env"
  chmod 600 "$work/home/.config/artlens-backup.env"
  echo '{"result":{"collections":[{"name":"artworks"},{"name":"artwork_crops_abc"}]}}' > "$work/collections"
  printf 'public.galleries 3\npublic.users 5\n' | tee "$work/pg_live" > "$work/pg_verify"
  for side in live verify; do echo 10 > "$work/count_${side}_artworks"; echo 140 > "$work/count_${side}_artwork_crops_abc"; done
  date -u +%Y-%m-%dT%H:%M:%S.123456789Z > "$work/snapshot_time"
  echo $((700 * 1048576)) > "$work/repo_bytes"
}

# The parts that don't test the settings file get most settings from the environment: starting a process
# is slow on a Mac, and the script starts several for each setting it reads from the file.
settings=(RESTIC_REPOSITORY=s3:s3.eu-central-003.backblazeb2.com/bucket/artlens "RESTIC_PASSWORD=$RESTIC_SECRET"
  AWS_ACCESS_KEY_ID=id123 "AWS_SECRET_ACCESS_KEY=$B2_SECRET" AWS_DEFAULT_REGION=eu-central-003 B2_ACCOUNT_ID=none B2_ACCOUNT_KEY=none)
run() { # command, then extra VAR=value settings
  local cmd=$1; shift
  (cd "$work" && env -i PATH="$work/bin:/usr/bin:/bin" HOME="$work/home" W="$work" \
    ARTLENS_DIR="$work/checkout" STAGING_DIR="$work/stage" MIN_FREE_MB=1 WAIT_SECONDS=0 ATTEMPTS=2 \
    PYTHON="$python" LOCK_WAIT_SECONDS=1 RETRY_SECONDS=0 REPO_LOCK_CHECKS=2 REPO_LOCK_SECONDS=0 \
    ${settings[@]+"${settings[@]}"} "$@" bash "$script" "$cmd") > "$work/out" 2>&1 < "${STDIN:-/dev/null}"
}

# The parts run side by side, each in a shell and a folder of its own.
part_backup() {
settings=()
# 1. backup: Postgres and every collection go to restic, then the retention prunes.
setup
if run backup; then
  grep -q "pg_dumpall" "$work/calls" || fail "backup: no globals dump"
  for c in artworks artwork_crops_abc; do
    grep -q "X DELETE http://127.0.0.1:6333/collections/$c/snapshots/$c-1-2026.snapshot" "$work/calls" \
      || fail "backup: $c snapshot not removed from Qdrant"
    [ -f "$work/repo/current/qdrant/$c.snapshot" ] || fail "backup: $c snapshot not saved"
  done
  manifest=$(cat "$work/repo/current/manifest.txt" 2>/dev/null || true)
  [[ $manifest == *"qdrant artworks 10"* && $manifest == *"pg public.users 5"* && $manifest == *"meta postgres_db artlens"* ]] \
    || fail "backup: manifest is $manifest"
  # What galleries uploaded can't be downloaded again; the museums' pictures can.
  [ "$(cd "$work/repo/current/pictures" && find . -type f)" = ./a.jpg ] || fail "backup: pictures saved are $(ls -R "$work/repo/current/pictures")"
  # Visitors are promised that the photos they send never reach the backups (#494).
  if grep -rq "VISITOR-PHOTO" "$work/repo" || [ "$(grep -c '^restic backup' "$work/calls")" != 1 ] \
    || ! grep -q "^restic backup .* $work/stage/" "$work/calls"; then
    fail "backup: something other than the work folder was sent"
  fi
  [ "$(cat "$work/repo/current/postgres.dump" 2>/dev/null)" = DUMP ] || fail "backup: postgres.dump not saved"
  grep -q -- "restic forget --host artlens --tag artlens-nightly --keep-daily 7 --keep-weekly 4 --prune" "$work/calls" \
    || fail "backup: retention not applied"
  [ "$(grep -n '^restic backup' "$work/calls" | cut -d: -f1)" -lt "$(grep -n '^restic forget' "$work/calls" | cut -d: -f1)" ] \
    || fail "backup: pruned before saving"
  [ ! -e "$work/stage/current" ] && [ ! -e "$work/stage/backup-header" ] \
    || fail "backup: local copies left behind"
  [ "$(cat "$work/pings" 2>/dev/null)" = "url = \"https://hc.example/$PING_ID\"" ] || fail "backup: success ping is $(cat "$work/pings" 2>/dev/null)"
else
  fail "backup: failed: $(cat "$work/out")"
fi
grep -q "dump not in the snapshot" "$work/out" && fail "backup: pg_dump not run in the counts' snapshot"

# 2. No secret on any command line or in the log (the .env value is quoted: quotes are removed).
for s in "$QDRANT_SECRET" "$RESTIC_SECRET" "$B2_SECRET" "$PING_ID"; do
  ! grep -q "$s" "$work/calls" "$work/out" || fail "secrets: a secret appeared in a command or the log"
done
grep -q "^api-key: \"" "$work/stage/"* 2>/dev/null && fail "secrets: quotes kept in the API key"

# 3. A failed upload still deletes the local copies, pings /fail, and doesn't prune.
setup; touch "$work/restic_backup_fails"
if run backup; then fail "upload failure: backup reported success"; fi
[ ! -e "$work/stage/current" ] || fail "upload failure: local copies left behind"
grep -q "^restic forget" "$work/calls" && fail "upload failure: pruned after a failed save"
grep -q "/fail\"$" "$work/pings" 2>/dev/null || fail "upload failure: no failure ping"

# 4. A failed download still deletes the snapshot from Qdrant's storage.
setup; touch "$work/download_fails"
if run backup; then fail "download failure: backup reported success"; fi
grep -q "X DELETE http://127.0.0.1:6333/collections/artworks/snapshots/artworks-1-2026.snapshot" "$work/calls" \
  || fail "download failure: snapshot left in Qdrant"

# 5. A collection that changes during its snapshot is snapshotted again; one that never settles fails.
setup; printf '140\n141\n141\n141\n' > "$work/count_seq_live_artwork_crops_abc"
run backup || fail "retry: failed: $(cat "$work/out")"
[ "$(grep -c "X POST http://127.0.0.1:6333/collections/artwork_crops_abc/snapshots?wait=true" "$work/calls")" = 2 ] \
  || fail "retry: not snapshotted twice"
grep -q "qdrant artwork_crops_abc 141" "$work/repo/current/manifest.txt" || fail "retry: manifest has the wrong count"
setup; printf '1\n2\n3\n4\n5\n6\n' > "$work/count_seq_live_artworks"
if run backup; then fail "never settles: backup ran"; fi
grep -q "kept changing" "$work/out" || fail "never settles: message is $(cat "$work/out")"
}

part_refusals() {
settings=()
# 6. Missing or exposed settings stop it before anything is read.
setup; sed -i.bak '/RESTIC_PASSWORD/d' "$work/home/.config/artlens-backup.env"
if run backup; then fail "missing password: backup ran"; fi
grep -q "RESTIC_PASSWORD is not set" "$work/out" || fail "missing password: message is $(cat "$work/out")"
grep -q "^docker" "$work/calls" && fail "missing password: touched the databases"
setup; chmod 644 "$work/home/.config/artlens-backup.env"
if run backup; then fail "readable env file: backup ran"; fi
grep -q "readable by you alone" "$work/out" || fail "readable env file: message is $(cat "$work/out")"
setup; sed -i.bak '/AWS_SECRET_ACCESS_KEY/d' "$work/home/.config/artlens-backup.env"
if run backup; then fail "missing storage key: backup ran"; fi
grep -q "AWS_SECRET_ACCESS_KEY is not set" "$work/out" || fail "missing storage key: message is $(cat "$work/out")"

# 7. No repository (or a wrong password): it refuses rather than creating one.
setup; rm -f "$work/repo/config"
if run backup; then fail "no repository: backup ran"; fi
grep -q "backup.sh init" "$work/out" || fail "no repository: message is $(cat "$work/out")"
run init || fail "init: failed"
[ -f "$work/repo/config" ] || fail "init: no repository made"

# 8. Odd names, empty Qdrant, an empty dump and too little disk are refused.
setup; echo '{"result":{"collections":[{"name":"../etc"}]}}' > "$work/collections"
if run backup; then fail "bad name: backup ran"; fi
grep -q "unexpected name" "$work/out" || fail "bad name: message is $(cat "$work/out")"
setup; echo '{"result":{"collections":[]}}' > "$work/collections"
if run backup; then fail "empty qdrant: backup ran"; fi
setup; touch "$work/pg_dump_empty"
if run backup; then fail "empty dump: backup ran"; fi
setup
if run backup MIN_FREE_MB=999999999; then fail "low disk: backup ran"; fi
grep -q "MB free" "$work/out" || fail "low disk: message is $(cat "$work/out")"
}

part_one_run() {
# 9. One run at a time (flock); the lock goes with the process that held it.
setup
python3 -c 'import fcntl, sys, time; f = open(sys.argv[1], "a"); fcntl.flock(f, fcntl.LOCK_EX); open(sys.argv[2], "w").close(); time.sleep(300)' \
  "$work/stage/lock" "$work/locked" & holder=$!
for _ in $(seq 50); do [ -f "$work/locked" ] && break; sleep 0.1; done
for cmd in backup verify; do
  if run "$cmd"; then fail "lock: $cmd ran beside an active run"; fi
  grep -q "another backup run is active, still" "$work/out" || fail "lock: $cmd says $(cat "$work/out")"
  [ "$(grep -c "/fail\"$" "$work/pings" 2>/dev/null)" = 1 ] || fail "lock: $cmd never got its turn, and nobody is told"
  rm -f "$work/pings"
done
if run restore LOCK_WAIT_SECONDS=60; then fail "lock: restore ran beside an active run"; fi
grep -q "waiting" "$work/out" && fail "lock: restore waits in front of the person who started it"
kill "$holder"; wait "$holder" 2>/dev/null || true; rm -f "$work/locked"
run backup || fail "lock: not free after the holder ended: $(cat "$work/out")"
# On the 1st after a boot the drill and the backup start together: the second waits for the first.
python3 -c 'import fcntl, sys, time; f = open(sys.argv[1], "a"); fcntl.flock(f, fcntl.LOCK_EX); open(sys.argv[2], "w").close(); time.sleep(300)' \
  "$work/stage/lock" "$work/locked" & holder=$!
for _ in $(seq 50); do [ -f "$work/locked" ] && break; sleep 0.1; done
: > "$work/out"
run backup LOCK_WAIT_SECONDS=300 & waiter=$!
for _ in $(seq 300); do grep -q "waiting for it" "$work/out" && break; sleep 0.1; done
grep -q "waiting for it" "$work/out" || fail "lock: waits without saying so"
kill "$holder"; wait "$holder" 2>/dev/null || true; rm -f "$work/locked"
wait "$waiter" || fail "lock: did not wait for the other run: $(cat "$work/out")"

# 9b. The staging folder must be a private folder of ours: not open to others, not a symlink.
setup; chmod 755 "$work/stage"
if run backup; then fail "open staging: backup ran"; fi
grep -q "must be a folder of yours with mode 700" "$work/out" || fail "open staging: message is $(cat "$work/out")"
setup; rm -rf "$work/stage"; mkdir -m 700 "$work/elsewhere"; ln -s "$work/elsewhere" "$work/stage"
if run backup; then fail "symlink staging: backup ran"; fi
rm -rf "$work/stage" "$work/elsewhere"

# 9c. A ping URL that could inject curl options, or a Qdrant key with a line break, is refused.
setup; sed -i.bak 's#^BACKUP_PING_URL=.*#BACKUP_PING_URL=https://hc.example/x" output = "/tmp/pwn#' "$work/home/.config/artlens-backup.env"
if run backup; then fail "bad ping url: backup ran"; fi
grep -q "plain https:// URL" "$work/out" || fail "bad ping url: message is $(cat "$work/out")"
setup; printf 'QDRANT_API_KEY=abc def\n' > "$work/checkout/.env"
if run backup; then fail "bad qdrant key: backup ran"; fi
grep -q "spaces or line breaks" "$work/out" || fail "bad qdrant key: message is $(cat "$work/out")"
}

part_verify() {
# 10. verify: restores into throwaway containers, matches counts, removes them and their volumes.
setup; run backup || fail "verify setup: backup failed"
: > "$work/calls"; rm -f "$work/pings"
if run verify; then
  grep -q "verify passed: 2 tables and 2 collections match" "$work/out" || fail "verify: output is $(cat "$work/out")"
  grep -q -- "--network none" "$work/calls" || fail "verify: throwaway Postgres has a network"
  grep -q -- "--network artlens-verify-[0-9]* -p 127.0.0.1::6333 --memory 3g --pids-limit 512 --cap-drop ALL" "$work/calls" \
    || fail "verify: throwaway Qdrant not locked down"
  grep -q -- "--network none --memory 1g --pids-limit 256 --cap-drop ALL" "$work/calls" || fail "verify: throwaway Postgres not capped"
  grep -q "^docker network rm artlens-verify-" "$work/calls" || fail "verify: network not removed"
  grep -q "^docker rm -fv artlens-verify-pg-" "$work/calls" || fail "verify: containers or volumes not removed"
  grep -q "^restic check --read-data-subset 5%" "$work/calls" || fail "verify: no restic check"
  grep -q "^restic restore .*--exclude $work/stage/current/pictures " "$work/calls" || fail "verify: downloads the pictures too"
  grep -q "compose.* exec -T" "$work/calls" && fail "verify: touched the live databases"
  [ ! -e "$work/stage/restore" ] || fail "verify: restored files left behind"
  grep -q "^url = \"https://hc.example/$PING_ID\"$" "$work/pings" 2>/dev/null || fail "verify: no success ping"
else
  fail "verify: failed: $(cat "$work/out")"
fi
echo 9 > "$work/count_verify_artworks"
if run verify; then fail "verify: passed with a missing point"; fi
grep -q "verify FAILED" "$work/out" || fail "verify mismatch: message is $(cat "$work/out")"
grep -q "^docker rm -fv artlens-verify-pg-" "$work/calls" || fail "verify mismatch: containers not removed"
setup; run backup || fail "stale setup: backup failed"
echo "2020-01-01T00:00:00Z" > "$work/snapshot_time"
if run verify; then fail "stale backup: verify passed"; fi
grep -q "hours old" "$work/out" || fail "stale backup: message is $(cat "$work/out")"

# 10b. verify fails when the repository nears B2's free 10 GB.
setup; run backup || fail "size setup: backup failed"
echo $((9000 * 1048576)) > "$work/repo_bytes"
if run verify; then fail "repo size: verify passed at 9000 MB"; fi
grep -q "holds 9000 MB, over 8192 MB" "$work/out" || fail "repo size: message is $(cat "$work/out")"
grep -q "/fail\"$" "$work/pings" 2>/dev/null || fail "repo size: no failure ping"
}

part_restore() {
# 11. restore: refuses while the API runs, or without the exact confirmation; with it, keeps a
#     copy of the live database and loads the backup in one transaction.
setup; run backup || fail "restore setup: backup failed"
: > "$work/calls"; echo "restore artlens" > "$work/answer"; touch "$work/api_active"
if STDIN="$work/answer" run restore; then fail "restore: ran while the API was up"; fi
grep -q "is running; stop it first" "$work/out" || fail "restore with API up: message is $(cat "$work/out")"
rm -f "$work/api_active"
if STDIN="$work/answer" run restore SYSTEMCTL=no-such-systemctl; then fail "restore: ran without a way to check the API"; fi
grep -q "ALLOW_NO_SYSTEMCTL" "$work/out" || fail "restore without systemctl: message is $(cat "$work/out")"
echo yes > "$work/answer"
if STDIN="$work/answer" run restore; then fail "restore: ran without confirmation"; fi
grep -qE "^restic restore|pg_restore" "$work/calls" && fail "restore: changed something without confirmation"
echo "restore artlens" > "$work/answer"
rm "${work:?}/checkout/data/images/gallery/a.jpg"
if STDIN="$work/answer" run restore; then
  grep -q "pg_restore .*--single-transaction" "$work/calls" || fail "restore: Postgres not restored in one transaction"
  grep -q "X POST -F snapshot=@.*artworks.snapshot http://127.0.0.1:6333/collections/artworks/snapshots/upload" "$work/calls" \
    || fail "restore: Qdrant not restored"
  ls "$work/stage"/pre-restore-*.dump >/dev/null 2>&1 || fail "restore: no copy of the live database kept"
  [ "$(cat "$work/checkout/data/images/gallery/a.jpg")" = UPLOADED ] || fail "restore: the uploaded pictures did not come back"
else
  fail "restore: failed: $(cat "$work/out")"
fi
}

part_locks() {
# 11b. A power cut left a lock in the repository. Its process is gone: the next run removes it.
host=$(python3 -c 'import socket; print(socket.gethostname())')
lock() { # process, time, exclusive, host
  printf '{"time": "%s", "exclusive": %s, "hostname": "%s", "pid": %s}' "$2" "${3:-true}" "${4:-$host}" "$1" > "$work/lock"
}
now() { date -u +%Y-%m-%dT%H:%M:%S.123456789Z; }
sh -c 'exit 0' & gone=$!; wait "$gone"
for cmd in backup verify; do
  setup; run backup || fail "dead lock setup: backup failed"
  : > "$work/calls"; lock "$gone" "$(now)"
  run "$cmd" || fail "dead lock: $cmd failed: $(cat "$work/out")"
  grep -q "^restic unlock$" "$work/calls" || fail "dead lock: $cmd did not remove it"
done
grep -rn "remove-all" "$script" && fail "locks: --remove-all also removes the locks of active runs"
# Its number now belongs to another program, which "restic unlock" would hit with SIGHUP: wait instead...
setup; lock $$ "$(now)"
if run backup; then fail "live lock: backup ran"; fi
grep -q "^restic unlock" "$work/calls" && fail "live lock: restic unlock signals a program that runs"
grep -q "locked by another run" "$work/out" || fail "live lock: message is $(cat "$work/out")"
grep -q "wrong password" "$work/out" && fail "live lock: blames the password"
[ "$(grep -c "^restic list locks" "$work/calls")" = 2 ] || fail "live lock: did not look again"
# The same for a program of another user: number 1 is always alive, and root's.
setup; lock 1 "$(now)"
if run backup; then fail "another user's lock: backup ran"; fi
grep -q "^restic unlock" "$work/calls" && fail "another user's lock: removed while its program runs"
# ...until the lock is over 30 minutes old, when restic no longer asks the process.
setup; lock $$ 2020-01-01T00:00:00Z
run backup || fail "old lock: backup failed: $(cat "$work/out")"
# A lock that can't be read may belong to a living program too: no signal.
for what in unreadable garbage; do
  setup; lock "$gone" "$(now)"
  if [ "$what" = garbage ]; then echo "{" > "$work/lock"; else touch "$work/lock_unreadable"; fi
  if run backup; then fail "$what lock: backup ran"; fi
  grep -q "^restic unlock" "$work/calls" && fail "$what lock: restic unlock may signal a program that runs"
  grep -q "locked by another run" "$work/out" || fail "$what lock: message is $(cat "$work/out")"
done
# Another machine reads the repository for hours: the backup is saved at once, the prune is reported.
setup; lock 1 "$(now)" false elsewhere; touch "$work/lock_stays"
if run backup REPO_LOCK_SECONDS=60; then fail "shared lock: silent about the prune"; fi
[ -f "$work/repo/current/manifest.txt" ] || fail "shared lock: nothing saved: $(cat "$work/out")"
grep -q "looking again" "$work/out" && fail "shared lock: waits for it"
grep -q "the backup is saved, but pruning failed" "$work/out" || fail "shared lock: message is $(cat "$work/out")"
grep -q "/fail\"$" "$work/pings" || fail "shared lock: no failure ping"
run verify || fail "shared lock: no drill: $(cat "$work/out")"
grep -q "^restic check --read-data-subset 5% --no-lock$" "$work/calls" || fail "shared lock: nothing checked"
# The same for a shared lock whose process number a program here has now: saved, and no signal.
setup; lock $$ "$(now)" false
if run backup; then fail "shared live lock: silent about the prune"; fi
[ -f "$work/repo/current/manifest.txt" ] || fail "shared live lock: nothing saved"
grep -q "^restic unlock" "$work/calls" && fail "shared live lock: restic unlock signals a program that runs"
# A lock that stays (a run on another machine) is not blamed on the password; a wrong password is.
setup; lock "$gone" "$(now)"; touch "$work/lock_stays"
if run backup; then fail "foreign lock: backup ran"; fi
grep -q "locked by another run" "$work/out" || fail "foreign lock: message is $(cat "$work/out")"
setup; rm -f "$work/repo/config"
if run backup; then fail "wrong password: backup ran"; fi
if ! grep -q "wrong password" "$work/out" || grep -q "is locked" "$work/out"; then fail "wrong password: message is $(cat "$work/out")"; fi
}

part_tries() {
# 11c. A failed backup is tried again, a few times; the monitor hears only how it ended.
setup; printf '1\n1\n' > "$work/restic_fails_times"
run backup BACKUP_TRIES=3 || fail "tries: no third try: $(cat "$work/out")"
[ "$(cat "$work/pings")" = "url = \"https://hc.example/$PING_ID\"" ] || fail "tries: pings are $(cat "$work/pings")"
setup; touch "$work/restic_backup_fails"
if run backup BACKUP_TRIES=3; then fail "tries: success without a backup"; fi
[ "$(grep -c "^restic backup" "$work/calls")" = 3 ] || fail "tries: not 3 tries"
[ "$(grep -c "/fail\"$" "$work/pings")" = 1 ] || fail "tries: pings are $(cat "$work/pings")"
(cd "$here/instabox" && env -i PATH="$work/bin:/usr/bin:/bin" HOME="$work/home" W="$work" ARTLENS_DIR="$work/checkout" \
  STAGING_DIR="$work/stage" RETRY_SECONDS=0 BACKUP_TRIES=2 bash ./backup.sh backup) > "$work/out" 2>&1 || true
[ "$(grep -c "^restic backup" "$work/calls")" = 5 ] || fail "tries: a relative path to the script is lost: $(cat "$work/out")"
# Saved but not pruned: the next tries only prune, even what a broken prune already forgot.
setup; printf '1\n1\n' > "$work/forget_fails_times"
run backup BACKUP_TRIES=3 || fail "prune tries: $(cat "$work/out")"
[ "$(grep -c "^restic backup" "$work/calls")" = 1 ] || fail "prune tries: saved again"
[ "$(grep -c "^restic forget" "$work/calls")" = 3 ] || fail "prune tries: not 3 tries"
grep -q "^restic prune$" "$work/calls" || fail "prune tries: not pruned"
[ "$(grep -c "^docker.*pg_dumpall" "$work/calls")" = 1 ] || fail "prune tries: dumped again"
[ "$(cat "$work/pings")" = "url = \"https://hc.example/$PING_ID\"" ] || fail "prune tries: pings are $(cat "$work/pings")"
setup; printf '1\n1\n1\n' > "$work/forget_fails_times"
if run backup BACKUP_TRIES=3; then fail "prune never works: success"; fi
grep -q "the backup is saved, but old ones could not be pruned in 3 tries" "$work/out" || fail "prune never works: message is $(cat "$work/out")"
grep -q "no backup after" "$work/out" && fail "prune never works: says there is no backup"
[ "$(grep -c "/fail\"$" "$work/pings")" = 1 ] || fail "prune never works: pings are $(cat "$work/pings")"
setup; echo "2020-01-01T00:00:00Z" > "$work/snapshot_time"
if run verify BACKUP_TRIES=3; then fail "tries: verify passed"; fi
[ "$(grep -c "^restic snapshots" "$work/calls")" = 1 ] || fail "tries: the drill was repeated"
}

part_time_limit() {
# 11f. systemd ends a run at its time limit with SIGTERM to all its processes: the monitor still hears of
#      it, once, and nothing is left behind. In a single run, in a try, and between two tries.
limit() { # what, text to wait for, file it appears in, settings...
  local what=$1 text=$2 file=$3 pid; shift 3
  : > "$work/out"
  env -i PATH="$work/bin:/usr/bin:/bin" HOME="$work/home" W="$work" ARTLENS_DIR="$work/checkout" STAGING_DIR="$work/stage" \
    MIN_FREE_MB=1 PYTHON="$python" "$@" "$python" -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' \
    bash "$script" backup > "$work/out" 2>&1 < /dev/null & pid=$!
  for _ in $(seq 300); do grep -q "$text" "$work/$file" && break; sleep 0.1; done
  grep -q "$text" "$work/$file" || fail "$what: never got to '$text'"
  kill -TERM -- "-$pid"
  if wait "$pid"; then fail "$what: success"; fi
  [ "$(grep -c "/fail\"$" "$work/pings" 2>/dev/null)" = 1 ] || fail "$what: pings are $(cat "$work/pings" 2>/dev/null)"
  [ ! -e "$work/stage/current" ] || fail "$what: local copies left behind"
}
setup; touch "$work/hold"
limit "time limit, single run" "^restic backup" calls
setup; touch "$work/hold"
limit "time limit, in a try" "^restic backup" calls BACKUP_TRIES=3 RETRY_SECONDS=60
setup; touch "$work/restic_backup_fails"
limit "time limit, between tries" "try 1 of 3 failed" out BACKUP_TRIES=3 RETRY_SECONDS=60
}

part_leftovers() {
# 11d. What a power cut left goes at the next start: copies, keys, the drill's containers, a snapshot
#      in Qdrant. What the owner must delete by hand stays.
leftovers() {
  setup; run backup || fail "leftovers setup: backup failed"
  : > "$work/calls"
  mkdir -p "$work/stage/current" "$work/stage/restore"
  touch "$work/stage/restore/postgres.dump" "$work/stage/verify-header" "$work/stage/restore-header" "$work/stage/ping.conf" \
    "$work/stage/pre-restore-20270101-000000.dump"
  echo oldbox > "$work/old_containers"; echo oldnet > "$work/old_networks"
  echo "artworks artworks-9-2026.snapshot" > "$work/stage/live-snapshot"
}
for cmd in backup verify; do
  leftovers; run "$cmd" || fail "leftovers: $cmd failed: $(cat "$work/out")"
  for name in current restore verify-header restore-header ping.conf; do
    [ ! -e "$work/stage/$name" ] || fail "leftovers: $cmd left $name"
  done
  [ -e "$work/stage/pre-restore-20270101-000000.dump" ] || fail "leftovers: $cmd deleted the owner's copy"
  for call in "rm -fv oldbox" "network rm oldnet"; do
    grep -q "^docker $call$" "$work/calls" || fail "leftovers: $cmd did not call docker $call"
  done
  grep -qF -- "ps -aq --filter name=^/?artlens-verify-(pg|qdrant)-[0-9]+\$" "$work/calls" || fail "leftovers: $cmd looks at other containers"
done
old="X DELETE http://127.0.0.1:6333/collections/artworks/snapshots/artworks-9-2026.snapshot"
grep -q "$old" "$work/calls" && fail "leftovers: the drill touched the live Qdrant"
leftovers; echo 404 > "$work/delete_code"; run backup || fail "leftovers: failed on a snapshot already gone"
grep -q "$old" "$work/calls" && [ ! -e "$work/stage/live-snapshot" ] || fail "leftovers: the snapshot stayed in Qdrant"
# Qdrant can't delete it now: the backup goes on, and its own snapshots don't push the note out.
leftovers; echo "words words-8-2026.snapshot" >> "$work/stage/live-snapshot"
echo 500 > "$work/delete_code"; run backup || fail "leftovers: failed on a snapshot that can't be deleted yet"
grep -q "could not delete an old snapshot of artworks" "$work/out" || fail "leftovers: silent about a snapshot that stays"
[ "$(cat "$work/stage/live-snapshot" 2>/dev/null)" = "artworks artworks-9-2026.snapshot
words words-8-2026.snapshot" ] || fail "leftovers: forgot a snapshot that stays: $(cat "$work/stage/live-snapshot" 2>/dev/null)"
rm "$work/delete_code"; run backup || fail "leftovers: the run after that failed"
[ ! -e "$work/stage/live-snapshot" ] || fail "leftovers: the note stays after both snapshots are gone"
leftovers
if run backup MIN_FREE_MB=999999999; then fail "leftovers: low disk ignored"; fi
grep -q "$old" "$work/calls" || fail "leftovers: the snapshot that may fill the disk stays"
leftovers; : > "$work/stage/live-snapshot"; run backup || fail "leftovers: an empty note stops the backup: $(cat "$work/out")"
leftovers; echo "../etc x" > "$work/stage/live-snapshot"; run backup || fail "leftovers: a broken note stops the backup"
grep -q "etc" "$work/calls" && fail "leftovers: a broken note reached Qdrant"
# The note exists while the snapshot does, and stays if it could not be deleted.
setup; touch "$work/download_fails" "$work/delete_fails"
if run backup; then fail "note: backup ran"; fi
[ "$(cat "$work/stage/live-snapshot" 2>/dev/null)" = "artworks artworks-1-2026.snapshot" ] || fail "note: the next run can't find the snapshot"

# 11e. Without a ping address everything works, and says that nobody is told.
setup; sed -i.bak '/BACKUP_PING_URL/d' "$work/home/.config/artlens-backup.env"
run backup || fail "no ping address: backup failed: $(cat "$work/out")"
grep -q "BACKUP_PING_URL is not set" "$work/out" || fail "no ping address: silent"
}

part_copy() {
# 11g. copy: InstaBox as a standby takes over our own server's newest backup.
standby() { # a standby whose own data is older than the backup; the backup holds a.jpg and DUMP
  setup; printf 'public.api_keys 4\npublic.artworks 100\npublic.schema_migrations 12\n' > "$work/pg_live"
  echo 12 > "$work/migrations"; echo 100 > "$work/artworks_here"; rm -f "${work:?}/failed_pictures"
  if [ ! -d "$work/saved" ]; then   # made once: a backup takes seconds on a Mac
    run backup || fail "copy setup: backup failed: $(cat "$work/out")"
    cp -R "$work/repo/current" "$work/saved"
  fi
  cp -R "$work/saved" "$work/repo/current"
  echo "STANDBY=true" >> "$work/checkout/.env"
  mv "$work/checkout/data/images/gallery/a.jpg" "$work/checkout/data/images/gallery/old.jpg"   # deleted over there
  echo '{"snapshot": "before"}' > "$work/checkout/data/standby.json"
  : > "$work/calls"; : > "$work/pings"
}
copy() { run copy STANDBY_INDEX="$work/bin/index"; }
untouched() { # what must still be as it was: pictures and database
  [ "$(ls "$work/checkout/data/images/gallery")" = old.jpg ] || fail "$1: the pictures were changed"
  [ ! -e "$work/pg_restored" ] || fail "$1: the database was changed"
}
unnoted() { grep -q before "$work/checkout/data/standby.json" || fail "$1: noted as complete"; }

standby
if copy; then
  [ "$(ls "$work/checkout/data/images/gallery")" = a.jpg ] || fail "copy: pictures are $(ls "$work/checkout/data/images/gallery")"
  [ -e "$work/checkout/data/images/met/1.jpg" ] || fail "copy: touched the museums' pictures"
  [ "$(cat "$work/pg_restored")" = DUMP ] || fail "copy: the database is not the one in the backup"
  grep -q "pg_restore .*--no-owner --single-transaction" "$work/calls" || fail "copy: the database is not replaced in one step"
  grep -q "pg_dumpall\|postgres-globals" "$work/calls" && fail "copy: this machine's own passwords were replaced"
  grep -q "^index abcdef0123456789 $(cat "$work/snapshot_time")$" "$work/calls" || fail "copy: the index step got $(grep '^index' "$work/calls")"
  # Pictures, then the database, then the index and its note.
  [ "$(grep -oE '^restic restore|pg_restore|^index' "$work/calls" | tr '\n' ' ')" = "restic restore pg_restore index " ] || fail "copy: wrong order"
  # The key can only read, and the search index, which is most of the size, stays where it is.
  ! grep "^restic" "$work/calls" | grep -v -- --no-lock || fail "copy: restic wants to write a lock"
  grep -q "^restic .*qdrant" "$work/calls" && fail "copy: downloads the search index"
  [ ! -e "$work/stage/current" ] || fail "copy: local copies left behind"
  [ "$(cat "$work/pings")" = "url = \"https://hc.example/$PING_ID\"" ] || fail "copy: pings are $(cat "$work/pings")"
else
  fail "copy: failed: $(cat "$work/out")"
fi
for s in "$QDRANT_SECRET" "$RESTIC_SECRET" "$B2_SECRET" "$PING_ID"; do
  ! grep -q "$s" "$work/calls" "$work/out" || fail "copy: a secret appeared in a command or the log"
done
# The next hour there is nothing new: the store is asked once, and nothing else happens.
: > "$work/calls"; copy || fail "copy again: $(cat "$work/out")"
[ "$(grep -c "^restic" "$work/calls")" = 1 ] || fail "copy again: asked the store for more"
! grep -qE "^index|pg_restore" "$work/calls" || fail "copy again: did $(cat "$work/calls")"
echo 9999999999999999 > "$work/snapshot_id"; copy || fail "a newer backup: $(cat "$work/out")"
grep -q "^index 9999999999999999 " "$work/calls" || fail "a newer backup is not copied"

# Cut off or broken anywhere: it isn't noted as complete, and the next run completes it.
for broken in pictures_fail pg_restore_fails index_fails; do
  standby; touch "$work/$broken"
  if copy; then fail "$broken: success"; fi
  unnoted "$broken"
  grep -q "/fail\"$" "$work/pings" || fail "$broken: nobody is told"
  case "$broken" in
    pictures_fail) untouched "$broken" ;;
    pg_restore_fails) ! grep -q '^index' "$work/calls" || fail "$broken: went on to the index" ;;
  esac
  rm "${work:?}/${broken:?}"; copy || fail "$broken: the next run failed: $(cat "$work/out")"
  grep -q abcdef0123456789 "$work/checkout/data/standby.json" || fail "$broken: not completed by the next run"
done
for name in postgres.dump manifest.txt; do
  standby; : > "$work/repo/current/$name"
  if copy; then fail "an empty $name: success"; fi
  untouched "an empty $name"; unnoted "an empty $name"
  standby; mv "$work/repo/current/$name" "$work/repo/current/elsewhere"
  if copy; then fail "no $name: success"; fi
  untouched "no $name"; unnoted "no $name"
done

# Refused before anything changes: another version here or there, another kind of index, no backup.
refused() { # what, text
  if copy; then fail "$1: success"; fi
  grep -q -- "$2" "$work/out" || fail "$1: message is $(cat "$work/out")"
  untouched "$1"; unnoted "$1"
}
standby; echo 11 > "$work/migrations"; refused "an older version here" "deploy the same version on both"
standby; echo 13 > "$work/migrations"; refused "a newer version here" "deploy the same version on both"
standby; echo "qdrant artwork_embeddings_new 5" >> "$work/repo/current/manifest.txt"; refused "a new model there" "no artwork_embeddings_new"
standby; touch "$work/no_snapshot"; refused "no backup there" "can't find a backup"
standby; echo "--help" > "$work/snapshot_id"; refused "a strange id" "unexpected answer from restic"
# A server that lost its data still makes backups. They must not replace what may be the best copy left.
manifest_says() { # table, count (none: the line is missing)
  sed -i.bak "/^pg public.$1 /d" "$work/repo/current/manifest.txt"
  [ -z "$2" ] || echo "pg public.$1 $2" >> "$work/repo/current/manifest.txt"
}
for table in artworks api_keys; do
  for count in 0 "" x; do
    standby; manifest_says "$table" "$count"; refused "$table '$count' there" "has ${count:-no} $table: the copy here stays"
    if run copy STANDBY_INDEX="$work/bin/index" ALLOW_FEWER_ARTWORKS=1; then fail "$table '$count' there: allowed"; fi
    untouched "$table '$count' there, fewer allowed"
  done
done
standby; manifest_says artworks 49; refused "fewer than half the artworks" "only 49 artworks, and there are 100 here"
run copy STANDBY_INDEX="$work/bin/index" ALLOW_FEWER_ARTWORKS=1 || fail "fewer artworks on purpose: $(cat "$work/out")"
grep -q abcdef0123456789 "$work/checkout/data/standby.json" || fail "fewer artworks on purpose: not copied"
standby; manifest_says artworks 50; copy || fail "half the artworks: $(cat "$work/out")"
# The database is whole, but the folder of gallery pictures there is empty or has lost most of them.
standby; find "$work/repo/current/pictures" -type f -delete; refused "no pictures there" "only 0 gallery pictures, and there are 1 here"
run copy STANDBY_INDEX="$work/bin/index" ALLOW_FEWER_PICTURES=1 || fail "fewer pictures on purpose: $(cat "$work/out")"
[ -z "$(ls "$work/checkout/data/images/gallery")" ] || fail "fewer pictures on purpose: still here"
standby; touch "$work/checkout/data/images/gallery/b.jpg" "$work/checkout/data/images/gallery/c.jpg"
if copy; then fail "one picture of three: success"; fi
grep -q "only 1 gallery pictures, and there are 3 here" "$work/out" || fail "one picture of three: message is $(cat "$work/out")"
standby; touch "$work/ls_fails"; refused "pictures can't be listed" "can't list the gallery pictures"; rm "${work:?}/ls_fails"
standby; rm -r "${work:?}/checkout/data/images/gallery"; copy || fail "a standby without pictures: $(cat "$work/out")"
standby; echo 0 > "$work/artworks_here"; copy || fail "a standby without artworks: $(cat "$work/out")"

# The monitor stays red while pictures are missing, or when our own server makes no backups any more.
# One night that it was off is normal.
hours_ago() { "$python" -c 'import sys, time; print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600 * int(sys.argv[1]))))' "$1"; }
told() { [ "$(sed 's/.*fake-ping-id//' "$work/pings" | tr -d '\n')" = "$2" ] || fail "$1: pings are $(cat "$work/pings")"; }
standby; echo 2 > "$work/failed_pictures"
if copy; then fail "failed pictures: success"; fi
: > "$work/calls"; if copy; then fail "failed pictures, an hour later: success"; fi
grep -q "2 pictures could not be indexed" "$work/out" || fail "failed pictures: message is $(cat "$work/out")"
! grep -qE "^index|pg_restore" "$work/calls" || fail "failed pictures: copied everything again"
told "failed pictures" '/fail"/fail"'
rm "${work:?}/failed_pictures"; echo 9999999999999999 > "$work/snapshot_id"
copy || fail "failed pictures, the next backup: $(cat "$work/out")"
told "failed pictures, then none" '/fail"/fail""'
standby; hours_ago 51 > "$work/snapshot_time"; copy && copy || fail "one missed night: $(cat "$work/out")"
told "one missed night" '""'
standby; hours_ago 54 > "$work/snapshot_time"
if copy; then fail "no new backups: success"; fi
if copy; then fail "no new backups, an hour later: success"; fi
grep -q "54 hours old" "$work/out" || fail "no new backups: message is $(cat "$work/out")"
grep -q abcdef0123456789 "$work/checkout/data/standby.json" || fail "no new backups: an old one is better than an older one"
told "no new backups" '/fail"/fail"'

# It replaces the databases, so never on a server that isn't the standby. Nor does a standby save its copy.
for value in "" "STANDBY=false" "STANDBY=" "#STANDBY=true"; do
  standby; sed -i.bak '/^STANDBY/d' "$work/checkout/.env"; echo "$value" >> "$work/checkout/.env"
  refused "a server with '$value'" "not the standby"
  ! grep -q "^restic" "$work/calls" || fail "a server with '$value': asked the store"
done
standby
if run backup; then fail "a standby saves its copy as a backup"; fi
grep -q "only holds a copy" "$work/out" || fail "a standby's backup: message is $(cat "$work/out")"

# 11h. Our own server wakes InstaBox once the backup is saved. Asleep or not, the backup is a success.
setup; echo "STANDBY_URL=https://standby.example" >> "$work/home/.config/artlens-backup.env"
run backup || fail "wake: $(cat "$work/out")"
[ "$(grep -E '^restic backup|standby.example' "$work/calls" | cut -d' ' -f1 | tr '\n' ' ')" = "restic curl " ] || fail "wake: not once after the backup"
touch "$work/standby_asleep"; run backup || fail "wake: no answer fails the backup"
grep -q "could not wake" "$work/out" || fail "wake: silent"
setup; echo 'STANDBY_URL=https://standby.example/x -o /tmp/pwn' >> "$work/home/.config/artlens-backup.env"
if run backup; then fail "wake: a strange address is accepted"; fi
}

part_units() {
# 12. The units: placeholders filled at install, secrets from the env file only, timers point right.
unit="$here/instabox/artlens-backup@.service"
grep -q "^EnvironmentFile=" "$unit" && fail "unit: EnvironmentFile parses the secrets differently from backup.sh"
grep -q "^ExecStart=@DIR@/infra/instabox/backup.sh %i$" "$unit" || fail "unit: ExecStart"
grep -qE "^(Environment=.*(PASSWORD|KEY)|.*(b2|s3):)" "$unit" && fail "unit: a secret in the unit"
grep -q "^Unit=artlens-backup@backup.service$" "$here/instabox/artlens-backup.timer" || fail "timer: backup unit"
grep -q "^Persistent=true$" "$here/instabox/artlens-backup.timer" || fail "timer: not persistent"
grep -q "^Unit=artlens-backup@verify.service$" "$here/instabox/artlens-backup-verify.timer" || fail "verify timer: unit"

# A missed copy is made up too, as a missed backup is; but nothing runs so often that InstaBox can't fall
# asleep after its 30 quiet minutes, or wakes it.
copy_timer="$here/instabox/artlens-copy.timer"
grep -q "^Unit=artlens-backup@copy.service$" "$copy_timer" && grep -q "^Persistent=true$" "$copy_timer" || fail "copy timer: unit"
grep -q "^OnCalendar=\*-\*-\* \*:20:00 UTC$" "$copy_timer" || fail "copy timer: not once an hour"
grep -q "^WakeSystem=" "$copy_timer" && fail "copy timer: wakes the machine"

grep -q "^Environment=BACKUP_TRIES=[2-5]$" "$unit" || fail "unit: a failed backup is not tried again"
grep -q "^Restart=" "$unit" && fail "unit: Restart= would repeat the drill too"
grep -q "^TimeoutStartSec=6h$" "$unit" || fail "unit: no room for the tries and waits"
}

parts=(part_backup part_refusals part_one_run part_verify part_restore part_locks part_tries part_time_limit part_leftovers part_copy part_units)
pids=()
for part in "${parts[@]}"; do
  mkdir -p "$top/$part/repo"; ln -s "$work/bin" "$top/$part/bin"
  # Not in an "if" or before "||": set -e must still end a part at an unexpected error.
  (work="$top/$part"; "$part"; exit "$((failures > 0))") > "$top/$part.log" 2>&1 & pids+=("$!")
done
for i in "${!parts[@]}"; do
  wait "${pids[$i]}" || { failures=$((failures + 1)); echo "${parts[$i]} failed:"; }
  cat "$top/${parts[$i]}.log"
done

if [ "$failures" -gt 0 ]; then echo "$failures part(s) failed"; exit 1; fi
echo "backup: all checks passed"
