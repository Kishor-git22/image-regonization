#!/usr/bin/env bash
# Load and failure tests for ArtLens in the cluster's test namespace (#536). docs/load-tests.md has the steps.
#
#   run.sh load            send scans at rising load, and find where it slows down
#   run.sh failures        delete the API, Qdrant, Valkey and Postgres pods in turn, and time the recovery
#   run.sh reboot-before   count the data before you restart the server
#   run.sh reboot-after    after the restart: time the recovery, and count again
#   run.sh report          show all results
#   run.sh clean           only if a test was cut off: remove its pods and turn off its scan keys
#
# The scans come from pods inside the cluster that can reach the test API and nothing else. The live API
# is never sent a scan: this only reads its /status pages, and stops the test when live is not well.
# Run it on the server as the login user.
set -euo pipefail

cd "$(dirname "$0")/../.."
# Fixed on purpose, and not settings: nothing else can be the target.
readonly NAMESPACE=artlens-test
readonly LIVE=http://127.0.0.1:8000
export KUBECONFIG=$HOME/.kube/artlens.yaml

readonly STEPS="1 2 3 4 6 8 12 16"   # scans a second
readonly WARM_UP=2                   # the first step, which is shown but not judged: files are not in memory yet
readonly STEP_SECONDS=90             # long enough for the autoscaler to start the second copy
readonly PODS=4                      # the API allows each address 300 scans a minute; see scan.js
readonly KEYS=24                     # 6 for each pod
readonly MIN_FREE_MB=1024            # memory the live API must always have left
readonly PARTS="api qdrant valkey postgres"

RESULTS=${RESULTS:-data/load-tests}
PROC=${PROC:-/proc}   # the tests use a folder of their own
WAIT_SECONDS=${WAIT_SECONDS:-5}
START_DELAY=${START_DELAY:-45}
# Scans must go well for this long before a part counts as recovered. The API checks its databases only
# every 30 seconds, and can go out of use three checks later, when the database is already back.
QUIET_SECONDS=${QUIET_SECONDS:-70}
umask 077

WORK=""; LOGS=""; STARTED=""; STOPPED=""; MISSES=0; WATCH_SCANS=no; PHOTOS=0

die() { echo "load: $*" >&2; exit 1; }
say() { echo "load: $*"; }
k() { kubectl -n "$NAMESPACE" "$@"; }
results() { python3 -I infra/load/results.py "$@"; }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$1" || true; }

cleanup() {
  if [ -n "$LOGS" ]; then kill "$LOGS" 2>/dev/null || true; fi
  if [ -n "$STARTED" ]; then clean || true; fi
  if [ -n "$WORK" ]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

# SQL from standard input, as the owner of the test namespace's own database.
sql() {
  # shellcheck disable=SC2016 # the container's shell expands these
  k exec -i statefulset/artlens-postgres -- \
    sh -c 'exec psql -qAtX -F " " -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

clean() {
  local gone=yes
  k delete job/artlens-load networkpolicy/artlens-load networkpolicy/artlens-load-to-api \
    configmap/artlens-load configmap/artlens-load-photos secret/artlens-load --cascade=foreground --ignore-not-found >/dev/null || gone=no
  local left
  # Postgres may be starting again, if the test was cut off after its pod was deleted.
  for _ in $(seq 24); do
    left=$(sql <<< "UPDATE api_keys SET revoked_at = now() WHERE label = 'Load test' AND revoked_at IS NULL;
      SELECT count(*) FROM api_keys WHERE label = 'Load test' AND revoked_at IS NULL;" 2>/dev/null || true)
    if [ "$left" = 0 ]; then
      STARTED=""
      if [ "$gone" = yes ]; then say "the test's pods are gone and its scan keys are off"; return 0; fi
      echo "load: WRONG: the scan keys are off, but a part of the test may still be in the cluster. Run: bash infra/load/run.sh clean" >&2
      return 1
    fi
    sleep "$WAIT_SECONDS"
  done
  echo "load: WRONG: the test's scan keys may still work. Run: bash infra/load/run.sh clean" >&2
  return 1
}

# Is it still fine to go on? If not, STOPPED says why.
safe() {
  local free
  free=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' "$PROC/meminfo")
  if [ "${free:-0}" -lt "$MIN_FREE_MB" ]; then STOPPED="the server has only ${free:-0} MB of memory left"; return 1; fi
  if [ "$(code "$LIVE/status")" = 200 ] && { [ "$WATCH_SCANS" = no ] || [ "$(code "$LIVE/status/scans")" = 200 ]; }; then
    MISSES=0; return 0
  fi
  MISSES=$((MISSES + 1))   # one miss can be chance
  if [ "$MISSES" -ge 2 ]; then STOPPED="the live API was not well"; return 1; fi
}

check_cluster() {
  local tool server
  for tool in kubectl curl openssl python3 tar; do command -v "$tool" >/dev/null || die "$tool is not installed"; done
  [ -f "$KUBECONFIG" ] || die "there is no cluster here; see docs/kubernetes.md"
  server=$(kubectl config view --minify -o 'jsonpath={.clusters[0].cluster.server}')
  [[ $server =~ ^https://127\.0\.0\.1:[0-9]+$ ]] || die "the cluster is not on this server; nothing was sent"
  k get deployment/artlens-api >/dev/null || die "ArtLens is not installed in $NAMESPACE; see docs/kubernetes.md"
  mkdir -p "$RESULTS"
  WORK=$(mktemp -d)
}

# Photos and scan keys for the load pods. The keys work only in the test namespace, and only until clean.
# They go through pipes: never an argument, never on the screen, never in a file here.
prepare() {
  [ "$(code "$LIVE/status")" = 200 ] || die "the live API is not well; nothing was started"
  if [ "$(code "$LIVE/status/scans")" = 200 ]; then WATCH_SCANS=yes; fi
  safe || die "$STOPPED; nothing was started"
  [ -z "$(k get secret/artlens-load --ignore-not-found -o name)" ] \
    || die "another test is running. If it was cut off, run: bash infra/load/run.sh clean"
  STARTED=yes
  say "making the test photos"
  mkdir "$WORK/photos"
  k exec -i deployment/artlens-api -- python - < infra/load/photos.py | tar -xf - -C "$WORK/photos"
  PHOTOS=$(find "$WORK/photos" -name '*.jpg' | wc -l | tr -d ' ')
  [ "$PHOTOS" -gt 0 ] || die "no photos: run first: bash infra/k3s/install.sh copy-data"
  k create configmap artlens-load --from-file=infra/load/scan.js >/dev/null
  k create configmap artlens-load-photos --from-file="$WORK/photos" >/dev/null

  local keys key
  keys=$(for _ in $(seq "$KEYS"); do openssl rand -hex 32; done)
  printf '%s\n' "$keys" | while read -r key; do
    printf "INSERT INTO api_keys (label, key_hash) VALUES ('Load test', '%s');\n" \
      "$(printf '%s' "$key" | openssl dgst -sha256 -r | cut -d' ' -f1)"
  done | sql
  printf '%s\n' "$keys" | k create secret generic artlens-load --from-file=keys=/dev/stdin >/dev/null

  say "getting k6"
  job '["version"]' 1 1 1 no 0 600
  k wait --for=condition=Complete job/artlens-load --timeout=300s >/dev/null || die "k6 did not start"
}

job() { # k6's arguments, steps, seconds for each, pods, stop on errors, start time, seconds until it must be over
  k delete job/artlens-load --cascade=foreground --ignore-not-found >/dev/null
  sed -e "s|@ARGS@|$1|; s|@STEPS@|$2|; s|@STEP_SECONDS@|$3|; s|@PODS@|$4|; s|@STOP_ON_ERRORS@|$5|; s|@START_AT@|$6|" \
    -e "s|@DEADLINE@|$7|; s|@PHOTOS@|$PHOTOS|" infra/load/k6.yaml | k apply -f - >/dev/null
}

start_scans() { # log, steps, seconds for each, pods, stop on errors
  local steps start ready
  read -ra steps <<< "$2"
  start=$(($(date +%s) + START_DELAY))
  job '["run", "--quiet", "--no-usage-report", "--summary-mode=disabled", "--log-format=raw", "/test/scan.js"]' \
    "$2" "$3" "$4" "$5" "$start" $((${#steps[@]} * $3 + START_DELAY + 120))
  while :; do
    ready=$(k get pod -l app=artlens-load -o 'jsonpath={range .items[*]}{.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}' | grep -c True || true)
    [ "$ready" != "$4" ] || break
    [ "$(date +%s)" -lt "$start" ] || die "the load pods did not start in time"
    sleep 1
  done
  # Not through k: then kill would stop only the function, and not kubectl itself.
  kubectl -n "$NAMESPACE" logs -f -l app=artlens-load --tail=-1 --max-log-requests="$4" > "$1" 2>/dev/null &
  LOGS=$!
}

stop_scans() {
  sleep "$WAIT_SECONDS"   # the last lines of the log
  k delete job/artlens-load --cascade=foreground --ignore-not-found >/dev/null
  kill "$LOGS" 2>/dev/null || true
  LOGS=""
}

# The processor's time since the server started: working, waiting for the disk, all.
cpu() { awk '/^cpu / {print $2 + $3 + $4 + $7 + $8 + $9, $6, $2 + $3 + $4 + $5 + $6 + $7 + $8 + $9}' "$PROC/stat"; }
cpu_since() { # what cpu said before
  { echo "$1"; cpu; } | awk 'NR == 1 {busy = $1; disk = $2; all = $3; next}
    $3 > all {printf "**Processor during the test:** %.0f%% working, %.0f%% waiting for the disk.\n", 100 * ($1 - busy) / ($3 - all), 100 * ($2 - disk) / ($3 - all)}'
}

heading() { printf '### %s\n\n%s, commit %s.\n\n' "$1" "$(date -u +%F)" "$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"; }

load() {
  check_cluster
  prepare
  say "sending scans: $STEPS a second, $STEP_SECONDS s each"
  rm -f -- "$RESULTS/load.md"
  local state before; before=$(cpu)
  start_scans "$RESULTS/load.log" "$WARM_UP $STEPS" "$STEP_SECONDS" "$PODS" yes
  while :; do
    sleep "$WAIT_SECONDS"
    state=$(k get job/artlens-load -o 'jsonpath={range .status.conditions[*]}{.type} {.reason}{"\n"}{end}')
    case $state in
      *Failed*) STOPPED="a tenth of the scans in one step failed, or a load pod broke"; break ;;
      *Complete*) break ;;
    esac
    safe || break
  done
  local processor; processor=$(cpu_since "$before")
  stop_scans
  {
    heading "Rising load"
    results load "$RESULTS/load.log" "$WARM_UP $STEPS" "$STEP_SECONDS" ${STOPPED:+stopped}
    printf '\n%s\n' "$processor"
    if [ -n "$STOPPED" ]; then printf '\n**Stopped early:** %s.\n' "$STOPPED"; fi
  } > "$RESULTS/load.md"
  cat "$RESULTS/load.md"
}

# Rows in each table, points in each search collection, and Valkey's picture fingerprints.
count() { # file
  {
    sql <<< "SELECT format('SELECT %L, count(*) FROM %I.%I', 'postgres ' || tablename, schemaname, tablename)
      FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename \gexec"
    k exec deployment/artlens-api -- python -c '
from artlens_ai import index
from artlens_ai.settings import Settings
client = index.qdrant(Settings())
for name in sorted(each.name for each in client.get_collections().collections):
    print("qdrant", name, client.count(name, exact=True).count)'
    printf 'valkey phash '
    # An error is no number, so it stops at the check below and does not look like "0 left".
    k exec statefulset/artlens-valkey -- valkey-cli hlen phash:value | tr -d ' '
  } > "$1"
  for part in postgres qdrant valkey; do
    grep -qE "^$part .* [0-9]+$" "$1" || die "could not count what is in $part"
  done
}

pods() { # part: each pod's id, and whether it is ready
  k get pod -l "app.kubernetes.io/component=$1" \
    -o 'jsonpath={range .items[*]}{.metadata.uid} {.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}'
}

wait_for_scans() { # log, since, seconds without a failed scan
  for _ in $(seq 180); do
    if results quiet "$1" "$2" "$3"; then return 0; fi
    safe || die "$STOPPED; the test was stopped"
    sleep "$WAIT_SECONDS"
  done
  return 1
}

# Waits until the old pods are gone, a new one is ready and scans work. Sets READY and WORKS.
READY=""; WORKS=""
recovered() { # log, part, old pods
  local now
  READY=never; WORKS=no
  for _ in $(seq 300); do   # the server's disk is a slow one
    now=$(pods "$2")
    if grep -q ' True$' <<< "$now" && ! grep -qF "$3" <<< "$now"; then READY=$(date +%s); break; fi
    safe || die "$STOPPED; the test was stopped"
    sleep 1
  done
  if [ "$READY" != never ] && wait_for_scans "$1" "$READY" "$QUIET_SECONDS"; then WORKS=yes; fi
  [ "$WORKS" = yes ]
}

failures() {
  check_cluster
  prepare
  local log="$RESULTS/failures.log" part old at
  rm -f -- "$RESULTS"/failures.* "$RESULTS"/counts-*.txt
  count "$RESULTS/counts-before.txt"
  say "one scan a second, while the pods are deleted in turn"
  start_scans "$log" 1 3600 1 no
  wait_for_scans "$log" 0 0 || die "scans do not work, so there is nothing to test"
  for part in $PARTS; do
    old=$(pods "$part" | cut -d' ' -f1)
    [ -n "$old" ] || die "$part has no pod"
    say "deleting $part"
    at=$(date +%s)
    k delete pod -l "app.kubernetes.io/component=$part" --wait=false >/dev/null
    recovered "$log" "$part" "$old" || say "$part did not come back; the other parts are left alone"
    echo "$part $at $READY $WORKS" >> "$RESULTS/failures.txt"
    [ "$WORKS" = yes ] || break
    count "$RESULTS/counts-$part.txt"
    sleep $((WAIT_SECONDS * 4))   # scans that are still waiting belong to this part, not the next
  done
  stop_scans
  { heading "Deleted pods"; results failures "$RESULTS"; } > "$RESULTS/failures.md"
  cat "$RESULTS/failures.md"
}

boot_id() { cat "$PROC/sys/kernel/random/boot_id"; }

reboot_before() {
  check_cluster
  count "$RESULTS/reboot-before.txt"
  boot_id > "$RESULTS/reboot-id.txt"
  say "counted. Restart the server when no visitor needs it (the live API stops too): sudo reboot"
  say "then sign in again and run: bash infra/load/run.sh reboot-after"
}

reboot_after() {
  # Right after a restart the cluster does not answer yet. The times come from its own records, so waiting is fine.
  for _ in $(seq 120); do
    if k get deployment/artlens-api >/dev/null 2>&1; then break; fi
    sleep "$WAIT_SECONDS"
  done
  check_cluster
  [ -s "$RESULTS/reboot-id.txt" ] || die "run reboot-before first"
  [ "$(cat "$RESULTS/reboot-id.txt")" != "$(boot_id)" ] || die "the server has not restarted yet"
  local boot times="" live log="$RESULTS/reboot.log" works=no
  boot=$(awk '/^btime/ {print $2}' "$PROC/stat")
  for _ in $(seq 120); do
    times=$(k get pod -l 'app.kubernetes.io/component in (api,postgres,qdrant,valkey)' \
      -o 'jsonpath={range .items[*]}{.metadata.labels.app\.kubernetes\.io/component} {.status.conditions[?(@.type=="Ready")].status} {.status.conditions[?(@.type=="Ready")].lastTransitionTime}{"\n"}{end}' \
      | results ready "$boot") && break
    sleep "$WAIT_SECONDS"
  done
  [ -n "$times" ] || die "not every part came back; see: kubectl -n $NAMESPACE get pods"
  live=$(systemctl show -p ActiveEnterTimestampMonotonic --value artlens-api 2>/dev/null || true)
  count "$RESULTS/reboot-after.txt"
  prepare
  start_scans "$log" 1 1200 1 no
  if wait_for_scans "$log" 0 "$QUIET_SECONDS"; then works=yes; fi
  stop_scans
  {
    heading "Server restart"
    printf '| After the server started | |\n|---|--:|\n%s\n' "$times"
    if [[ $live =~ ^[1-9][0-9]*$ ]]; then echo "| For comparison: the live API's service started | $((live / 1000000)) s |"; fi
    printf '| Scans work | %s |\n| Lost data | %s |\n' "$works" "$(results lost "$RESULTS/reboot-before.txt" "$RESULTS/reboot-after.txt")"
  } > "$RESULTS/reboot.md"
  cat "$RESULTS/reboot.md"
}

report() {
  local name
  for name in load failures reboot; do
    if [ -s "$RESULTS/$name.md" ]; then cat "$RESULTS/$name.md"; else echo "$name: not measured yet"; fi
    echo
  done
}

[ $# = 1 ] || die "usage: run.sh load | failures | reboot-before | reboot-after | report | clean"
case $1 in
  load) load ;;
  failures) failures ;;
  reboot-before) reboot_before ;;
  reboot-after) reboot_after ;;
  report) report ;;
  clean) check_cluster; clean ;;
  *) die "usage: run.sh load | failures | reboot-before | reboot-after | report | clean" ;;
esac
