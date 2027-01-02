#!/usr/bin/env bash
# Nightly encrypted backups of Postgres and Qdrant to Backblaze B2 with restic, and a restore
# drill that proves they work (#28). docs/instabox.md ("Nightly backups") sets it up.
#
#   backup.sh init      create the restic repository (once)
#   backup.sh backup    dump Postgres, snapshot every Qdrant collection, send both to B2, prune
#   backup.sh verify    restore the newest backup into throwaway containers and compare counts
#   backup.sh restore   restore the newest backup over the LIVE databases (asks first)
#   backup.sh copy      InstaBox as a standby (#711): take over what our own server's newest backup changed
#
# restic encrypts on this machine, so B2 only ever stores ciphertext. Settings come from the
# environment or BACKUP_ENV_FILE (mode 600, outside git): RESTIC_REPOSITORY, RESTIC_PASSWORD,
# and the storage key: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY for B2's S3-compatible API (an
# s3: repository, which restic recommends for B2), or B2_ACCOUNT_ID / B2_ACCOUNT_KEY for a b2:
# one. Optionally AWS_DEFAULT_REGION and BACKUP_PING_URL (a healthchecks.io-style URL
# pinged on success, and with /fail on failure) and STANDBY_URL (see wake_standby). Secrets never go
# on a command line or into the log.
set -euo pipefail
umask 077

SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
DOCKER=${DOCKER:-docker}
CURL=${CURL:-curl}
RESTIC=${RESTIC:-restic}
PYTHON=${PYTHON:-python3}
SYSTEMCTL=${SYSTEMCTL:-systemctl}
STANDBY_INDEX=${STANDBY_INDEX:-.venv/bin/python -m artlens_ai.standby_copy}
API_SERVICE=${API_SERVICE:-artlens-api}
ENV_FILE=${ENV_FILE:-.env}
BACKUP_ENV_FILE=${BACKUP_ENV_FILE:-$HOME/.config/artlens-backup.env}
STAGING_DIR=${STAGING_DIR:-/var/tmp/artlens-backup}
MIN_FREE_MB=${MIN_FREE_MB:-2048}
MAX_AGE_HOURS=${MAX_AGE_HOURS:-36}
ALARM_AGE_HOURS=${ALARM_AGE_HOURS:-52}   # copy: one night without a backup is normal, two are not (48 h and the tries)
MAX_REPO_MB=${MAX_REPO_MB:-8192}   # B2's free tier is 10 GB; leave room for kept prior versions
WAIT_SECONDS=${WAIT_SECONDS:-2}
ATTEMPTS=${ATTEMPTS:-60}
SNAPSHOT_TRIES=${SNAPSHOT_TRIES:-3}
BACKUP_TRIES=${BACKUP_TRIES:-1}                     # the systemd unit sets more, for the backup only
RETRY_SECONDS=${RETRY_SECONDS:-900}
LOCK_WAIT_SECONDS=${LOCK_WAIT_SECONDS:-3600}        # how long to wait for another run on this machine
REPO_LOCK_CHECKS=${REPO_LOCK_CHECKS:-8}             # 7 waits of 5 minutes: a dead lock is stale after 30
REPO_LOCK_SECONDS=${REPO_LOCK_SECONDS:-300}
HOST_TAG=artlens
TAG=artlens-nightly
CONTAINER_DUMP=/tmp/artlens-backup.dump
SNAPSHOT_NOTE="$STAGING_DIR/live-snapshot"   # a line "collection name" per snapshot not yet deleted, for the next run

# What the EXIT trap cleans up. Global: the trap runs after the command's function returns.
CLEAN_PATHS=()
CONTAINERS=()
LIVE_SNAPSHOT=""     # "url header collection name" of a Qdrant snapshot not yet deleted
NETWORK=""
PING=no
REPO_SHARED=no       # yes: another program holds a lock that allows all but an exclusive one
SAVED_NOT_PRUNED=111 # exit status; restic, curl and docker don't use it

log() { echo "backup: $*"; }
die() { echo "backup: $*" >&2; exit 1; }

cleanup() {
  local status=$? url header coll snap
  trap '' TERM   # a second signal must not cut this short
  if [ -n "$LIVE_SNAPSHOT" ]; then
    read -r url header coll snap <<<"$LIVE_SNAPSHOT"
    if $CURL -fsS -m 60 -H "@$header" -X DELETE "$url/collections/$coll/snapshots/$snap" >/dev/null 2>&1; then
      forget_snapshot "$coll" "$snap"
    fi
  fi
  if [ "${#CONTAINERS[@]}" -gt 0 ]; then $DOCKER rm -fv "${CONTAINERS[@]}" >/dev/null 2>&1 || true; fi
  if [ -n "$NETWORK" ]; then $DOCKER network rm "$NETWORK" >/dev/null 2>&1 || true; fi
  if [ "${#CLEAN_PATHS[@]}" -gt 0 ]; then rm -rf -- "${CLEAN_PATHS[@]}"; fi
  if [ "$PING" = yes ] && [ "$status" -ne 0 ]; then ping_monitor /fail; fi
}
trap cleanup EXIT
# systemd's time limit. Without this, the EXIT trap would see the status of the last command, maybe 0.
trap 'exit 143' TERM

# The value of KEY in an env file, without running the file as shell code. One pair of
# surrounding quotes is removed, as systemd and Compose do.
env_value() {
  local v
  v=$(grep -E "^$2=" "$1" | tail -n 1 | cut -d= -f2- || true)
  if [[ $v =~ ^\"(.*)\"$ || $v =~ ^\'(.*)\'$ ]]; then v=${BASH_REMATCH[1]}; fi
  printf '%s' "$v"
}

load_backup_env() {
  local key
  if [ -f "$BACKUP_ENV_FILE" ]; then
    # shellcheck disable=SC2012 # one known path; ls -ln is the portable way to read its mode
    [ -O "$BACKUP_ENV_FILE" ] && [ "$(ls -ln "$BACKUP_ENV_FILE" | cut -c5-10)" = "------" ] \
      || die "$BACKUP_ENV_FILE must be yours and readable by you alone (chmod 600)"
    for key in RESTIC_REPOSITORY RESTIC_PASSWORD AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION \
        B2_ACCOUNT_ID B2_ACCOUNT_KEY BACKUP_PING_URL STANDBY_URL; do
      if [ -z "${!key:-}" ]; then
        export "$key=$(env_value "$BACKUP_ENV_FILE" "$key")"
      fi
    done
  fi
  for key in RESTIC_REPOSITORY RESTIC_PASSWORD; do
    [ -n "${!key:-}" ] || die "$key is not set (in $BACKUP_ENV_FILE or the environment)"
  done
  if [ -n "${BACKUP_PING_URL:-}" ] && ! [[ $BACKUP_PING_URL =~ ^https://[A-Za-z0-9._~:/?\&=%-]+$ ]]; then
    die "BACKUP_PING_URL must be a plain https:// URL"
  fi
  if [ -n "${STANDBY_URL:-}" ] && ! [[ $STANDBY_URL =~ ^https://[A-Za-z0-9.-]+$ ]]; then
    die "STANDBY_URL must be https://<host>"
  fi
  local needed=()
  case "$RESTIC_REPOSITORY" in
    s3:*) needed=(AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY) ;;
    b2:*) needed=(B2_ACCOUNT_ID B2_ACCOUNT_KEY) ;;
  esac
  if [ "${#needed[@]}" -gt 0 ]; then
    for key in "${needed[@]}"; do
      [ -n "${!key:-}" ] || die "$key is not set (in $BACKUP_ENV_FILE or the environment)"
    done
  fi
}

# The staging folder holds secrets and plaintext dumps, so it must be a real folder that is ours
# and closed to everyone else; one made by another user under /var/tmp is refused.
staging_dir() {
  # shellcheck disable=SC2174 # only the staging folder itself needs 700; the check below enforces it
  mkdir -p -m 700 -- "$STAGING_DIR"
  # shellcheck disable=SC2012 # one known path; ls -ldn is the portable way to read its mode
  [ -d "$STAGING_DIR" ] && [ ! -L "$STAGING_DIR" ] && [ -O "$STAGING_DIR" ] \
    && [ "$(ls -ldn "$STAGING_DIR" | cut -c1-10)" = "drwx------" ] \
    || die "$STAGING_DIR must be a folder of yours with mode 700"
}

# One run at a time: backup, verify and restore share the staging folder and restic's locks.
# flock on fd 9: the kernel drops the lock when this shell exits, however it exits.
take_lock() { # seconds to wait for a run that is active
  staging_dir
  exec 9>>"$STAGING_DIR/lock"
  if ! $PYTHON -I -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)' 2>/dev/null; then
    [ "$1" -gt 0 ] || die "another backup run is active"
    log "another backup run is active; waiting for it, $(( $1 / 60 )) minutes at most"
    $PYTHON -I -c '
import fcntl, signal, sys
signal.signal(signal.SIGALRM, lambda *_: sys.exit(1))
signal.alarm(int(sys.argv[1]))
fcntl.flock(9, fcntl.LOCK_EX)' "$1" 2>/dev/null || die "another backup run is active, still"
  fi
  tidy_leftovers
}

# A power cut or a kill skips the EXIT trap. This removes what such a run of this script left: its
# copies of the data and keys, and the drill's containers. Only these names, and only under the lock,
# so never a run that is active and never a pre-restore-*.dump, which the owner deletes by hand.
tidy_leftovers() {
  local name ids
  for name in current restore backup-header verify-header restore-header ping.conf; do
    rm -rf -- "${STAGING_DIR:?}/$name"
  done
  ids=$($DOCKER ps -aq --filter 'name=^/?artlens-verify-(pg|qdrant)-[0-9]+$' 2>/dev/null) || ids=""
  # shellcheck disable=SC2086 # one id per word
  if [ -n "$ids" ]; then $DOCKER rm -fv $ids >/dev/null 2>&1 || log "could not remove an old drill's containers"; fi
  ids=$($DOCKER network ls -q --filter 'name=^artlens-verify-[0-9]+$' 2>/dev/null) || ids=""
  # shellcheck disable=SC2086
  if [ -n "$ids" ]; then $DOCKER network rm $ids >/dev/null 2>&1 || log "could not remove an old drill's network"; fi
}

# The same for snapshots inside Qdrant. The note of one that Qdrant doesn't delete stays for the next run.
tidy_snapshots() { # url header
  local coll snap code kept=""
  [ -f "$SNAPSHOT_NOTE" ] || return 0
  while read -r coll snap; do
    (valid_name "$coll"; valid_name "$snap") 2>/dev/null || continue
    code=$($CURL -sS -m 60 -o /dev/null -w '%{http_code}' -H "@$2" -X DELETE "$1/collections/$coll/snapshots/$snap" </dev/null) || true
    case "$code" in
      200|404) ;;
      *) log "qdrant: could not delete an old snapshot of $coll; the next backup tries again"
         kept+="$coll $snap"$'\n' ;;
    esac
  done < "$SNAPSHOT_NOTE"
  write_note "$kept"
}

# Replaces the note in one step, so a power cut leaves the old one or the new one.
write_note() { # its lines
  if [ -z "$1" ]; then rm -f -- "$SNAPSHOT_NOTE"; return 0; fi
  printf '%s' "$1" > "$SNAPSHOT_NOTE.new"
  mv -f -- "$SNAPSHOT_NOTE.new" "$SNAPSHOT_NOTE"
}

forget_snapshot() { # collection name
  local rest
  rest=$(grep -vxF -- "$1 $2" "$SNAPSHOT_NOTE" 2>/dev/null) || rest=""
  write_note "${rest:+$rest$'\n'}"
}

# The ping URL goes to curl on standard input, never as an argument.
ping_monitor() {
  if [ -z "${BACKUP_PING_URL:-}" ]; then
    log "BACKUP_PING_URL is not set: nobody is told when backups fail or stop"
    return 0
  fi
  printf 'url = "%s%s"\n' "$BACKUP_PING_URL" "$1" \
    | $CURL -fsS -m 10 --retry 3 -o /dev/null -K - || log "could not reach the monitor"
}

is_standby() { [ "$(env_value "$ENV_FILE" STANDBY)" = true ]; }

# What galleries uploaded: the only pictures that can't be downloaded again. Never data/contributions:
# visitors are promised that the photos they send reach no backup (#494).
gallery_pictures() {
  local data
  data=$(env_value "$ENV_FILE" DATA_DIR)
  echo "${data:-data}/images/gallery"
}

# InstaBox sleeps until someone asks it something. One request after each backup wakes it, and its timer
# then fetches that backup. Any answer will do; no answer is no reason to call the backup failed.
wake_standby() {
  [ -n "${STANDBY_URL:-}" ] || return 0
  $CURL -sS -m 60 -o /dev/null "$STANDBY_URL/health" || log "could not wake the standby; it copies when it is next awake"
}

compose() { $DOCKER compose --env-file "$ENV_FILE" -f infra/docker-compose.yml "$@"; }

# Qdrant's API key goes to curl in a header file, never as an argument.
qdrant_header() {
  local key
  key=$(env_value "$ENV_FILE" QDRANT_API_KEY)
  [[ $key =~ ^[[:graph:]]+$ ]] || die "QDRANT_API_KEY in $ENV_FILE is missing or has spaces or line breaks"
  printf 'api-key: %s\n' "$key" > "$1"
}

live_qdrant_url() {
  local port
  port=$(env_value "$ENV_FILE" QDRANT_PORT)
  echo "http://127.0.0.1:${port:-6333}"
}

json() { $PYTHON -I -c "import json,sys; d=json.load(sys.stdin); $1"; }

valid_name() { [[ $1 =~ ^[A-Za-z0-9_.-]+$ && $1 != *..* ]] || die "unexpected name from Qdrant: $1"; }

# The newest backup's size in MB (0 if there's none yet).
latest_size_mb() {
  $RESTIC stats latest --host "$HOST_TAG" --tag "$TAG" --mode restore-size --json 2>/dev/null \
    | json 'print(d["total_size"] // 1048576)' 2>/dev/null || echo 0
}

check_free_space() { # MB needed
  local free need=$1
  [ "$need" -ge "$MIN_FREE_MB" ] || need=$MIN_FREE_MB
  free=$(df -Pm "$STAGING_DIR" | awk 'NR==2 {print $4}')
  [ "$free" -ge "$need" ] || die "only ${free} MB free under $STAGING_DIR; need $need MB"
}

fresh_dir() { rm -rf -- "$1"; mkdir -p -- "$1"; }

COUNTS_SQL="SELECT format('SELECT %L || '' '' || count(*) FROM %I.%I', schemaname || '.' || tablename, schemaname, tablename) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1 \\gexec"

# Exact row counts for every user table: "pg <schema.table> <count>".
pg_counts() {
  printf '%s\n' "$COUNTS_SQL" \
    | "$@" sh -c 'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
    | sed 's/^/pg /'
}

qdrant_collections() { # url header
  $CURL -fsS -m 60 -H "@$2" "$1/collections" | json 'print("\n".join(c["name"] for c in d["result"]["collections"]))'
}

qdrant_count() { # url header collection
  $CURL -fsS -m 300 -H "@$2" -H 'Content-Type: application/json' -X POST -d '{"exact": true}' \
    "$1/collections/$3/points/count" | json 'print(d["result"]["count"])'
}

do_init() {
  load_backup_env
  if $RESTIC cat config >/dev/null 2>&1; then
    log "the repository already exists"
  else
    $RESTIC init
  fi
}

# Postgres: one REPEATABLE READ transaction exports its snapshot; pg_dump uses that snapshot,
# and the row counts are taken in the same transaction, so they match the dump exactly even
# while the API keeps writing.
dump_postgres() { # folder
  local dir=$1 user db
  user=$(compose exec -T postgres sh -c 'echo "$POSTGRES_USER"')
  db=$(compose exec -T postgres sh -c 'echo "$POSTGRES_DB"')
  [ -n "$user" ] && [ -n "$db" ] || die "could not read the Postgres user and database"
  compose exec -T postgres sh -c 'pg_dumpall -U "$POSTGRES_USER" --globals-only' > "$dir/postgres-globals.sql"
  {
    echo "meta postgres_user $user"
    echo "meta postgres_db $db"
    {
      echo "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;"
      echo "SELECT pg_export_snapshot() AS snap \\gset"
      echo "\\setenv SNAP :snap"
      echo "\\! pg_dump -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -Fc --snapshot=\"\$SNAP\" -f $CONTAINER_DUMP"
      echo "$COUNTS_SQL"
      echo "COMMIT;"
    } | compose exec -T postgres sh -c 'psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
      | sed 's/^/pg /'
  } > "$dir/manifest.txt"
  compose exec -T postgres sh -c "cat $CONTAINER_DUMP; rm -f $CONTAINER_DUMP" > "$dir/postgres.dump"
  [ -s "$dir/postgres.dump" ] || die "pg_dump wrote nothing"
}

# Qdrant: count, snapshot, count again. If points changed meanwhile, the snapshot is thrown away
# and taken again, so the manifest always matches what the snapshot holds.
snapshot_collection() { # url header collection folder
  local url=$1 header=$2 coll=$3 dir=$4 before after snap try
  for ((try = 1; try <= SNAPSHOT_TRIES; try++)); do
    before=$(qdrant_count "$url" "$header" "$coll")
    snap=$($CURL -fsS -m 1800 -H "@$header" -X POST "$url/collections/$coll/snapshots?wait=true" | json 'print(d["result"]["name"])')
    valid_name "$snap"
    LIVE_SNAPSHOT="$url $header $coll $snap"
    echo "$coll $snap" >> "$SNAPSHOT_NOTE"
    sync "$SNAPSHOT_NOTE" 2>/dev/null || true   # on the disk before a power cut
    after=$(qdrant_count "$url" "$header" "$coll")
    if [ "$before" = "$after" ]; then
      $CURL -fsS -m 1800 -H "@$header" -o "$dir/$coll.snapshot" "$url/collections/$coll/snapshots/$snap"
    fi
    $CURL -fsS -m 60 -H "@$header" -X DELETE "$url/collections/$coll/snapshots/$snap" >/dev/null
    LIVE_SNAPSHOT=""
    forget_snapshot "$coll" "$snap"
    if [ "$before" = "$after" ]; then
      echo "qdrant $coll $after" >> "$dir/../manifest.txt"
      return 0
    fi
    log "qdrant: $coll changed during its snapshot ($before -> $after points); trying again"
  done
  die "qdrant: $coll kept changing; no consistent snapshot after $SNAPSHOT_TRIES tries"
}

# The nightly run: a server that has just started may have no internet or no Postgres yet. Each try is
# a process of its own and holds no lock in between; the monitor hears of a failure only after the last.
# Once the backup is saved, the next tries only prune.
backup_with_retries() {
  load_backup_env   # wrong settings fail at once
  PING=yes
  local try saved=no status
  for ((try = 1; try <= BACKUP_TRIES; try++)); do
    status=0
    BACKUP_TRIES=1 LAST_TRY=no PRUNE_ONLY=$saved bash "$SELF" backup || status=$?
    [ "$status" -ne 0 ] || return 0
    [ "$status" -ne "$SAVED_NOT_PRUNED" ] || saved=yes
    log "try $try of $BACKUP_TRIES failed"
    if [ "$try" -lt "$BACKUP_TRIES" ]; then sleep "$RETRY_SECONDS"; fi
  done
  [ "$saved" = no ] || die "the backup is saved, but old ones could not be pruned in $BACKUP_TRIES tries"
  die "no backup after $BACKUP_TRIES tries"
}

not_pruned() { log "the backup is saved, but pruning failed" >&2; exit "$SAVED_NOT_PRUNED"; }

do_backup() {
  ! is_standby || die "this server only holds a copy (STANDBY=true in $ENV_FILE); there is nothing of its own to save"
  load_backup_env
  PING=${LAST_TRY:-yes}   # before the wait, so that a run which never gets its turn is reported too
  take_lock "$LOCK_WAIT_SECONDS"
  local run="$STAGING_DIR/current" header="$STAGING_DIR/backup-header" url names name started
  local keep=(--host "$HOST_TAG" --tag "$TAG" --keep-daily 7 --keep-weekly 4)
  if [ "${PRUNE_ONLY:-no}" = yes ]; then
    open_repo
    log "restic: pruning again"
    # "forget --prune" prunes only if it forgets something, and the try before may have done that.
    { $RESTIC forget "${keep[@]}" && $RESTIC prune; } || not_pruned
    ping_monitor ""
    return 0
  fi
  CLEAN_PATHS+=("$run" "$header")
  qdrant_header "$header"
  url=$(live_qdrant_url)
  tidy_snapshots "$url" "$header"   # first: it may be what fills the disk
  open_repo
  # Peak: the staged files plus one collection's snapshot inside Qdrant, about twice the backup.
  check_free_space $(( 2 * $(latest_size_mb) + 1024 ))
  fresh_dir "$run"; mkdir -p "$run/qdrant" "$run/pictures"
  started=$(date +%s)

  log "postgres: dumping"
  dump_postgres "$run"

  # After the dump, so that no artwork in it lacks its picture.
  if [ -d "$(gallery_pictures)" ]; then cp -R "$(gallery_pictures)/." "$run/pictures/"; fi

  names=$(qdrant_collections "$url" "$header")
  [ -n "$names" ] || die "qdrant has no collections; refusing to save an empty backup"
  for name in $names; do
    valid_name "$name"
    log "qdrant: $name"
    snapshot_collection "$url" "$header" "$name" "$run/qdrant"
  done
  $CURL -fsS -m 60 -H "@$header" "$url/aliases" > "$run/qdrant/aliases.json"

  log "restic: saving"
  $RESTIC backup --host "$HOST_TAG" --tag "$TAG" "$run"
  wake_standby
  log "restic: pruning (7 daily, 4 weekly)"
  $RESTIC forget "${keep[@]}" --prune || not_pruned
  log "done in $(( $(date +%s) - started )) s"
  ping_monitor ""
}

# Python: the age in seconds of a time as restic writes it.
AGE_PY='
import calendar, json, os, re, socket, sys, time
def age(text):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|([+-])(\d\d):(\d\d))$", text)
    t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    if m.group(3):
        off = int(m.group(4)) * 3600 + int(m.group(5)) * 60
        t -= off if m.group(3) == "+" else -off
    return time.time() - t
'

# For each lock a line "busy|free exclusive|shared". Busy: the process that made it seems to live, on this
# machine, whoever runs it. After a reboot that can be any program, the API included, and "restic unlock"
# would send it SIGHUP to find out, which ends it. Past 30 minutes restic goes by the lock's age alone.
# A lock that can't be read may be such a one, so it counts as busy.
lock_states() { # lock ids
  local id
  for id in $1; do
    $RESTIC cat lock "$id" --no-lock -q 2>/dev/null | $PYTHON -I -c "$AGE_PY"'
lock = json.load(sys.stdin)
state = "free"
if lock["hostname"] == socket.gethostname() and age(lock["time"]) <= 1800:
    try:
        os.kill(lock["pid"], 0)
        state = "busy"
    except ProcessLookupError:
        pass
    except OSError:  # it lives, but belongs to another user
        state = "busy"
print(state, "exclusive" if lock["exclusive"] else "shared")' 2>/dev/null || echo "busy exclusive"
  done
}

# Opens the repository and clears the locks a power cut left. An exclusive one (from a prune or a check)
# would stop everything, a shared one only the next prune or check. "restic unlock" removes only stale
# locks: their process is gone, or they are older than 30 minutes. So this waits a little longer than
# that for an exclusive lock. With only shared ones it goes on: a backup is worth more than a prune.
open_repo() {
  local locks states try
  for ((try = 1; ; try++)); do
    # "list locks" needs no lock itself, so if it fails, it is not because of one.
    locks=$($RESTIC list locks --no-lock -q) \
      || die "can't open the restic repository; restic says why above: no internet, a wrong password or key, or no repository here yet (run: backup.sh init)"
    [ -n "$locks" ] || return 0
    states=$(lock_states "$locks")
    if [[ $states != *busy* ]]; then
      log "restic: removing locks that a run left behind"
      $RESTIC unlock || log "restic: unlock failed"
      locks=$($RESTIC list locks --no-lock -q) || die "lost the connection to the restic repository"
      [ -n "$locks" ] || return 0
      states=$(lock_states "$locks")
    fi
    if [[ $states != *exclusive* ]]; then
      log "restic: another program uses the repository; going on, but it can't be pruned until that ends"
      REPO_SHARED=yes
      return 0
    fi
    [ "$try" -lt "$REPO_LOCK_CHECKS" ] || break
    log "restic: the repository is locked; looking again in $REPO_LOCK_SECONDS s"
    sleep "$REPO_LOCK_SECONDS"
  done
  die "the restic repository is locked by another run that is still active (the password is right); try again later"
}

# Fails if the newest backup is older than MAX_AGE_HOURS, so a drill never passes on stale data.
check_latest_age() {
  local age
  age=$($RESTIC snapshots --host "$HOST_TAG" --tag "$TAG" --latest 1 --json | $PYTHON -I -c "$AGE_PY"'
snaps = json.load(sys.stdin)
print(int(age(snaps[-1]["time"]) // 3600) if snaps else -1)')
  [ "$age" -ge 0 ] || die "there is no backup yet"
  [ "$age" -le "$MAX_AGE_HOURS" ] || die "the newest backup is $age hours old (limit $MAX_AGE_HOURS): are the nightly runs failing?"
}

# Fails (and so pings /fail) when the stored, encrypted data nears B2's free 10 GB, well before
# uploads start failing at the cap.
check_repo_size() {
  local mb
  mb=$($RESTIC stats --mode raw-data --json | json 'print(d["total_size"] // 1048576)')
  log "repository holds $mb MB (limit $MAX_REPO_MB MB)"
  [ "$mb" -le "$MAX_REPO_MB" ] || die "the repository holds $mb MB, over $MAX_REPO_MB MB: B2's free 10 GB is close (docs/instabox.md, section 13)"
}

# Restores the newest backup into $STAGING_DIR/restore and prints the folder with manifest.txt.
restore_files() { # more arguments for restic
  local target="$STAGING_DIR/restore" manifest
  fresh_dir "$target"
  $RESTIC restore latest --host "$HOST_TAG" --tag "$TAG" "$@" --target "$target" >&2
  manifest=$(find "$target" -type f -name manifest.txt -path '*/current/*' | head -n 1)
  [ -n "$manifest" ] || die "the newest backup has no manifest.txt"
  dirname "$manifest"
}

# Loads a restored backup into Postgres and Qdrant. $1: folder, $2: qdrant url, $3: header file,
# then the command that runs a shell inside the Postgres container.
load_backup() {
  local dir=$1 url=$2 header=$3 file name; shift 3
  # Roles first. "Already exists" errors are expected for the superuser; psql reports them and goes on.
  "$@" sh -c 'psql -X -q -U "$POSTGRES_USER" -d postgres' < "$dir/postgres-globals.sql" >/dev/null
  # One transaction: a failure leaves the database as it was, never half restored.
  "$@" sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --single-transaction' < "$dir/postgres.dump"
  for file in "$dir"/qdrant/*.snapshot; do
    name=$(basename "$file" .snapshot); valid_name "$name"
    log "qdrant: loading $name"
    $CURL -fsS -m 1800 -H "@$header" -X POST -F "snapshot=@$file" \
      "$url/collections/$name/snapshots/upload?wait=true&priority=snapshot" >/dev/null
  done
}

wait_for() { # description, command...
  local i
  for ((i = 0; i < ATTEMPTS; i++)); do
    if "${@:2}" >/dev/null 2>&1; then return 0; fi
    sleep "$WAIT_SECONDS"
  done
  die "$1 did not start"
}

do_verify() {
  load_backup_env
  PING=yes
  take_lock "$LOCK_WAIT_SECONDS"
  open_repo
  check_latest_age
  # Peak: the restored files, Qdrant's upload copy and the recovered collections: three times.
  check_free_space $(( 3 * $(latest_size_mb) + 1024 ))
  local dir pg_image qd_image pg qd port url header="$STAGING_DIR/verify-header" user db names name want got key
  pg="artlens-verify-pg-$$"; qd="artlens-verify-qdrant-$$"
  CLEAN_PATHS+=("$STAGING_DIR/restore" "$header")
  check_repo_size
  log "restic: checking 5% of the stored data"
  # check wants an exclusive lock, which a shared one refuses. It only reads, so it can do without.
  # At worst that is a false alarm, if the other lock ends and another machine prunes meanwhile.
  if [ "$REPO_SHARED" = yes ]; then $RESTIC check --read-data-subset 5% --no-lock; else $RESTIC check --read-data-subset 5%; fi
  dir=$(restore_files --exclude "$STAGING_DIR/current/pictures")   # the drill compares databases
  user=$(awk '$1 == "meta" && $2 == "postgres_user" {print $3}' "$dir/manifest.txt")
  db=$(awk '$1 == "meta" && $2 == "postgres_db" {print $3}' "$dir/manifest.txt")
  [[ $user =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ && $db =~ ^[A-Za-z_][A-Za-z0-9_]{0,62}$ ]] \
    || die "the manifest has no valid Postgres user or database"
  pg_image=$($DOCKER inspect --format '{{.Image}}' "$(compose ps -q postgres)")
  qd_image=$($DOCKER inspect --format '{{.Image}}' "$(compose ps -q qdrant)")

  # Throwaway copies, capped so a drill can't starve the live services. Postgres has no network
  # at all; Qdrant is alone on its own network and listens on 127.0.0.1 only. Its key is given
  # to docker alone, not exported to every other command.
  key=$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')
  printf 'api-key: %s\n' "$key" > "$header"
  CONTAINERS+=("$pg" "$qd")
  NETWORK="artlens-verify-$$"
  $DOCKER network create "$NETWORK" >/dev/null
  $DOCKER run -d --name "$pg" --network none --memory 1g --pids-limit 256 \
    --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add FOWNER --cap-add DAC_OVERRIDE \
    --security-opt no-new-privileges \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER="$user" -e POSTGRES_DB="$db" "$pg_image" >/dev/null
  QDRANT__SERVICE__API_KEY=$key $DOCKER run -d --name "$qd" --network "$NETWORK" -p 127.0.0.1::6333 \
    --memory 3g --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges \
    -e QDRANT__SERVICE__API_KEY -e QDRANT__TELEMETRY_DISABLED=true "$qd_image" >/dev/null
  port=$($DOCKER port "$qd" 6333/tcp | head -n 1 | awk -F: '{print $NF}')
  url="http://127.0.0.1:$port"
  wait_for "the throwaway Postgres" "$DOCKER" exec "$pg" sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" -h 127.0.0.1'
  wait_for "the throwaway Qdrant" "$CURL" -fsS -m 10 -H "@$header" "$url/collections"

  load_backup "$dir" "$url" "$header" "$DOCKER" exec -i "$pg"

  log "comparing counts with the backup's manifest"
  want=$(grep -E '^(pg|qdrant) ' "$dir/manifest.txt" | sort)
  names=$(qdrant_collections "$url" "$header")
  got=$({ pg_counts "$DOCKER" exec -i "$pg"
          for name in $names; do
            valid_name "$name"; echo "qdrant $name $(qdrant_count "$url" "$header" "$name")"
          done; } | sort)
  if [ "$want" != "$got" ]; then
    diff <(echo "$want") <(echo "$got") >&2 || true
    die "verify FAILED: the restored counts differ from the backup's manifest"
  fi
  log "verify passed: $(grep -c '^pg ' <<<"$want") tables and $(grep -c '^qdrant ' <<<"$want") collections match"
  ping_monitor ""
}

# Fails closed: without systemctl it can't tell, so it refuses unless told the API is stopped.
api_stopped() {
  if ! command -v "${SYSTEMCTL%% *}" >/dev/null 2>&1; then
    [ "${ALLOW_NO_SYSTEMCTL:-}" = 1 ] || die "can't check that $API_SERVICE is stopped (no systemctl); set ALLOW_NO_SYSTEMCTL=1 once it is"
  elif $SYSTEMCTL is-active --quiet "$API_SERVICE"; then
    die "$API_SERVICE is running; stop it first (sudo systemctl stop $API_SERVICE)"
  fi
}

do_restore() {
  load_backup_env
  take_lock 0
  local answer dir url header="$STAGING_DIR/restore-header" safety
  api_stopped
  check_free_space $(( 2 * $(latest_size_mb) + 1024 ))
  echo "This replaces the LIVE Postgres database and Qdrant collections with the newest backup."
  echo "Type 'restore artlens' to go on:"
  read -r answer || true
  [ "$answer" = "restore artlens" ] || die "not confirmed; nothing changed"
  api_stopped
  CLEAN_PATHS+=("$STAGING_DIR/restore" "$header")
  # A copy of the live database first, in case the backup turns out to be the wrong one. It is
  # plaintext user data: delete it once the restore is confirmed good (docs/instabox.md).
  safety="$STAGING_DIR/pre-restore-$(date +%Y%m%d-%H%M%S).dump"
  compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$safety"
  log "saved the live database to $safety"
  dir=$(restore_files)
  qdrant_header "$header"
  url=$(live_qdrant_url)
  load_backup "$dir" "$url" "$header" compose exec -T postgres
  if [ -d "$dir/pictures" ]; then
    mkdir -p "$(gallery_pictures)"
    cp -R "$dir/pictures/." "$(gallery_pictures)/"
  fi
  log "restore done; start the API again (sudo systemctl start $API_SERVICE)"
  log "once it works, delete $safety (shred -u)"
}

# InstaBox as a standby (#711): takes over our own server's newest backup, without the search index, which
# is most of its size: the last step indexes only the artworks that are new. Every step can be cut off:
# the pictures come first, the database is replaced in one transaction, and the note that the API goes by
# (artlens_ai.standby_copy) is written last. The next run does again whatever isn't noted.
# BACKUP_ENV_FILE holds our own server's repository here, with a key that can only read: hence --no-lock.
count_in_manifest() { # file table
  awk -v name="public.$2" '$1 == "pg" && $2 == name {print $3}' "$1"
}

# The monitor hears that all is well only if every picture is in the copy and our own server still makes
# backups. Asked every hour, so a failure isn't covered up by the next run, which finds nothing new.
report_copy() { # note, when the backup was taken
  local failed age
  failed=$(json 'print(int(d.get("failed", 0)))' < "$1")
  age=$($PYTHON -I -c "$AGE_PY"'print(int(age(sys.argv[1]) // 3600))' "$2")
  [ "$failed" -eq 0 ] || die "the copy is in use, but $failed pictures could not be indexed (the run that made it says which); the next backup tries them again"
  [ "$age" -le "$ALARM_AGE_HOURS" ] || die "the newest backup of our own server is $age hours old (limit $ALARM_AGE_HOURS): is it on, and are its nightly runs failing?"
  ping_monitor ""
}

do_copy() {
  # Anywhere else this would replace the only copy of the data.
  is_standby || die "this server is not the standby: STANDBY=true is not in $ENV_FILE"
  load_backup_env
  PING=yes
  take_lock "$LOCK_WAIT_SECONDS"
  local run="$STAGING_DIR/current" header="$STAGING_DIR/backup-header" note id taken from name here there url
  # shellcheck disable=SC2016 # the container's shell expands these, not this one
  local psql='psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
  read -r id taken from < <($RESTIC snapshots --no-lock --host "$HOST_TAG" --tag "$TAG" --latest 1 --json \
    | json 's=max(d, key=lambda s: s["time"]); print(s["id"], s["time"], s["paths"][0])') \
    || die "can't find a backup of our own server; restic says why above"
  [[ $id =~ ^[0-9a-f]{8,64}$ && $from == /* ]] || die "unexpected answer from restic"
  note="$(dirname "$(dirname "$(gallery_pictures)")")/standby.json"
  if [ -f "$note" ] && [ "$(json 'print(d["snapshot"])' < "$note" 2>/dev/null)" = "$id" ]; then
    log "already has the newest backup, of $taken"
    report_copy "$note" "$taken"
    return 0
  fi
  check_free_space 1024
  CLEAN_PATHS+=("$run" "$header")
  fresh_dir "$run"
  log "copying the backup of $taken"
  for name in manifest.txt postgres.dump; do
    $RESTIC dump --no-lock "$id" "$from/$name" > "$run/$name"
    [ -s "$run/$name" ] || die "the backup has no $name"
  done

  # The code here must fit the database, and the index here must be of the same kind.
  name=$(count_in_manifest "$run/manifest.txt" schema_migrations)
  here=$(compose exec -T postgres sh -c "$psql -c 'SELECT count(*) FROM schema_migrations'" </dev/null)
  [ -n "$name" ] && [ "$name" = "$here" ] \
    || die "our own server's database has ${name:-no} migrations, this one $here: deploy the same version on both"
  qdrant_header "$header"
  url=$(live_qdrant_url)
  here=$(qdrant_collections "$url" "$header")
  for name in $(awk '$1 == "qdrant" {print $2}' "$run/manifest.txt"); do
    grep -qxF -- "$name" <<<"$here" \
      || die "the search index here has no $name: move all the data again (docs/own-server.md, section 10)"
  done

  # A server that lost its data makes backups too, and this copy may then be the best one left.
  for name in artworks api_keys; do
    there=$(count_in_manifest "$run/manifest.txt" "$name")
    [[ $there =~ ^[1-9][0-9]*$ ]] || die "our own server's backup has ${there:-no} $name: the copy here stays as it is. Look at that server first"
  done
  there=$(count_in_manifest "$run/manifest.txt" artworks)
  here=$(compose exec -T postgres sh -c "$psql -c 'SELECT count(*) FROM artworks'" </dev/null)
  [[ $here =~ ^[0-9]+$ ]] || die "can't count the artworks here"
  [ $(( 2 * there )) -ge "$here" ] || [ "${ALLOW_FEWER_ARTWORKS:-}" = 1 ] \
    || die "our own server's backup has only $there artworks, and there are $here here: the copy stays as it is. If they were removed on purpose, run: ALLOW_FEWER_ARTWORKS=1 bash infra/instabox/backup.sh copy"

  # Pictures can be lost while the database is whole, for example when DATA_DIR there names another folder.
  here=0
  [ ! -d "$(gallery_pictures)" ] || here=$(find "$(gallery_pictures)" -type f | wc -l)
  there=$($RESTIC ls --no-lock --recursive --json "$id" "$from/pictures" | $PYTHON -I -c \
    'import json,sys; print(sum(json.loads(line).get("type") == "file" for line in sys.stdin if line.strip()))') \
    || die "can't list the gallery pictures in our own server's backup; restic says why above"
  [[ $there =~ ^[0-9]+$ ]] || die "can't count the gallery pictures in our own server's backup"
  [ $(( 2 * there )) -ge "$here" ] || [ "${ALLOW_FEWER_PICTURES:-}" = 1 ] \
    || die "our own server's backup has only $there gallery pictures, and there are $(( here )) here: the copy stays as it is. If they were removed on purpose, run: ALLOW_FEWER_PICTURES=1 bash infra/instabox/backup.sh copy"

  # From here on the changes are live at once; only the note still names the copy before.
  # Only what differs is downloaded, and what our own server deleted goes here too.
  mkdir -p "$(gallery_pictures)"
  $RESTIC restore --no-lock "$id:$from/pictures" --delete --target "$(gallery_pictures)"
  # Without the roles, so this machine keeps its own passwords. A failure leaves the database as it was.
  compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' \
    < "$run/postgres.dump"
  $STANDBY_INDEX "$id" "$taken"
  log "the copy is complete"
  report_copy "$note" "$taken"
}

case "${1:-}" in
  init) do_init ;;
  backup) if [ "$BACKUP_TRIES" -gt 1 ]; then backup_with_retries; else do_backup; fi ;;
  verify) do_verify ;;
  restore) do_restore ;;
  copy) do_copy ;;
  *) die "usage: backup.sh init|backup|verify|restore|copy" ;;
esac
