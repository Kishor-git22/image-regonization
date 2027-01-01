#!/usr/bin/env bash
# Check the load and failure tests (#536): they can only reach the test namespace, they stop when live is
# not well, no scan key is shown or left working, and the results are worked out right. The real k6 sends
# a few scans to a stand-in API. Needs Docker. Run: bash infra/tests/test_load.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
K6=$(grep -oE 'grafana/k6:[^ ]+@sha256:[0-9a-f]{64}' "$here/load/k6.yaml")
CADDY=caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
work=$(mktemp -d)
box=artlens-load-test-$$
cleanup() {
  docker rm -f "$box-good" "$box-bad" "$box-good-k6" "$box-bad-k6" "$box-one" "$box-one-k6" >/dev/null 2>&1 || true
  docker network rm "$box-good" "$box-bad" "$box-one" >/dev/null 2>&1 || true
  rm -rf -- "$work"
}
trap cleanup EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

# 1. The real k6. A network without a way out holds it and a stand-in API with the test API's name.
# Files go in with docker cp, so this also works where Docker can't see this folder.
mkdir -p "$work/in/test" "$work/in/photos" "$work/in/keys"
cp "$here/load/scan.js" "$work/in/test/"
echo photo > "$work/in/photos/0.jpg"
{ printf 'first-pod-%s\n' 1 2 3 4 5 6; printf 'second-pod-%s\n' 1 2 3 4 5 6; } > "$work/in/keys/keys"
chmod -R a+rX "$work/in"

k6() { # name, network, steps, seconds, k6's command...
  local name=$1 network=$2 steps=$3 seconds=$4; shift 4
  docker create --name "$name" --network "$network" --user 12345:12345 --cap-drop ALL -e STEPS="$steps" -e STEP_SECONDS="$seconds" \
    -e PODS=2 -e PHOTOS=1 -e START_AT=0 -e STOP_ON_ERRORS=yes -e JOB_COMPLETION_INDEX=1 "$K6" "$@" /test/scan.js >/dev/null
  tar --no-xattrs -cf - -C "$work/in" test photos keys | docker cp - "$name:/" >/dev/null
  docker start -a "$name" > "$work/$name.log" 2>&1
}
against() { # good or bad, the stand-in's answer, steps, seconds
  docker network create --internal "$box-$1" >/dev/null
  printf '{\n\tadmin off\n\tauto_https off\n}\nhttp://:8001 {\n\t@scan {\n\t\tmethod POST\n\t\tpath /v1/scan\n\t\theader X-API-Key second-pod-*\n\t\theader Content-Type multipart/form-data*\n\t}\n\t@first header X-API-Key second-pod-1\n\t%s\n\trespond @scan %s\n\trespond 401\n}\n' \
    "${5:-}" "$2" > "$work/$1.caddy"
  docker create --name "$box-$1" --network "$box-$1" --network-alias artlens-api.artlens-test.svc.cluster.local \
    "$CADDY" caddy run --config /tmp/Caddyfile --adapter caddyfile >/dev/null
  docker cp "$work/$1.caddy" "$box-$1:/tmp/Caddyfile" >/dev/null
  docker start "$box-$1" >/dev/null
  sleep 1
  k6 "$box-$1-k6" "$box-$1" "$3" "$4" run --quiet --no-usage-report --summary-mode=disabled --log-format=raw
}
docker pull -q "$K6" >/dev/null
docker pull -q "$CADDY" >/dev/null
# shellcheck disable=SC2016 # JSON, not a variable
against good '`{"status":"match"}` 200' "4 8" 3 &
good=$!
against bad 503 "4" 60 &
bad=$!
# The first scan of each step fails, and the others do not. k6 must go on, also after its first 15 seconds.
# shellcheck disable=SC2016
against one '`{"status":"match"}` 200' "2 2 2 2" 6 "respond @first 503" &
one=$!
wait "$one" || fail "k6 stops for one failed scan: $(cat "$work/$box-one-k6.log")"
for answer in "503 -" "200 match"; do
  grep -q "^SCAN 3 .* $answer$" "$work/$box-one-k6.log" || fail "one failed scan: no '$answer' in the last step: $(cat "$work/$box-one-k6.log")"
done
wait "$good" || fail "k6 against a healthy API: $(cat "$work/$box-good-k6.log")"
# Two pods share each step, and this is one of them: 2 and 4 scans a second.
[ "$(grep -cE '^SCAN 0 [0-9]+ [0-9]+ 200 match$' "$work/$box-good-k6.log")" -ge 5 ] || fail "k6: too few scans in the first step: $(cat "$work/$box-good-k6.log")"
[ "$(grep -cE '^SCAN 1 [0-9]+ [0-9]+ 200 match$' "$work/$box-good-k6.log")" -ge 11 ] || fail "k6: the load does not rise"
! grep -q pod- "$work/$box-good-k6.log" || fail "k6: a key is in the log"
code=0; wait "$bad" || code=$?
[ "$code" = 99 ] || fail "k6 does not stop when scans fail: it ended with $code"
[ "$(grep -c '^SCAN 0 .* 503 -$' "$work/$box-bad-k6.log")" -lt 60 ] || fail "k6 stops too late"

# More than the API allows is refused, and what run.sh asks for is not.
steps=$(sed -n 's/^readonly STEPS="\([0-9 ]*\)".*/\1/p' "$here/load/run.sh")
docker rm -f "$box-good-k6" >/dev/null
k6 "$box-good-k6" none "10" 1 inspect --include-system-env-vars && fail "k6: more load than the limits allow" || true
grep -q "over what the API allows" "$work/$box-good-k6.log" || fail "k6: $(cat "$work/$box-good-k6.log")"
number() { sed -n "s/^readonly $1=\([0-9]*\).*/\1/p" "$here/load/run.sh"; }
[ "$(number KEYS)" = $(($(number PODS) * 6)) ] || fail "the pods' keys do not add up"
for step in $steps; do [ $((step * 10)) -le $(($(number PODS) * 45)) ] || fail "$step scans a second is over the limits"; done

# 2. Nothing but the test API can be the target.
[ "$(grep -E 'https?://' "$here/load/scan.js")" = "const API = 'http://artlens-api.artlens-test.svc.cluster.local:8001';" ] \
  || fail "scan.js: another address"
[ "$(grep -c 'namespace: artlens-test' "$here/load/k6.yaml")" = "$(grep -c '^kind:' "$here/load/k6.yaml")" ] || fail "k6.yaml: another namespace"
! grep -q 'ipBlock' "$here/load/k6.yaml" || fail "k6.yaml: the load pods reach addresses outside the cluster"

# 3. run.sh, with every outside command stubbed.
bin="$work/bin"; mkdir -p "$bin"
# shellcheck disable=SC2016 # the stubs expand these when they run
{
  printf '#!/usr/bin/env bash\necho "curl $*" >> "$T/calls"\n%s\n' '
    echo >> "$T/asked"
    case "$*" in
      *"http://127.0.0.1:8000/status/scans") printf "%s" "${LIVE_SCANS:-200}" ;;
      *"http://127.0.0.1:8000/status") if [ "$(wc -l < "$T/asked")" -gt "${LIVE_FAILS_AFTER:-9999}" ]; then printf 503; else printf "%s" "${LIVE:-200}"; fi ;;
      *) echo "another address: $*" >> "$T/wrong" ;;
    esac' > "$bin/curl"
  printf '#!/usr/bin/env bash\necho "kubectl $*" >> "$T/calls"\n%s\n' '
    case "$*" in
      "config view"*) echo "${SERVER:-https://127.0.0.1:6443}"; exit ;;
      "-n artlens-test "*) shift 2 ;;
      *) echo "another namespace: $*" >> "$T/wrong"; exit 1 ;;
    esac
    line() { echo "SCAN ${1:-0} $(date +%s)000 ${2:-200} ${3:-200} match"; }
    case "$*" in
      "get secret/"*) echo "${OTHER_TEST:-}" ;;
      *statefulset/artlens-postgres*)
        input=$(cat); echo "$input" >> "$T/sql"
        case $input in
          *"SELECT format"*) echo "postgres artworks $(cat "$T/rows")"; echo "postgres events 0" ;;
          *revoked_at*) echo 0 ;;
        esac ;;
      *"deployment/artlens-api -- python -") cat > /dev/null; tar -cf - -C "$T/photos" 0.jpg 1.jpg ;;
      *"deployment/artlens-api -- python -c"*) echo "qdrant artworks 50" ;;
      *statefulset/artlens-valkey*) echo "${VALKEY_SAYS:- 70}" ;;
      "create secret"*) cat > "$T/secret" ;;
      "apply "*) cat > "$T/applied" ;;
      "get pod -l app=artlens-load"*) for _ in $(seq "$(sed -n "s/^  parallelism: //p" "$T/applied")"); do echo True; done ;;
      "logs "*) if [ -s "$T/log" ]; then cat "$T/log"; else while :; do line; sleep 0.1; done; fi ;;
      "get deployment/artlens-api") echo >> "$T/looked"; [ "$(wc -l < "$T/looked")" -gt "${STARTING:-0}" ] ;;
      "get job/"*) echo "${JOB:-}" ;;
      "delete job/artlens-load networkpolicy"*) [ -z "${UNDELETED:-}" ] || exit 1 ;;
      "delete pod"*) part=${4#*component=}; [ "${STUCK:-}" = "$part" ] || echo "$part-new" > "$T/pod-$part"
        [ "${LOSES:-}" != "$part" ] || echo 90 > "$T/rows" ;;
      "get pod -l app.kubernetes.io/component="*) part=${4#*component=}; echo "$(cat "$T/pod-$part" 2>/dev/null || echo "$part-old") True" ;;
      "get pod -l app.kubernetes.io/component in"*) cat "$T/after-restart" ;;
    esac' > "$bin/kubectl"
  printf '#!/usr/bin/env bash\necho 42000000\n' > "$bin/systemctl"
}
chmod +x "$bin"/*
setup() {
  rm -rf "${work:?}/t"; mkdir -p "$work/t/photos" "$work/t/home/.kube" "$work/t/proc/sys/kernel/random"
  touch "$work/t/home/.kube/artlens.yaml" "$work/t/calls" "$work/t/sql" "$work/t/photos/0.jpg" "$work/t/photos/1.jpg"
  echo 100 > "$work/t/rows"
  echo "MemAvailable: 4000000 kB" > "$work/t/proc/meminfo"
  printf 'cpu  100 0 0 800 100 0 0 0 0 0\nbtime 1000000000\n' > "$work/t/proc/stat"   # 2001-09-09T01:46:40Z
  echo first > "$work/t/proc/sys/kernel/random/boot_id"
}
run() { # NAMESPACE, KUBECONFIG and API are what someone might try to point it elsewhere with
  env PATH="$bin:$PATH" HOME="$work/t/home" T="$work/t" RESULTS="$work/t/results" PROC="$work/t/proc" WAIT_SECONDS=0 START_DELAY=10 QUIET_SECONDS=0 \
    NAMESPACE=live KUBECONFIG=/live.yaml API=http://live bash "$here/load/run.sh" "$@" > "$work/out" 2>&1
}
tidy() { # what: nothing was sent elsewhere, and nothing of the test is left
  [ ! -e "$work/t/wrong" ] || fail "$1: $(cat "$work/t/wrong")"
  [ "$(grep -c INSERT "$work/t/sql")" = 24 ] || fail "$1: not one key for each part of the load"
  [[ "$(tail -n 3 "$work/t/sql")" == *'UPDATE api_keys SET revoked_at'* ]] || fail "$1: the keys still work"
  grep -q 'kubectl .* delete job/artlens-load networkpolicy/.* secret/artlens-load' "$work/t/calls" || fail "$1: something was left in the cluster"
  while read -r key; do
    [[ $key =~ ^[0-9a-f]{64}$ ]] || fail "$1: a weak key"
    ! grep -rqF "$key" "$work/out" "$work/t/calls" "$work/t/sql" "$work/t/results" "$work/t/applied" || fail "$1: a scan key was shown"
  done < "$work/t/secret"
}
nothing_sent() { [ ! -e "$work/t/applied" ] && [ ! -s "$work/t/sql" ] || fail "$1: the test started"; }
refuses() { # what, text it must say, command...
  local what=$1 text=$2; shift 2
  run "$@" && fail "$what: accepted" || true
  grep -q -- "$text" "$work/out" || fail "$what: said $(cat "$work/out")"
}
says() { grep -qF -- "$2" "$work/out" || fail "$1: expected '$2' in: $(cat "$work/out")"; }

setup; refuses "a target" "usage" load http://127.0.0.1:8000; nothing_sent "a target"
setup; refuses "no command" "usage"
setup; SERVER=https://192.0.2.1:6443 refuses "a cluster somewhere else" "not on this server" load; nothing_sent "a cluster somewhere else"
setup; rm "$work/t/home/.kube/artlens.yaml"; refuses "no cluster" "no cluster" load; nothing_sent "no cluster"
# The processor's time is only that of the test: 30 of 100 working and 20 waiting for the disk.
sed -n '/^cpu() /p; /^cpu_since() /,/^}/p' "$here/load/run.sh" > "$work/cpu.sh"
printf 'cpu  120 0 10 850 120 0 0 0 0 0\n' > "$work/stat"
# shellcheck source=/dev/null
( export PROC=$work; . "$work/cpu.sh"; cpu_since "100 100 1000" ) > "$work/out"
says "the processor" "30% working, 20% waiting for the disk."
setup; LIVE=503 refuses "live is not well" "nothing was started" load; nothing_sent "live is not well"
setup; echo "MemAvailable: 500000 kB" > "$work/t/proc/meminfo"; refuses "little memory" "memory" load; nothing_sent "little memory"
setup; OTHER_TEST=secret/artlens-load refuses "two tests at once" "another test" load; nothing_sent "two tests at once"
! grep -q delete "$work/t/calls" || fail "two tests at once: the other one was removed"

scans() { # step, how many, milliseconds, status
  for _ in $(seq "$2"); do echo "SCAN $1 1000000 $3 $4 $([ "$4" = 200 ] && echo match || echo -)"; done
}
setup
{ scans 0 180 5000 200; scans 1 90 200 200; scans 2 180 210 200; scans 3 260 450 200; scans 3 10 10000 503; echo "SCAN 4 10"; echo "k6 said something"; } > "$work/t/log"
JOB="Complete" run load || fail "load: $(cat "$work/out")"
tidy "load"
says "load" "| 2 (warm-up) | 180 of 180 | 5000 ms | 5000 ms | 0 | 100% |"
says "load" "| 1 | 90 of 90 | 200 ms | 200 ms | 0 | 100% |"
says "load" "| 3 | 270 of 270 | 450 ms | 450 ms | 10 (10x 503) | 100% |"
says "load" "| 4 | not reached |"
says "load" "**Slows down:** at 3 scans a second."
! grep -qE '@[A-Z_]+@' "$work/t/applied" || fail "load: a placeholder was left in"
grep -qF "value: \"$(number WARM_UP) $steps\"" "$work/t/applied" || fail "load: other steps"
grep -q 'STOP_ON_ERRORS, value: "yes"' "$work/t/applied" || fail "load: it does not stop on errors"

setup; scans 0 90 200 200 > "$work/t/log"
JOB="Failed BackoffLimitExceeded" run load || fail "load that failed: $(cat "$work/out")"
says "load that failed" "**Stopped early:** a tenth of the scans"
setup; scans 0 90 200 200 > "$work/t/log"
LIVE_FAILS_AFTER=12 run load || fail "live gets worse: $(cat "$work/out")"
says "live gets worse" "**Stopped early:** the live API was not well."
tidy "live gets worse"
# Cut off in the second step: that is not a slowdown.
{ scans 0 90 200 200; scans 1 180 200 200; scans 2 100 210 200; } > "$work/cut.log"
python3 -I "$here/load/results.py" load "$work/cut.log" "1 2 3 4" 90 stopped > "$work/out"; says "a test that is cut off" "not reached in this test"
python3 -I "$here/load/results.py" load "$work/cut.log" "1 2 3 4" 90 > "$work/out"; says "too few scans" "at 3 scans a second"

setup; scans 0 90 200 200 > "$work/t/log"
UNDELETED=1 JOB="Complete" run load || true
says "a part that can't be deleted" "may still be in the cluster"

setup
LOSES=valkey run failures || fail "failures: $(cat "$work/out")"
tidy "failures"
[ "$(grep -o 'delete pod -l app.kubernetes.io/component=[a-z]*' "$work/t/calls" | cut -d= -f2 | tr '\n' ' ')" = "api qdrant valkey postgres " ] || fail "failures: not every part was deleted"
grep -qE '^\| qdrant \| [0-9]+ s \| never stopped \| 0 \| none \|$' "$work/out" || fail "failures: qdrant: $(cat "$work/out")"
says "failures" "0 | postgres artworks: 100 -> 90 |"
says "the report" "### Deleted pods"

# Failed scans count for the part that was deleted before them.
mkdir "$work/f"
printf 'postgres artworks 9\n' | tee "$work/f/counts-before.txt" "$work/f/counts-api.txt" > "$work/f/counts-qdrant.txt"
printf 'api 100 112 yes\nqdrant 200 never no\n' > "$work/f/failures.txt"
printf 'SCAN 0 %s\n' "99000 2000 0 -" "107000 1000 503 -" "120000 90 200 match" "201000 1000 503 -" > "$work/f/failures.log"
python3 -I "$here/load/results.py" failures "$work/f" > "$work/out"
says "recovery" "| api | 12 s | 8 s | 2 (1x 0, 1x 503) | none |"
says "recovery" "| qdrant | never | never | 1 (1x 503) | not counted |"
printf 'qdrant 200 230 no\n' > "$work/f/failures.txt"
python3 -I "$here/load/results.py" failures "$work/f" > "$work/out"
says "a pod that is back without scans" "| qdrant | 30 s | never | 1 (1x 503) | not counted |"

# A part is back only after a long enough time without a failed scan. The API can go down late.
quiet() { # log lines: start second and status; then since and seconds
  printf '%s\n' "$1" | awk '{print "SCAN 0 " $1 "000 100 " $2 " match"}' > "$work/quiet.log"
  python3 -I "$here/load/results.py" quiet "$work/quiet.log" "$2" "$3"
}
all_good=$(for second in $(seq 100 180); do echo "$second 200"; done)
quiet "$all_good" 100 70 || fail "quiet: 80 good seconds are not enough"
! quiet "$all_good" 100 90 || fail "quiet: 80 good seconds are 90"
! quiet "$all_good" 150 70 || fail "quiet: scans from before the recovery count"
! quiet "${all_good/130 200/130 503}" 100 70 || fail "quiet: a late failure is not noticed"
! quiet "$(for second in 100 130 180; do echo "$second 200"; done)" 100 70 || fail "quiet: three scans are enough"

setup; VALKEY_SAYS="NOAUTH Authentication required." refuses "a count that fails" "could not count what is in valkey" reboot-before
setup
run reboot-before || fail "reboot-before: $(cat "$work/out")"
refuses "no restart yet" "not restarted" reboot-after
echo second > "$work/t/proc/sys/kernel/random/boot_id"
for part in api:07 postgres:00 qdrant:05 valkey:01; do echo "${part%:*} True 2001-09-09T01:47:${part#*:}Z"; done > "$work/t/after-restart"
rm -f "$work/t/looked"   # the cluster answers at the fourth look
STARTING=3 run reboot-after || fail "reboot-after: $(cat "$work/out")"
tidy "reboot-after"
says "reboot-after" "| api ready | 27 s |"
says "reboot-after" "API's service started | 42 s |"
says "reboot-after" "| Scans work | yes |"
says "reboot-after" "| Lost data | none |"
run report || fail "report: $(cat "$work/out")"
says "report" "### Server restart"
says "report" "load: not measured yet"
# What the cluster still says from before the restart does not count.
python3 -I "$here/load/results.py" ready 1000000030 < "$work/t/after-restart" > /dev/null && fail "an old time was taken for a recovery" || true

((failures == 0)) && echo "all load test checks passed" || exit 1
