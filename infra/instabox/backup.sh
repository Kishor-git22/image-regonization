#!/usr/bin/env bash
# Nightly encrypted backups of Postgres and Qdrant to Backblaze B2 with restic, and a restore
# drill that proves they work (#28). docs/instabox.md ("Nightly backups") sets it up.
#
#   backup.sh init      create the restic repository (once)
#   backup.sh backup    dump Postgres, snapshot every Qdrant collection, send both to B2, prune
#   backup.sh verify    restore the newest backup into throwaway containers and compare counts
#   backup.sh restore   restore the newest backup over the LIVE databases (asks first)
#
# restic encrypts on this machine, so B2 only ever stores ciphertext. Settings come from the
# environment or BACKUP_ENV_FILE (mode 600, outside git): RESTIC_REPOSITORY, RESTIC_PASSWORD,
# and the storage key: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY for B2's S3-compatible API (an
# s3: repository, which restic recommends for B2), or B2_ACCOUNT_ID / B2_ACCOUNT_KEY for a b2:
# one. Optionally AWS_DEFAULT_REGION and BACKUP_PING_URL (a healthchecks.io-style URL
# pinged on success, and with /fail on failure). Secrets never go on a command line or into the log.
set -euo pipefail
umask 077

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
DOCKER=${DOCKER:-docker}
CURL=${CURL:-curl}
RESTIC=${RESTIC:-restic}
PYTHON=${PYTHON:-python3}
SYSTEMCTL=${SYSTEMCTL:-systemctl}
API_SERVICE=${API_SERVICE:-artlens-api}
ENV_FILE=${ENV_FILE:-.env}
BACKUP_ENV_FILE=${BACKUP_ENV_FILE:-$HOME/.config/artlens-backup.env}
STAGING_DIR=${STAGING_DIR:-/var/tmp/artlens-backup}
MIN_FREE_MB=${MIN_FREE_MB:-2048}
MAX_AGE_HOURS=${MAX_AGE_HOURS:-36}
MAX_REPO_MB=${MAX_REPO_MB:-8192}   # B2's free tier is 10 GB; leave room for kept prior versions
WAIT_SECONDS=${WAIT_SECONDS:-2}
ATTEMPTS=${ATTEMPTS:-60}
SNAPSHOT_TRIES=${SNAPSHOT_TRIES:-3}
HOST_TAG=artlens
TAG=artlens-nightly
CONTAINER_DUMP=/tmp/artlens-backup.dump

# What the EXIT trap cleans up. Global: the trap runs after the command's function returns.
CLEAN_PATHS=()
CONTAINERS=()
LIVE_SNAPSHOT=""     # "url header collection name" of a Qdrant snapshot not yet deleted
NETWORK=""
PING=no

log() { echo "backup: $*"; }
die() { echo "backup: $*" >&2; exit 1; }

cleanup() {
  local status=$? url header coll snap
  if [ -n "$LIVE_SNAPSHOT" ]; then
    read -r url header coll snap <<<"$LIVE_SNAPSHOT"
    $CURL -fsS -m 60 -H "@$header" -X DELETE "$url/collections/$coll/snapshots/$snap" >/dev/null 2>&1 || true
  fi
  if [ "${#CONTAINERS[@]}" -gt 0 ]; then $DOCKER rm -fv "${CONTAINERS[@]}" >/dev/null 2>&1 || true; fi
  if [ -n "$NETWORK" ]; then $DOCKER network rm "$NETWORK" >/dev/null 2>&1 || true; fi
  if [ "${#CLEAN_PATHS[@]}" -gt 0 ]; then rm -rf -- "${CLEAN_PATHS[@]}"; fi
  if [ "$PING" = yes ] && [ "$status" -ne 0 ]; then ping_monitor /fail; fi
}
trap cleanup EXIT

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
        B2_ACCOUNT_ID B2_ACCOUNT_KEY BACKUP_PING_URL; do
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
take_lock() {
  staging_dir
  exec 9>>"$STAGING_DIR/lock"
  $PYTHON -I -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)' 2>/dev/null \
    || die "another backup run is active"
}

# The ping URL goes to curl in a config file, never as an argument.
ping_monitor() {
  [ -n "${BACKUP_PING_URL:-}" ] || return 0
  local conf="$STAGING_DIR/ping.conf"
  printf 'url = "%s%s"\n' "$BACKUP_PING_URL" "$1" > "$conf"
  $CURL -fsS -m 10 --retry 3 -o /dev/null -K "$conf" || log "could not reach the monitor"
  rm -f -- "$conf"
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
    after=$(qdrant_count "$url" "$header" "$coll")
    if [ "$before" = "$after" ]; then
      $CURL -fsS -m 1800 -H "@$header" -o "$dir/$coll.snapshot" "$url/collections/$coll/snapshots/$snap"
    fi
    $CURL -fsS -m 60 -H "@$header" -X DELETE "$url/collections/$coll/snapshots/$snap" >/dev/null
    LIVE_SNAPSHOT=""
    if [ "$before" = "$after" ]; then
      echo "qdrant $coll $after" >> "$dir/../manifest.txt"
      return 0
    fi
    log "qdrant: $coll changed during its snapshot ($before -> $after points); trying again"
  done
  die "qdrant: $coll kept changing; no consistent snapshot after $SNAPSHOT_TRIES tries"
}

do_backup() {
  load_backup_env
  take_lock
  PING=yes
  $RESTIC cat config >/dev/null || die "no restic repository here, or the password is wrong (run: backup.sh init)"
  # Peak: the staged files plus one collection's snapshot inside Qdrant, about twice the backup.
  check_free_space $(( 2 * $(latest_size_mb) + 1024 ))
  local run="$STAGING_DIR/current" header="$STAGING_DIR/backup-header" url names name started
  CLEAN_PATHS+=("$run" "$header")
  fresh_dir "$run"; mkdir -p "$run/qdrant"
  qdrant_header "$header"
  url=$(live_qdrant_url)
  started=$(date +%s)

  log "postgres: dumping"
  dump_postgres "$run"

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
  log "restic: pruning (7 daily, 4 weekly)"
  $RESTIC forget --host "$HOST_TAG" --tag "$TAG" --keep-daily 7 --keep-weekly 4 --prune
  log "done in $(( $(date +%s) - started )) s"
  ping_monitor ""
}

# Fails if the newest backup is older than MAX_AGE_HOURS, so a drill never passes on stale data.
check_latest_age() {
  local age
  age=$($RESTIC snapshots --host "$HOST_TAG" --tag "$TAG" --latest 1 --json | $PYTHON -I -c '
import calendar, json, re, sys, time
snaps = json.load(sys.stdin)
if not snaps:
    print(-1); sys.exit()
m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|([+-])(\d\d):(\d\d))$", snaps[-1]["time"])
t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
if m.group(3):
    off = int(m.group(4)) * 3600 + int(m.group(5)) * 60
    t -= off if m.group(3) == "+" else -off
print(int((time.time() - t) // 3600))')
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
restore_files() {
  local target="$STAGING_DIR/restore" manifest
  fresh_dir "$target"
  $RESTIC restore latest --host "$HOST_TAG" --tag "$TAG" --target "$target" >&2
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
  take_lock
  PING=yes
  check_latest_age
  # Peak: the restored files, Qdrant's upload copy and the recovered collections: three times.
  check_free_space $(( 3 * $(latest_size_mb) + 1024 ))
  local dir pg_image qd_image pg qd port url header="$STAGING_DIR/verify-header" user db names name want got key
  pg="artlens-verify-pg-$$"; qd="artlens-verify-qdrant-$$"
  CLEAN_PATHS+=("$STAGING_DIR/restore" "$header")
  check_repo_size
  log "restic: checking 5% of the stored data"
  $RESTIC check --read-data-subset 5%
  dir=$(restore_files)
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
  take_lock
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
  log "restore done; start the API again (sudo systemctl start $API_SERVICE)"
  log "once it works, delete $safety (shred -u)"
}

case "${1:-}" in
  init) do_init ;;
  backup) do_backup ;;
  verify) do_verify ;;
  restore) do_restore ;;
  *) die "usage: backup.sh init|backup|verify|restore" ;;
esac
