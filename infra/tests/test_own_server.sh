#!/usr/bin/env bash
# Check the setup for our own server (#531): behind the Cloudflare Tunnel the API counts each visitor
# by their own address and nobody can choose it, nothing else is published, and the install refuses
# unsafe settings. The address checks run the real Caddy, and so does the check that no key or
# visitor gets into its log, here or on InstaBox. Needs Docker.
# Run: bash infra/tests/test_own_server.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
install="$here/own-server/install.sh"
CADDY=caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
work=$(mktemp -d)
box=artlens-own-server-test-$$
trap 'docker rm -f "$box" >/dev/null 2>&1 || true; rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

# 1. The real Caddy with this server's config, and a stand-in API that answers with the address it was
#    given. Everything is in one container without a network, where 127.0.0.1 is the tunnel's side.
bash "$install" caddyfile > "$work/Caddyfile"
# InstaBox's own version runs beside it on 127.0.0.2, for the log checks.
sed 's#@HOST@#127.0.0.2#g; s#@TRUSTED@#127.0.0.1/32#g' "$here/instabox/Caddyfile" > "$work/instabox"
# An API that hangs up in the middle of its answer, once it has read the request.
cat > "$work/cut" <<'CUT'
#!/bin/sh
while read -r line && [ "${#line}" -gt 1 ]; do :; done   # up to the empty line
printf 'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf'
CUT
chmod +x "$work/cut"
cat > "$work/api" <<'API'
{
	admin off
	auto_https off
}
http://:8001 {
	bind 127.0.0.1
	respond "for={http.request.header.X-Forwarded-For} real={http.request.header.X-Real-IP} forwarded={http.request.header.Forwarded}{http.request.header.X-ArtLens-Forwarder}{http.request.header.X-ArtLens-Visitor}"
}
API
docker run -d --name "$box" --network none --entrypoint sleep "$CADDY" 300 >/dev/null
tar -cf - -C "$work" Caddyfile instabox api cut | docker exec -i "$box" tar -xf - -C /tmp
for config in Caddyfile instabox; do
  docker exec "$box" caddy validate --config "/tmp/$config" --adapter caddyfile >/dev/null 2>&1 || fail "Caddy refuses the config $config"
done
docker exec -d "$box" caddy run --config /tmp/api --adapter caddyfile
for config in Caddyfile instabox; do
  docker exec -d "$box" sh -c "exec caddy run --config /tmp/$config --adapter caddyfile 2>/tmp/$config.log"
done

ask() { docker exec "$box" wget -qO- "$@" http://127.0.0.1:8000/ 2>/dev/null || true; }
for _ in $(seq 1 50); do [ -n "$(ask)" ] && break; sleep 0.2; done

expect() { # what, wanted address, headers...
  local what=$1 want="for=$2 real= forwarded=" got; shift 2
  got=$(ask "$@")
  [ "$got" = "$want" ] || fail "$what: the API saw '$got', expected '$want'"
}
expect "a visitor" 203.0.113.7 --header "CF-Connecting-IP: 203.0.113.7"
expect "another visitor" 198.51.100.9 --header "CF-Connecting-IP: 198.51.100.9"
expect "an IPv6 visitor" 2001:db8::1 --header "CF-Connecting-IP: 2001:db8::1"
expect "a visitor who makes up other addresses" 203.0.113.7 --header "CF-Connecting-IP: 203.0.113.7" \
  --header "X-Forwarded-For: 127.0.0.1" --header "X-Real-IP: 127.0.0.1" --header "Forwarded: for=127.0.0.1"
expect "this machine itself" 127.0.0.1
expect "X-Forwarded-For alone is not believed" 127.0.0.1 --header "X-Forwarded-For: 198.51.100.9"

# After the move InstaBox passes old apps' requests on: each visitor keeps an address of their own,
# but only with the secret. Without the file, or with an empty one, no secret is right.
secret=$(printf 'ab%.0s' {1..32})
instabox() { # what, wanted address, secret sent, visitor sent
  expect "$1" "$2" --header "CF-Connecting-IP: 192.0.2.50" --header "X-ArtLens-Forwarder: $3" --header "X-ArtLens-Visitor: $4"
}
twice() { # what: the header sent twice, a made-up secret and an empty one. wget can't, so by hand.
  local got
  got=$(docker exec "$box" sh -c "(printf 'GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\nCF-Connecting-IP: 192.0.2.50\r\nX-ArtLens-Forwarder: $secret\r\nX-ArtLens-Forwarder: \r\nX-ArtLens-Visitor: 127.0.0.1\r\n\r\n'; sleep 1) | nc -w 5 127.0.0.1 8000" | tail -1)
  [[ "$got" == "for=192.0.2.50 real= forwarded="* ]] || fail "$1: the API saw '$got'"
}
twice "no secret on this server, two sent"
instabox "no secret on this server" 192.0.2.50 "$secret" 203.0.113.7
instabox "no secret on this server, none sent" 192.0.2.50 "" 203.0.113.7
docker exec "$box" sh -c ': > /etc/caddy/forward-secret'
instabox "an empty secret" 192.0.2.50 "" 203.0.113.7
twice "an empty secret, two sent"
docker exec "$box" sh -c "echo $secret > /etc/caddy/forward-secret"
instabox "an old app's visitor" 203.0.113.7 "$secret" 203.0.113.7
instabox "another old app's visitor" 198.51.100.9 "$secret" 198.51.100.9
instabox "an old app's IPv6 visitor" 2001:db8::1 "$secret" 2001:db8::1
instabox "a wrong secret" 192.0.2.50 "${secret%b}c" 203.0.113.7
instabox "a pattern instead of the secret" 192.0.2.50 "*" 203.0.113.7
instabox "the right secret without an address" 192.0.2.50 "$secret" ""
instabox "the right secret with no address but a text" 192.0.2.50 "$secret" "203.0.113.7, 127.0.0.1"
expect "a visitor who makes up an address" 203.0.113.7 --header "CF-Connecting-IP: 203.0.113.7" --header "X-ArtLens-Visitor: 127.0.0.1"
# The Worker's daily limit is used up and Cloudflare leaves it out (#711): nobody removes what a visitor
# sends, and their own address still counts.
expect "no Worker in between, and everything made up" 203.0.113.7 --header "CF-Connecting-IP: 203.0.113.7" --header "X-ArtLens-Visitor: 127.0.0.1" \
  --header "X-ArtLens-Forwarder: ${secret%b}c" --header "X-ArtLens-Hop: 1" --header "X-Forwarded-For: 127.0.0.1"

# When the API hangs up in the middle of an answer, Caddy's log says what went wrong but holds no key,
# no code and no visitor's address. When the API is down, Caddy answers 502 and logs nothing, so
# nothing leaks there either. The same for InstaBox's Caddy.
both() { # the same request through this server's Caddy and InstaBox's; prints what wget says
  local host
  for host in 127.0.0.1 127.0.0.2; do
    docker exec "$box" wget -O /dev/null -T 10 --header "X-API-Key: log-scan-key" --header "X-Team-Key: log-team-key" \
      --header "X-Results-Key: log-results-key" --header "X-Install-Id: log-install" --header "X-Health-Token: log-health" \
      --header "X-ArtLens-Forwarder: $secret" --header "X-ArtLens-Visitor: 203.0.113.7" \
      --header "CF-Connecting-IP: 192.0.2.50" --header "X-Forwarded-For: 203.0.113.7" \
      "http://$host:8000/v1/contributions/log-code?q=log-query" 2>&1 || true
  done
}
listening() { docker exec "$box" grep -qE ':1F41 0+:0000 0A' /proc/net/tcp /proc/net/tcp6; } # the API's port, 8001
free() {
  for _ in $(seq 1 50); do listening || return 0; sleep 0.1; done
  fail "the stand-in API does not stop"
}
taken() {
  for _ in $(seq 1 50); do ! listening || return 0; sleep 0.1; done
  fail "the API that hangs up does not start"
}
docker exec "$box" pkill -f /tmp/api; free
docker exec -d "$box" nc -lk -p 8001 -e /tmp/cut
taken
both >/dev/null
docker exec "$box" pkill nc; free
[ "$(both | grep -c ' 502 ')" = 2 ] || fail "no 502 from both while the API is down"
for config in Caddyfile instabox; do
  log=$(docker exec "$box" cat "/tmp/$config.log")
  line=$(grep 'aborting with incomplete response' <<<"$log" || true)
  for part in '"level":"warn"' '"ts":' '"upstream":"127.0.0.1:8001"' '"method":"GET"' '"error":"'; do
    grep -qF -- "$part" <<<"$line" || fail "$config: the log does not say $part about the cut answer: $line"
  done
  for hidden in log-scan-key log-team-key log-results-key log-install log-health "$secret" 203.0.113.7 192.0.2.50 \
    log-code log-query '_ip"' '"headers"'; do
    ! grep -qF -- "$hidden" <<<"$log" || fail "$config: the log holds $hidden"
  done
done

grep -q '^	bind 127.0.0.1$' "$work/Caddyfile" || fail "Caddy listens beyond this machine"
grep -q '^		trusted_proxies static 127.0.0.1/32$' "$work/Caddyfile" || fail "Caddy trusts more than the tunnel's side"

# 2. The tunnel publishes Caddy and nothing else.
tunnel="$here/own-server/cloudflared.yml"
[ "$(grep -c 'service: http://' "$tunnel")" = 1 ] && grep -q 'service: http://127.0.0.1:8000$' "$tunnel" || fail "tunnel: publishes more than Caddy"
[[ "$(tail -1 "$tunnel")" == *'service: http_status:404' ]] || fail "tunnel: other hostnames are not refused"
unit="$here/own-server/artlens-tunnel.service"
grep -q '^Restart=always' "$unit" && grep -q '^WantedBy=multi-user.target' "$unit" || fail "tunnel: does not come back by itself"
! grep -qi -- '--token' "$unit" || fail "tunnel: a secret on the command line"

# 3. The install, with every outside command stubbed.
bin="$work/bin"; mkdir -p "$bin"
stub() { # name, body
  printf '#!/usr/bin/env bash\necho "%s $*" >> "%s/calls"\n%s\n' "$1" "$work" "${2:-}" > "$bin/$1"; chmod +x "$bin/$1"
}
stub uv; stub restic
# shellcheck disable=SC2016 # the stubs expand these when they run
{
  # What the Postgres container does with the command it is given.
  stub docker 'case "$*" in *" exec -T postgres sh -c "*)
    POSTGRES_USER=artlens POSTGRES_DB=artlens POSTGRES_PASSWORD="${DB_PASSWORD:-abc123}" sh -c "${@: -1}" ;; esac'
  stub psql 'cat > "$SQL_FILE"'
  stub systemctl 'case "$1" in is-enabled) echo "${ENABLED:-enabled}" ;; is-active) [ "$2" = "${STOPPED:-}" ] && echo inactive || echo active ;; esac'
  stub caddy 'exit "${CADDY_EXIT:-0}"'
  stub ss 'cat "$SS_LINES"'
  stub tailscale 'echo "{${FUNNEL:-}}"; exit "${TAILSCALE_EXIT:-0}"'
  stub pgrep 'exit "${PGREP_EXIT:-0}"'
  stub sudo '"$@"'
  stub curl 'case "$*" in
    *"-w"*"http://api.example.org"*) printf 301 ;;
    *"-w"*CF-Connecting-IP*/health*) printf "%s" "${VISITOR_HEALTH:-404}" ;;
    *"-w"*http://127.0.0.1*/health*) printf 200 ;;
    *"-w"*/health*) printf "%s" "${HEALTH_CODE:-404}" ;;
    *"-w"*/docs*) printf 404 ;; *"-w"*/v1/scan*) printf 401 ;; *"-w"*) printf 200 ;;
    *) echo "{\"status\":\"ok\"}" ;; esac'
}
setup() {
  rm -rf "${work:?}/app" "${work:?}/root" "${work:?}/home"; : > "$work/calls"
  mkdir -p "$work/app/.venv/bin" "$work/home/.config" "$work/home/.cloudflared" "$work/root"
  cp -R "$here" "$work/app/infra"
  touch "$work/app/.venv/bin/uvicorn" "$work/home/.config/artlens-backup.env"; chmod +x "$work/app/.venv/bin/uvicorn"
  echo "HEALTH_TOKEN=$(printf 'a%.0s' {1..32})" > "$work/app/.env"; chmod 600 "$work/app/.env"
  printf 'LISTEN 0 5 127.0.0.1:8000 0.0.0.0:*\nLISTEN 0 5 127.0.0.53%%lo:53 0.0.0.0:*\nLISTEN 0 5 [::1]:5433 [::]:*\nLISTEN 0 5 0.0.0.0:22 0.0.0.0:*\n' > "$work/ss"
}
run() {
  env PATH="$bin:$PATH" HOME="$work/home" ARTLENS_DIR="$work/app" SUDO="${WITH_SUDO:-}" SYSTEMD_DIR="$work/root/systemd" \
    CADDYFILE="$work/root/Caddyfile" CLOUDFLARED_DIR="$work/root/cloudflared" SS_LINES="$work/ss" SQL_FILE="$work/sql" ATTEMPTS=2 WAIT_SECONDS=0 \
    bash "$install" "$@" > "$work/out" 2>&1
}

setup
run api || fail "api: $(cat "$work/out")"
for name in artlens-api.service artlens-backup@.service artlens-backup.timer artlens-backup-verify.timer; do
  [ -s "$work/root/systemd/$name" ] || fail "api: $name not installed"
done
! grep -rqE '@(USER|DIR|HOME|HOST|TRUSTED)@' "$work/root" || fail "api: a placeholder was left in"
grep -q -- '--host 127.0.0.1 --port 8001' "$work/root/systemd/artlens-api.service" || fail "api: listens beyond this machine"
grep -q 'systemctl enable docker artlens-api caddy' "$work/calls" || fail "api: not started at boot"
grep -q 'systemctl enable --now artlens-backup.timer artlens-backup-verify.timer' "$work/calls" || fail "api: backups not on"

refuses() { # what, text it must say, command...
  local what=$1 text=$2; shift 2
  run "$@" && fail "$what: accepted" || true
  grep -q -- "$text" "$work/out" || fail "$what: said $(cat "$work/out")"
}
setup; echo "HEALTH_TOKEN=short" > "$work/app/.env"
refuses "a short health token" "HEALTH_TOKEN" api
[ -z "$(ls "$work/root")" ] || fail "a short health token: something was installed"
setup; chmod 644 "$work/app/.env"
refuses "a readable .env" "chmod 600" api
setup; CADDY_EXIT=1 refuses "a Caddy config that does not load" "nothing was installed" api
[ -z "$(ls "$work/root")" ] || fail "a bad Caddy config: something was installed"
setup; rm "$work/home/.config/artlens-backup.env"
run api || fail "api without backup settings: $(cat "$work/out")"
grep -q "backups are NOT on" "$work/out" || fail "api: silent about missing backups"
# The ping address is the only warning when backups stop: said when missing, never printed.
for command in api check; do
  setup; run "$command" || fail "$command without BACKUP_PING_URL must still work: $(cat "$work/out")"
  grep -q "^WARNING: nobody is told.*BACKUP_PING_URL" "$work/out" || fail "$command: silent about a missing BACKUP_PING_URL"
  setup; echo "BACKUP_PING_URL=" > "$work/home/.config/artlens-backup.env"; run "$command" || fail "$command: $(cat "$work/out")"
  grep -q "^WARNING: nobody" "$work/out" || fail "$command: takes an empty BACKUP_PING_URL for one"
  setup; echo "BACKUP_PING_URL=https://hc.example/secret-id" > "$work/home/.config/artlens-backup.env"; run "$command" || fail "$command: $(cat "$work/out")"
  ! grep -q "^WARNING" "$work/out" || fail "$command: warns although BACKUP_PING_URL is set"
  ! grep -q "secret-id" "$work/out" "$work/calls" || fail "$command: shows the secret ping address"
done

id=01234567-89ab-cdef-0123-456789abcdef
setup; echo '{}' > "$work/home/.cloudflared/$id.json"
(umask 077; run tunnel "$id" api.example.org) || fail "tunnel: $(cat "$work/out")"
[ -n "$(find "$work/root/cloudflared/artlens.yml" -perm 644)" ] && [ -n "$(find "$work/root/cloudflared" -maxdepth 0 -perm 755)" ] || fail "tunnel: the service can't read its rules"
grep -q "^tunnel: $id$" "$work/root/cloudflared/artlens.yml" && grep -q 'hostname: api.example.org$' "$work/root/cloudflared/artlens.yml" || fail "tunnel: config not filled in"
[ -n "$(find "$work/root/cloudflared/artlens.json" -perm 600)" ] || fail "tunnel: its secret is readable by others"
setup; refuses "a tunnel without its secret" "cloudflared tunnel create" tunnel "$id" api.example.org
refuses "a wrong tunnel id" "usage" tunnel nope api.example.org
refuses "a wrong hostname" "hostname" tunnel "$id" 'api.example.org/x'

setup
run check https://api.example.org || fail "check: $(cat "$work/out")"
# The test cluster's ports (#534) are fine only while its firewall runs.
printf 'LISTEN 0 5 *:6443 *:*\nLISTEN 0 5 *:10250 *:*\n' >> "$work/ss"
run check || fail "check: the cluster's closed ports count as open: $(cat "$work/out")"
STOPPED=artlens-k3s-firewall run check && fail "check: the cluster's ports are open and it says nothing"
printf 'LISTEN 0 5 0.0.0.0:5433 0.0.0.0:*\n' >> "$work/ss"
refuses "a database open to the network" "0.0.0.0:5433" check
public='Tailscale puts nothing on the public internet'
# Tailscale's own listeners (the private way to Grafana) are fine; nothing else is, on any address.
owned() { printf 'LISTEN 0 5 %s 0.0.0.0:* users:(("%s",pid=7,fd=9))\n' "$1" "$2" >> "$work/ss"; }
tailscale_on() { setup; owned 100.101.102.103:443 tailscaled; }
tailscale_on; owned 100.64.0.1%tailscale0:50123 tailscaled; owned 100.127.255.254:443 tailscaled
owned '[fd7a:115c:a1e0::1]:443' tailscaled; owned '[fd7a:115c:a1e0:ab12::1]%tailscale0:50123' tailscaled
run check || fail "check: Tailscale's own ports count as open: $(cat "$work/out")"
grep -q "^ok .*$public" "$work/out" || fail "check: silent about Tailscale Funnel"
# Userspace networking: its port is bound to the loopback device, which the network can't reach.
setup; owned 0.0.0.0%lo:46590 tailscaled; owned '[::]%lo:46590' tailscaled
run check || fail "check: a port on the loopback device counts as open: $(cat "$work/out")"
while read -r address program; do
  tailscale_on; owned "$address" "$program"
  refuses "$program on $address next to Tailscale" "WRONG nothing but SSH.*: ${address//\[/\\[} ," check
done <<'OPEN'
0.0.0.0:3000 docker-proxy
192.0.2.10:3000 docker-proxy
100.101.102.103:3000 docker-proxy
0.0.0.0:443 tailscaled
0.0.0.0%eth0:46590 tailscaled
0.0.0.0%lo1:46590 tailscaled
[::]:443 tailscaled
192.0.2.10:443 tailscaled
100.63.255.255:443 tailscaled
100.128.0.1:443 tailscaled
100.101.102.103%eth0:443 tailscaled
[fd7a:115c:a1e1::1]:443 tailscaled
100.101.102.103:3000 tailscaled-other
OPEN
tailscale_on; printf 'LISTEN 0 5 100.101.102.103:3000 0.0.0.0:* users:(("tailscaled",pid=7,fd=9),("other",pid=8,fd=9))\n' >> "$work/ss"
refuses "a port Tailscale shares with another program" "100.101.102.103:3000" check
tailscale_on; printf 'LISTEN 0 5 100.101.102.103:3000 0.0.0.0:*\n' >> "$work/ss"
refuses "a Tailscale address without a known program" "100.101.102.103:3000" check
tailscale_on; FUNNEL='"AllowFunnel": {"server.example.ts.net:443": true}' refuses "Tailscale Funnel" "WRONG $public: Funnel is on" check
# Userspace networking: no listener to see, and Funnel can still be on.
setup; FUNNEL='"AllowFunnel": {"server.example.ts.net:443": true}' refuses "Funnel without a listener" "WRONG $public: Funnel is on" check
setup; TAILSCALE_EXIT=1 refuses "a Tailscale that does not answer" "WRONG $public: Tailscale runs but does not answer" check
setup; TAILSCALE_EXIT=1 PGREP_EXIT=127 refuses "a Tailscale nobody can look for" "WRONG $public" check
setup; TAILSCALE_EXIT=1 PGREP_EXIT=1 run check || fail "check: a stopped Tailscale is a failure: $(cat "$work/out")"
grep -q "^ok .*$public" "$work/out" || fail "check: silent about a stopped Tailscale"
# Logged out, the real program answers {} with exit 0: the stub's default.
setup; run check || fail "check: a logged-out Tailscale is a failure: $(cat "$work/out")"
# Without Tailscale: not called, no line, still ok. Only the system's own folders, in case this machine has it.
setup; mv "$bin/tailscale" "$work/tailscale.stub"
PATH=/usr/bin:/bin:/usr/sbin:/sbin run check || fail "check: needs Tailscale: $(cat "$work/out")"
! grep -qi tailscale "$work/out" "$work/calls" || fail "check: talks about a Tailscale that is not there"
mv "$work/tailscale.stub" "$bin/tailscale"
# Without root, ss does not name the programs.
setup; WITH_SUDO=sudo run check || fail "check with sudo: $(cat "$work/out")"
grep -qx 'sudo ss -Hltnp' "$work/calls" || fail "check: ss does not run as root with the programs' names"
setup; rm "$work/ss"; refuses "a list of ports that can't be read" "ss can't list" check
setup; HEALTH_CODE=200 refuses "service details in public" "WRONG.*health" check https://api.example.org
setup; VISITOR_HEALTH=200 refuses "a visitor taken for this machine" "WRONG.*hidden from visitors" check
! grep -q 'aaaaaaaa' "$work/calls" || fail "check: the health token is on a command line"
setup; ENABLED=disabled refuses "a service that does not start at boot" "WRONG.*boot" check

setup
run passwords || fail "passwords: $(cat "$work/out")"
[ "$(cat "$work/sql")" = "ALTER ROLE \"artlens\" PASSWORD 'abc123';" ] || fail "passwords: sent $(cat "$work/sql")"
! grep -q abc123 "$work/calls" || fail "passwords: a password on a command line"
grep -q 'uv run python -m artlens_ai.setup_api_user' "$work/calls" || fail "passwords: the API's roles were left alone"

setup; rm -f "$work/sql"
DB_PASSWORD="x'; DROP" refuses "a password that could end the SQL text" "letters and digits" passwords
[ ! -e "$work/sql" ] || fail "passwords: an unsafe password reached the database"

((failures == 0)) && echo "all own-server checks passed" || exit 1
