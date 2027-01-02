#!/usr/bin/env bash
# Check the config of InstaBox once our own server answers first (#531, #711): an old app's request is
# passed on whole and to the right host, the Worker's is answered here and never passed on, and nothing
# else can be reached through it. It runs the real Caddy twice in one container: the config itself, and a
# stand-in for both the new address behind HTTPS and this machine's own API.
# Needs Docker. Run: bash infra/tests/test_forward.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
forward="$here/instabox/forward.Caddyfile"
CADDY=caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
work=$(mktemp -d)
box=artlens-forward-test-$$
secret=$(printf 'a1%.0s' {1..32})
trap 'docker rm -f "$box" >/dev/null 2>&1 || true; rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

# Docker's own network is the InstaBox proxy here: only what comes from it may name the visitor.
sed 's#@HOST@#0.0.0.0#g; s#@TRUSTED@#172.16.0.0/12 192.168.0.0/16 10.0.0.0/8#g; s#@NEW_HOST@#api.example.org#g' "$forward" > "$work/Caddyfile"
cat > "$work/new" <<'NEW'
{
	admin off
	skip_install_trust
	auto_https disable_redirects
}
https://api.example.org {
	tls internal
	header Server cloudflare
	respond /echo "{http.request.body}"
	handle /cut {
		reverse_proxy 127.0.0.1:9000
	}
	respond /v1/refused `{"detail":"Invalid or missing API key"}` 401
	header /v1/busy Retry-After 60
	respond /v1/busy 429
	respond <<TEXT
		{http.request.method} {http.request.host} {http.request.uri}
		key={http.request.header.X-API-Key} team={http.request.header.X-Team-Key} results={http.request.header.X-Results-Key} install={http.request.header.X-Install-Id}
		origin={http.request.header.Origin} agent={http.request.header.User-Agent} type={http.request.header.Content-Type}
		sent=[{http.request.header.X-Forwarded-For}{http.request.header.X-Forwarded-Host}{http.request.header.X-Forwarded-Proto}{http.request.header.Forwarded}{http.request.header.X-Real-IP}{http.request.header.True-Client-IP}{http.request.header.CF-Connecting-IP}{http.request.header.CF-IPCountry}]
		visitor={http.request.header.X-ArtLens-Visitor} secret={http.request.header.X-ArtLens-Forwarder}
		body={http.request.body}
		TEXT
}
https://other.example.org {
	tls internal
	respond "another server"
}
http://127.0.0.1:8001 {
	header Server uvicorn
	respond /echo "{http.request.body}"
	respond <<TEXT
		InstaBox's API {http.request.method} {http.request.uri} key={http.request.header.X-API-Key}
		for=[{http.request.header.X-Forwarded-For}] others=[{http.request.header.Forwarded}{http.request.header.X-Real-IP}{http.request.header.X-ArtLens-Visitor}{http.request.header.X-ArtLens-Forwarder}{http.request.header.X-ArtLens-Hop}]
		TEXT
}
NEW
# The new server's names lead back into the container, so nothing outside is ever asked.
docker run -d --name "$box" --add-host api.example.org:127.0.0.1 --add-host other.example.org:127.0.0.1 \
  -p 127.0.0.1::8000 --entrypoint sleep "$CADDY" 600 >/dev/null
tar -cf - -C "$work" Caddyfile new | docker exec -i "$box" tar -xf - -C /tmp
docker exec "$box" sh -c "echo $secret > /etc/caddy/forward-secret"
docker exec "$box" caddy validate --config /tmp/Caddyfile --adapter caddyfile >/dev/null 2>&1 || fail "Caddy refuses the config"
at=http://$(docker port "$box" 8000/tcp | head -1)
ca=/data/caddy/pki/authorities/local/root.crt

ask() { curl -s --max-time 30 "$@" || true; }
code() { ask -o /dev/null -w '%{http_code}' "$@"; }
start_forwarder() { # the certificates it trusts
  docker exec "$box" sh -c 'while pkill -f "[/]tmp/Caddyfile"; do sleep 0.1; done'   # [/]: not this command itself
  docker exec -d -e SSL_CERT_FILE="$1" "$box" sh -c 'exec caddy run --config /tmp/Caddyfile --adapter caddyfile 2>>/tmp/log'
}
wait_for() { # wanted status
  for _ in $(seq 1 75); do [ "$(code "$at/status")" = "$1" ] && return 0; sleep 0.2; done
  fail "waited in vain for $1 from the forwarder"
}
has() { # what, answer, wanted line
  grep -qxF -- "$3" <<<"$2" || fail "$1: no line '$3' in: $2"
}

# 1. The new server is down, or has a certificate nobody vouches for: a plain error, nothing passed on.
start_forwarder "$ca"
wait_for 502
[ "$(ask "$at/status")" = '{"detail":"Service unavailable. Try again shortly."}' ] || fail "new server down: $(ask "$at/status")"
docker exec -d "$box" caddy run --config /tmp/new --adapter caddyfile
for _ in $(seq 1 75); do docker exec "$box" test -s "$ca" && break; sleep 0.2; done
start_forwarder "$ca"
wait_for 200
start_forwarder /etc/ssl/certs/ca-certificates.crt
wait_for 502
start_forwarder "$ca"
wait_for 200

# 2. Method, address, keys and body arrive, at the new host.
for method in GET POST PUT DELETE OPTIONS; do
  has "$method" "$(ask -X "$method" "$at/v1/x?a=1&b=%20c")" "$method api.example.org /v1/x?a=1&b=%20c"
done
grep -q '^			header_up Host @NEW_HOST@$' "$forward" || fail "the host name is left to the Caddy version"
got=$(ask "$at/v1/scan" -A 'ArtLens/1' -H 'Origin: https://site.example' -H 'X-API-Key: scan-key' -H 'X-Team-Key: team-key' \
  -H 'X-Results-Key: results-key' -H 'X-Install-Id: an-install' -H 'Content-Type: text/plain' --data-binary 'the photo')
has "keys" "$got" "key=scan-key team=team-key results=results-key install=an-install"
has "other headers" "$got" "origin=https://site.example agent=ArtLens/1 type=text/plain"
has "the body" "$got" "body=the photo"

# 3. The answers come back as they are, without naming the servers.
[ "$(ask -w ' %{http_code}' "$at/v1/refused")" = '{"detail":"Invalid or missing API key"} 401' ] || fail "a refusal is changed"
headers=$(ask -D - -o /dev/null "$at/v1/busy")
[[ "$headers" == *" 429 "* && "$headers" == *"Retry-After: 60"* ]] || fail "a 429 is changed: $headers"
grep -qi '^Strict-Transport-Security: max-age=31536000' <<<"$headers" || fail "no HSTS: $headers"
! grep -qiE '^(Server|Via):' <<<"$headers" || fail "the servers are named: $headers"

# 4. The body limits are those of the API's own Caddy, and the largest upload gets through unharmed.
limits() { grep -E '^[[:space:]]*(@too_big expression|max_size) ' "$1" || true; }
[ "$(limits "$forward" | wc -l)" -eq 2 ] && [ "$(limits "$forward")" = "$(limits "$here/instabox/Caddyfile")" ] || fail "the limits are not those of Caddyfile"
dd if=/dev/urandom of="$work/largest" bs=1048576 count=80 2>/dev/null
ask "$at/echo" -H 'Content-Type: image/jpeg' --data-binary "@$work/largest" -o "$work/back"
cmp -s "$work/largest" "$work/back" || fail "an 80 MiB upload does not arrive whole"
dd if=/dev/zero of="$work/too_big" bs=1048576 count=82 2>/dev/null
[ "$(code "$at/echo" --data-binary "@$work/too_big")" = 413 ] || fail "a body over the limit is passed on"
[ "$(code "$at/echo" -H 'Transfer-Encoding: chunked' --data-binary "@$work/too_big")" = 413 ] || fail "a chunked body over the limit is passed on"

# 5. /health stays hidden, however it is written.
for path in /health /health/ /health?x=1 /%68ealth //health /x/../health /HEALTH; do
  [ "$(ask --path-as-is -H 'X-Health-Token: t' -w ' %{http_code}' "$at$path")" = '{"detail":"Not Found"} 404' ] || fail "$path is passed on"
done

# 6. No address is sent along, neither the caller's nor a made-up one.
got=$(ask "$at/v1/scan" -H 'X-Forwarded-For: 198.51.100.9' -H 'X-Forwarded-Host: a.example' -H 'X-Forwarded-Proto: https' \
  -H 'Forwarded: for=198.51.100.9' -H 'X-Real-IP: 198.51.100.9' -H 'True-Client-IP: 198.51.100.9' \
  -H 'CF-Connecting-IP: 198.51.100.9' -H 'CF-IPCountry: XX')
has "made-up addresses" "$got" "sent=[]"

# The visitor's own address goes in a header of its own, with the secret. A caller's are replaced.
for visitor in 198.51.100.9 203.0.113.7; do
  has "the visitor" "$(ask "$at/v1/scan" -H "X-Forwarded-For: $visitor" -H 'X-ArtLens-Visitor: 127.0.0.1' -H 'X-ArtLens-Forwarder: guess')" "visitor=$visitor secret=$secret"
done
has "a made-up address before the real one" "$(ask "$at/v1/scan" -H 'X-Forwarded-For: 127.0.0.1, 203.0.113.7')" "visitor=203.0.113.7 secret=$secret"

# The scans are counted in the log, and it holds no address and no key.
docker exec "$box" sh -c ': > /tmp/log'
ask "$at/v1/scan?a=1" -X POST -H 'X-Forwarded-For: 203.0.113.7' -H 'X-API-Key: scan-key' >/dev/null
ask "$at/v1/contributions/a-code" -X DELETE >/dev/null
# The new server hangs up in the middle of an answer: Caddy warns about it.
docker exec -d "$box" sh -c "(printf 'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf'; sleep 1) | nc -l -p 9000"
sleep 1
ask "$at/cut?q=a-code" -H 'X-Forwarded-For: 203.0.113.7' -H 'X-API-Key: scan-key' >/dev/null
log=$(docker exec "$box" cat /tmp/log)
grep -q 'incomplete response' <<<"$log" || fail "the cut answer is not in the log: $log"
[ "$(grep -c '/v1/scan' <<<"$log")" = 1 ] || fail "a scan is not one line in the log: $log"
! grep -qE '203\.0\.113\.7|scan-key|a1a1a1|a-code|_ip"' <<<"$log" || fail "the log says too much: $log"

# 7. No open proxy: whatever server a caller names, only the new one is asked.
has "another Host" "$(ask -H 'Host: other.example.org' "$at/v1/x")" "GET api.example.org /v1/x"
has "used as a proxy" "$(ask --proxy "$at" http://other.example.org/v1/x)" "GET api.example.org /v1/x"
[[ "$(ask -k --proxy "$at" --proxytunnel https://other.example.org/)" != *"another server"* ]] || fail "it opens a tunnel to another server"

# 8. What the Worker sends here is answered by this machine's own API, for the visitor the Worker names.
from_worker=(-H 'X-ArtLens-Hop: 1' -H "X-ArtLens-Forwarder: $secret" -H 'X-ArtLens-Visitor: 203.0.113.7')
got=$(ask "$at/v1/scan?a=1" -X POST "${from_worker[@]}" -H 'X-API-Key: scan-key' -H 'X-Forwarded-For: 198.51.100.9' \
  -H 'Forwarded: for=198.51.100.9' -H 'X-Real-IP: 198.51.100.9')
has "the Worker's request" "$got" "InstaBox's API POST /v1/scan?a=1 key=scan-key"
has "the Worker's visitor" "$got" "for=[203.0.113.7] others=[]"
has "an IPv6 visitor" "$(ask "$at/v1/x" -H 'X-ArtLens-Hop: 1' -H "X-ArtLens-Forwarder: $secret" -H 'X-ArtLens-Visitor: 2001:db8::7')" "for=[2001:db8::7] others=[]"
headers=$(ask -D - -o /dev/null "$at/v1/x" "${from_worker[@]}")
! grep -qiE '^(Server|Via):' <<<"$headers" || fail "InstaBox's API is named: $headers"
ask "$at/echo" "${from_worker[@]}" -H 'Content-Type: image/jpeg' --data-binary "@$work/largest" -o "$work/back"
cmp -s "$work/largest" "$work/back" || fail "the Worker's body does not arrive whole"
[ "$(code "$at/health" "${from_worker[@]}")" = 404 ] || fail "the Worker reaches /health"

# 9. The mark alone gains nothing, and nothing marked is ever passed on, so no request goes in a circle.
refused() { # what, curl's arguments
  local got; got=$(ask -w ' %{http_code}' "$at/v1/x" "${@:2}")
  [ "$got" = '{"detail":"Service unavailable. Try again shortly."} 403' ] || fail "$1: $got"
}
refused "the mark alone" -H 'X-ArtLens-Hop: 1'
refused "an empty mark" -H 'X-ArtLens-Hop;'
refused "a wrong secret" -H 'X-ArtLens-Hop: 1' -H "X-ArtLens-Forwarder: ${secret/a1/b2}" -H 'X-ArtLens-Visitor: 127.0.0.1'
refused "an empty secret" -H 'X-ArtLens-Hop: 1' -H 'X-ArtLens-Forwarder;' -H 'X-ArtLens-Visitor: 127.0.0.1'
refused "the placeholder itself" -H 'X-ArtLens-Hop: 1' -H 'X-ArtLens-Forwarder: {file./etc/caddy/forward-secret}' -H 'X-ArtLens-Visitor: 127.0.0.1'
refused "no visitor" -H 'X-ArtLens-Hop: 1' -H "X-ArtLens-Forwarder: $secret"
refused "a visitor that is no address" -H 'X-ArtLens-Hop: 1' -H "X-ArtLens-Forwarder: $secret" -H 'X-ArtLens-Visitor: a, 127.0.0.1'
# Without the secret on this machine, an empty one would otherwise be right.
docker exec "$box" sh -c ': > /etc/caddy/forward-secret'
refused "no secret on this machine" -H 'X-ArtLens-Hop: 1' -H 'X-ArtLens-Forwarder;' -H 'X-ArtLens-Visitor: 127.0.0.1'
docker exec "$box" rm /etc/caddy/forward-secret
refused "no secret file" -H 'X-ArtLens-Hop: 1' -H 'X-ArtLens-Forwarder;' -H 'X-ArtLens-Visitor: 127.0.0.1'

((failures == 0)) && echo "all forwarding checks passed" || exit 1
