#!/usr/bin/env bash
# Check the metrics setup (#532): Prometheus accepts its config, every alert fires when it should,
# the dashboard only asks for metrics the API has, and no port is open to the network.
# Needs Docker. Run: bash infra/tests/test_metrics.sh
set -euo pipefail

cd "$(dirname "$0")/../metrics"
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

IMAGE="$(sed -n 's/^ *image: *\(prom\/prometheus.*\)$/\1/p' docker-compose.yml)"
# The files go in through standard input, so this also works where Docker cannot mount this folder.
promtool() {
  tar -cf - prometheus.yml alerts.yml alerts.test.yml | docker run --rm -i --network none --user 65534 --tmpfs /work:mode=1777 \
    --entrypoint /bin/sh "$IMAGE" -c \
    'cd /work && tar -xf - && sed -i "s#/etc/prometheus/#/work/#" prometheus.yml && promtool "$@"' sh "$@"
}
promtool check config prometheus.yml || fail "Prometheus refuses its config or an alert rule"
promtool test rules alerts.test.yml || fail "an alert does not fire as tested"

for alert in $(sed -n 's/^ *- alert: *//p' alerts.yml); do
  grep -A1 "alertname: $alert" alerts.test.yml | grep -q "exp_alerts:$" || fail "$alert has no test where it fires"
done

# Published ports without 127.0.0.1 in front are open to the whole network.
ports="$(awk '/^ *ports:/ {on = 1; next} on && /^ *- / {print $2; next} {on = 0}' docker-compose.yml)"
[[ "$(wc -l <<< "$ports" | tr -d ' ')" == 2 ]] || fail "expected one published port for each of the two services, found: $ports"
while read -r port; do
  [[ "$port" == '"127.0.0.1:'* ]] || fail "port $port is not limited to this machine"
done <<< "$ports"
! grep -q 'network_mode' docker-compose.yml || fail "network_mode can open every port of a container"

python3 - <<'PY' || fail "the dashboard or an alert asks for a metric the API does not have"
import json, re, sys
source = open("../../backend/artlens_api/metrics.py").read()
known = {"up", "ALERTS"}
for kind, name in re.findall(r'(Counter|Histogram)\(\s*"(\w+)"', source):
    known |= {name + end for end in (["_total"] if kind == "Counter" else ["_bucket", "_sum", "_count"])}
panels = json.load(open("grafana/dashboards/scans.json"))["panels"]
asked = " ".join(target["expr"] for panel in panels for target in panel["targets"]) + open("alerts.yml").read()
unknown = set(re.findall(r"\bartlens_\w+", asked)) - known
print("unknown metrics:", unknown) if unknown else None
sys.exit(bool(unknown))
PY

((failures == 0)) && echo "all metrics checks passed" || exit 1
