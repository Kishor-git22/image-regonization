#!/usr/bin/env bash
# Install ArtLens as services on our own Linux server (#531). docs/own-server.md has every step.
#
#   install.sh api                        the API, Caddy and the backup timers; they start at boot
#   install.sh tunnel <tunnel id> <host>  the Cloudflare Tunnel that publishes the API at https://<host>
#   install.sh check [https://<host>]     what runs, and what the network and the world can reach
#   install.sh passwords                  after a restore: set the database passwords to those in .env
#
# It reuses the InstaBox unit, Caddyfile and backup units, so both servers run the same setup.
# Safe to run again. Run it from the checkout as the login user; it asks for sudo itself.
set -euo pipefail

cd "${ARTLENS_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
SUDO=${SUDO-sudo}
SYSTEMD_DIR=${SYSTEMD_DIR:-/etc/systemd/system}
CADDYFILE=${CADDYFILE:-/etc/caddy/Caddyfile}
CLOUDFLARED_DIR=${CLOUDFLARED_DIR:-/etc/cloudflared}
ENV_FILE=${ENV_FILE:-.env}
ATTEMPTS=${ATTEMPTS:-20}
WAIT_SECONDS=${WAIT_SECONDS:-3}
LOCAL=http://127.0.0.1:8000
VISITOR=203.0.113.7   # an address reserved for examples, standing in for a visitor

die() { echo "install: $*" >&2; exit 1; }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$@" || true; }

# The InstaBox Caddyfile with this server's answers. Only cloudflared and this machine can reach
# 127.0.0.1, so Caddy takes the visitor's address from CF-Connecting-IP. Cloudflare sets that header
# itself, whatever the visitor sent. Without it, a request is from this machine.
# After the move, InstaBox passes old apps' requests on (infra/instabox/forward.Caddyfile). Cloudflare
# then names InstaBox, so the visitor's address is believed from X-ArtLens-Visitor, but only with the
# secret both servers hold. With no file the secret is an empty text, and a caller can send the header
# twice: so a request with an empty one is never believed, whatever else it sends.
caddyfile() {
  sed -e 's#@HOST@#127.0.0.1#g; s#@TRUSTED@#127.0.0.1/32#g' \
    -e 's#^\([[:space:]]*\)trusted_proxies_strict$#&\
\1client_ip_headers CF-Connecting-IP#' infra/instabox/Caddyfile |
    while IFS= read -r line; do
      case "$line" in
        *'reverse_proxy 127.0.0.1:8001 {') cat <<'FORWARDED'
	@instabox {
		header_regexp X-ArtLens-Forwarder ^[0-9a-f]{64}$
		header X-ArtLens-Forwarder {file./etc/caddy/forward-secret}
		not header X-ArtLens-Forwarder ""
		header_regexp visitor X-ArtLens-Visitor ^[0-9a-fA-F.:]+$
	}
	vars visitor {client_ip}
	vars @instabox visitor {re.visitor.0}

FORWARDED
          printf '%s\n' "$line" ;;
        *'header_up X-Forwarded-For {client_ip}')
          printf '\t\theader_up X-Forwarded-For {vars.visitor}\n\t\theader_up -X-ArtLens-Forwarder\n\t\theader_up -X-ArtLens-Visitor\n' ;;
        *) printf '%s\n' "$line" ;;
      esac
    done
}

unit() { sed "s#@USER@#$(whoami)#g; s#@DIR@#$PWD#g; s#@HOME@#$HOME#g" "$1"; }

put() { # file, from standard input
  $SUDO mkdir -p "$(dirname "$1")"
  $SUDO tee "$1" >/dev/null
}

# This address is the only warning when backups stop. It is a secret: never print it.
warn_without_monitor() {
  grep -qE "^BACKUP_PING_URL=[\"']?https://" "$HOME/.config/artlens-backup.env" 2>/dev/null \
    || echo "WARNING: nobody is told when backups fail or stop: set BACKUP_PING_URL (docs/own-server.md step 6)"
}

wait_for_api() {
  for _ in $(seq 1 "$ATTEMPTS"); do
    if [[ "$(curl -fsS --max-time 5 "$LOCAL/status" 2>/dev/null || true)" == *'"status":"ok"'* ]]; then return 0; fi
    sleep "$WAIT_SECONDS"
  done
  die "the API is not healthy; see: journalctl -u artlens-api -u caddy"
}

install_api() {
  case "$PWD$(whoami)$HOME" in *[!A-Za-z0-9/._-]*) die "unexpected characters in the path or user name" ;; esac
  [ "$(whoami)" != root ] || die "run this as the login user, not root"
  for tool in docker uv caddy restic curl; do
    command -v "$tool" >/dev/null || die "$tool is not installed (docs/own-server.md step 1)"
  done
  [ -x .venv/bin/uvicorn ] || die "run first: uv sync --all-packages --locked"
  [ -n "$(find "$ENV_FILE" -perm 600 2>/dev/null)" ] || die "$ENV_FILE must exist and be private (chmod 600 $ENV_FILE)"
  # Every request reaches Caddy from 127.0.0.1 here, so /health must have its second lock.
  grep -q '^HEALTH_TOKEN=.\{32,\}' "$ENV_FILE" || die "HEALTH_TOKEN in $ENV_FILE needs at least 32 characters"

  local new
  new=$(mktemp)
  caddyfile > "$new"
  caddy validate --config "$new" --adapter caddyfile || { rm -f "$new"; die "Caddy refuses its config; nothing was installed"; }
  put "$CADDYFILE" < "$new"
  rm -f "$new"
  unit infra/instabox/artlens-api.service | put "$SYSTEMD_DIR/artlens-api.service"
  unit "infra/instabox/artlens-backup@.service" | put "$SYSTEMD_DIR/artlens-backup@.service"
  put "$SYSTEMD_DIR/artlens-backup.timer" < infra/instabox/artlens-backup.timer
  put "$SYSTEMD_DIR/artlens-backup-verify.timer" < infra/instabox/artlens-backup-verify.timer
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable docker artlens-api caddy
  $SUDO systemctl restart artlens-api   # before Caddy, which needs port 8000 free
  $SUDO systemctl restart caddy
  wait_for_api
  if [ -f "$HOME/.config/artlens-backup.env" ]; then
    $SUDO systemctl enable --now artlens-backup.timer artlens-backup-verify.timer
    warn_without_monitor
  else
    echo "install: nightly backups are NOT on yet: do docs/own-server.md step 6, then run this again"
  fi
  echo "install: the API runs, and starts by itself after a reboot"
}

install_tunnel() { # tunnel id, hostname
  [[ ${1:-} =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] || die "usage: install.sh tunnel <tunnel id> <hostname>"
  [[ ${2:-} =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || die "the hostname looks wrong: ${2:-}"
  local secret="$HOME/.cloudflared/$1.json"
  if [ -f "$secret" ]; then
    $SUDO mkdir -p "$CLOUDFLARED_DIR"
    $SUDO install -m 600 "$secret" "$CLOUDFLARED_DIR/artlens.json"
  fi
  $SUDO test -f "$CLOUDFLARED_DIR/artlens.json" || die "no $secret: run first: cloudflared tunnel create artlens"
  sed "s#@TUNNEL@#$1#; s#@HOSTNAME@#$2#" infra/own-server/cloudflared.yml | put "$CLOUDFLARED_DIR/artlens.yml"
  # The service is not root: it must read the rules whatever this shell's umask. The secret stays 600.
  $SUDO chmod 755 "$CLOUDFLARED_DIR"
  $SUDO chmod 644 "$CLOUDFLARED_DIR/artlens.yml"
  put "$SYSTEMD_DIR/artlens-tunnel.service" < infra/own-server/artlens-tunnel.service
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable artlens-tunnel
  $SUDO systemctl restart artlens-tunnel
  echo "install: the tunnel runs; now: bash infra/own-server/install.sh check https://$2"
}

health_header() { printf 'X-Health-Token: %s\n' "$(sed -n 's/^HEALTH_TOKEN=//p' "$ENV_FILE")"; }

bad=0
report() { # what, got, wanted
  if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "WRONG $1: $2, expected $3"; bad=1; fi
}

check() { # optional public address
  local url=${1:-} name open cluster listing tailscale funnel
  for name in docker artlens-api caddy artlens-backup.timer artlens-backup-verify.timer ${url:+artlens-tunnel}; do
    report "$name starts at boot" "$(systemctl is-enabled "$name" 2>/dev/null || true)" enabled
    report "$name runs" "$(systemctl is-active "$name" 2>/dev/null || true)" active
  done
  # Anything but SSH that listens beyond this machine, whatever its port. 172.17.0.1 is Docker's own
  # address, where docs/metrics.md lets its containers read the metrics; the network can't reach it.
  # A port bound to the loopback device (%lo) is this machine's only, whatever its address: Tailscale's
  # userspace networking has one.
  # The cluster's own ports (docs/kubernetes.md) listen everywhere, and its firewall closes them to the network.
  cluster='^$'
  if [ "$(systemctl is-active artlens-k3s-firewall 2>/dev/null || true)" = active ]; then cluster=':(2379|2380|6443|6444|102[45][0-9])$'; fi
  # Tailscale's own listeners, the optional private way to Grafana (docs/own-server.md): only its
  # program, alone, on its own address ranges. Root, or ss does not say which program listens.
  tailscale='^LISTEN +[0-9]+ +[0-9]+ +(100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+|\[fd7a:115c:a1e0:[0-9a-f:]+\])(%tailscale0)?:[0-9]+ +[^ ]+ +users:\(\("tailscaled",pid=[0-9]+,fd=[0-9]+\)\) *$'
  listing=$($SUDO ss -Hltnp) || die "ss can't list the open ports"
  open=$(grep -vE "$tailscale" <<<"$listing" | awk '{print $4}' | grep -vE "$cluster" | grep -vE '^([^ ]+%lo|127\.[0-9.]+(%[a-z0-9]+)?|\[::1\]|\[::ffff:127\.[0-9.]+\]|172\.17\.0\.1):[0-9]+$' | grep -vE ':22$' | sort -u | tr '\n' ' ' || true)
  report "nothing but SSH listens on the network" "${open:-none}" none
  # Funnel puts a port on the public internet, and without a listener in the list above when Tailscale
  # uses userspace networking. Logged out, it answers {}. Stopped, it can't answer and publishes nothing.
  if command -v tailscale >/dev/null; then
    if funnel=$(tailscale serve status --json 2>/dev/null); then
      case "$funnel" in *AllowFunnel*) funnel="Funnel is on" ;; *) funnel=off ;; esac
    else
      funnel=0; pgrep -x tailscaled >/dev/null || funnel=$?   # 1: no such program runs
      if [ "$funnel" = 1 ]; then funnel=off; else funnel="Tailscale runs but does not answer"; fi
    fi
    report "Tailscale puts nothing on the public internet" "$funnel" off
  fi
  report "/status answers" "$(code "$LOCAL/status")" 200
  # With the real token, so only the address decides. It goes to curl in a file, never as an argument.
  report "/health answers this machine" "$(code -H @<(health_header) "$LOCAL/health")" 200
  report "/health is hidden from visitors" "$(code -H @<(health_header) -H "CF-Connecting-IP: $VISITOR" "$LOCAL/health")" 404
  if [ -n "$url" ]; then
    [[ $url =~ ^https://[a-z0-9.-]+$ ]] || die "the address must look like https://<host>"
    report "$url/status answers" "$(code "$url/status")" 200
    report "$url/health is hidden" "$(code "$url/health")" 404
    report "$url/docs is hidden" "$(code "$url/docs")" 404
    report "$url/v1/scan needs a key" "$(code -X POST "$url/v1/scan")" 401
    report "plain http moves to https" "$(code "http://${url#https://}/status")" 301
  fi
  warn_without_monitor   # not WRONG: a server set up without it keeps working
  [ "$bad" = 0 ] || die "something above is WRONG"
  echo "install: all checks passed"
}

# A restore also brings back the old server's database passwords. The new ones go in through the
# container's own environment, never on a command line.
passwords() {
  # shellcheck disable=SC2016 # the container's shell expands these, not this one
  docker compose --env-file "$ENV_FILE" -f infra/docker-compose.yml exec -T postgres sh -c '
    case "$POSTGRES_PASSWORD" in (*[!A-Za-z0-9]* | "") echo "POSTGRES_PASSWORD must be letters and digits" >&2; exit 1 ;; esac
    printf "ALTER ROLE \"%s\" PASSWORD '\''%s'\'';\n" "$POSTGRES_USER" "$POSTGRES_PASSWORD" |
      psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
  uv run python -m artlens_ai.migrate
  uv run python -m artlens_ai.setup_api_user
  echo "install: the database passwords are those in $ENV_FILE"
}

case "${1:-}" in
  api) install_api ;;
  tunnel) install_tunnel "${2:-}" "${3:-}" ;;
  check) check "${2:-}" ;;
  passwords) passwords ;;
  caddyfile) caddyfile ;;   # print it, for the tests
  *) die "usage: install.sh api | tunnel <tunnel id> <hostname> | check [https://<host>] | passwords" ;;
esac
