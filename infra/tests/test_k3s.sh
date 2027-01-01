#!/usr/bin/env bash
# Check the k3s setup for our own server (#534): the cluster's ports are closed to the network before
# the cluster starts, passwords stay out of commands, copy-data only reads the live side, and removing
# the cluster can't delete the real pictures. The firewall rules run in the real nft, with real
# connections. Every other outside command is a stand-in. Needs Docker.
# Run: bash infra/tests/test_k3s.sh
# shellcheck disable=SC2015 # "check && check || fail": fail is meant to run when either check is false
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
install="$here/k3s/install.sh"
UBUNTU=ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
NFT=artlens-k3s-firewall-test   # the image, kept so that the next run is quick
work=$(mktemp -d)
box=artlens-k3s-test-$$
trap 'docker rm -f "$box" "$box-peer" >/dev/null 2>&1 || true; rm -rf -- "$work"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

# 1. The firewall, in a container that plays the server. A second container is the other end of two
#    cables: "net0", the network, and "cni0", the pods. Neither container has any other network.
docker build -q -t "$NFT" - > /dev/null <<DOCKERFILE
FROM $UBUNTU
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends nftables iproute2 python3-minimal >/dev/null
DOCKERFILE
ipv6=(--sysctl net.ipv6.conf.all.disable_ipv6=0 --sysctl net.ipv6.conf.default.disable_ipv6=0)
docker run -d --name "$box" --network none --cap-add NET_ADMIN "${ipv6[@]}" "$NFT" sleep 300 >/dev/null
# It shares the process list, so that it can hand over one end of each cable.
docker run -d --name "$box-peer" --network none --cap-add NET_ADMIN "${ipv6[@]}" --pid "container:$box" "$NFT" sleep 300 >/dev/null
docker exec "$box-peer" sh -ec '
  ip link add net0 type veth peer name there0; ip link add cni0 type veth peer name there1
  ip link set net0 netns 1; ip link set cni0 netns 1
  ip addr add 10.1.0.2/24 dev there0; ip addr add fd01::2/64 dev there0 nodad; ip addr add 10.2.0.2/24 dev there1
  ip link set there0 up; ip link set there1 up'
docker exec "$box" sh -ec '
  ip addr add 10.1.0.1/24 dev net0; ip addr add fd01::1/64 dev net0 nodad; ip addr add 10.2.0.1/24 dev cni0
  ip link set net0 up; ip link set cni0 up; ip link set lo up'

cat > "$work/ports.py" <<'PY'
import socket, sys, threading, time
TCP = [22, 8000, 2379, 2380, 6443, 6444, 10248, 10250, 10259, 30000, 30080, 32767]
UDP = [5353, 8472, 30000]
both = [("tcp", p) for p in TCP] + [("udp", p) for p in UDP]
opened = []
def serve(kind, port):
    s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM if kind == "tcp" else socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    s.bind(("::", port))
    if kind == "tcp":
        s.listen(50)
    while True:
        if kind == "tcp":
            s.accept()[0].close()
        else:
            s.sendto(b"yes", s.recvfrom(9)[1])
def ask(kind, port):
    family = socket.AF_INET6 if ":" in sys.argv[1] else socket.AF_INET
    s = socket.socket(family, socket.SOCK_STREAM if kind == "tcp" else socket.SOCK_DGRAM)
    s.settimeout(1.5)
    try:
        s.connect((sys.argv[1], port))
        if kind == "udp":
            s.send(b"?"); s.recv(9)
        opened.append((kind, port))
    except OSError:
        pass
threads = [threading.Thread(target=serve if sys.argv[1] == "serve" else ask, args=a) for a in both]
for t in threads: t.start()
for t in threads: t.join()
print(" ".join("%s/%d" % one for one in both if one in opened))
PY
for name in "$box" "$box-peer"; do docker exec -i "$name" sh -c 'cat > /tmp/ports.py' < "$work/ports.py"; done
docker exec -i "$box" sh -c 'cat > /tmp/firewall.nft' < "$here/k3s/firewall.nft"
docker exec -d "$box" python3 /tmp/ports.py serve
everything="tcp/22 tcp/8000 tcp/2379 tcp/2380 tcp/6443 tcp/6444 tcp/10248 tcp/10250 tcp/10259 tcp/30000 tcp/30080 tcp/32767 udp/5353 udp/8472 udp/30000"
public="tcp/22 tcp/8000 udp/5353"
opens() { # what, container, address, wanted
  local got; got=$(docker exec "$2" python3 /tmp/ports.py "$3" 2>&1 || true)
  [ "$got" = "$4" ] || fail "firewall: $1 reaches '$got', expected '$4'"
}
for _ in $(seq 20); do [ "$(docker exec "$box" python3 /tmp/ports.py 127.0.0.1)" = "$everything" ] && break; sleep 0.2; done
opens "the network, without the rules," "$box-peer" 10.1.0.1 "$everything"
opens "the network over IPv6, without the rules," "$box-peer" fd01::1 "$everything"
for round in first second; do
  docker exec "$box" nft -f /tmp/firewall.nft || fail "firewall: nft refuses the file the $round time"
done
opens "the network" "$box-peer" 10.1.0.1 "$public"
opens "the network over IPv6" "$box-peer" fd01::1 "$public"
opens "a pod" "$box-peer" 10.2.0.1 "$everything"
opens "the server itself" "$box" 127.0.0.1 "$everything"
opens "the server at its own network address" "$box" 10.1.0.1 "$everything"
# "install.sh check" counts these lines. Loaded twice, each rule is still there once.
[ "$(docker exec "$box" nft list table inet artlens_k3s | grep -c ' drop$')" = 2 ] || fail "firewall: not two drop rules, as 'check' expects"

unit="$here/k3s/artlens-k3s-firewall.service"
grep -q '^Before=k3s.service$' "$unit" && grep -q '^RequiredBy=k3s.service$' "$unit" || fail "firewall: k3s can start without it"
grep -q '^WantedBy=multi-user.target$' "$unit" || fail "firewall: does not start at boot"
grep -q '^ExecStart=/usr/sbin/nft -f /etc/artlens/k3s-firewall.nft$' "$unit" || fail "firewall: loads another file than the installed one"
config="$here/k3s/config.yaml"
grep -q '^secrets-encryption: true$' "$config" || fail "config: passwords are not encrypted"
grep -q '^write-kubeconfig-mode: "0600"$' "$config" || fail "config: everyone on the server may control the cluster"
grep -q '^disable: \[traefik, servicelb\]$' "$config" || fail "config: k3s opens web ports"

# 2. The install, with every outside command stubbed.
bin="$work/bin"; mkdir -p "$bin"
commit=0123456789abcdef0123456789abcdef01234567
export STUBS="$work"
stub() { # name, body
  # shellcheck disable=SC2016 # the stub expands these when it runs
  { echo '#!/usr/bin/env bash'; printf 'echo "%s $*" >> "$STUBS/calls"\n%s\n' "$1" "${2:-}"; } > "$bin/$1"; chmod +x "$bin/$1"
}
# shellcheck disable=SC2016
{
  stub whoami 'echo "${WHO:-pyro}"'
  stub uname 'echo "${MACHINE:-x86_64}"'
  stub git 'case "$1" in rev-parse) echo 0123456789abcdef0123456789abcdef01234567 ;; status) printf "%s" "${DIRTY:-}" ;; esac'
  stub sha256sum 'read -r _ file; [ "${file##*/}" != "${BAD_FILE:-}" ]'
  stub tar 'mkdir -p "$4/linux-amd64"; echo helm > "$4/linux-amd64/helm"'
  stub install 'mkdir -p "$(dirname "$5")"; cp "$4" "$5"; chmod "$3" "$5"'   # install -D -m MODE FROM TO
  stub stat 'case "$2" in %u) echo 1234 ;; %g) echo 5678 ;; esac'
  stub nft '[ "$1" != list ] || printf "%s" "${RULES-$(printf "a drop\nb drop")}"'
  stub k3s 'case "$1" in secrets-encrypt) echo "Encryption Status: ${ENCRYPTED:-Enabled}" ;; ctr) cat > "$STUBS/image" ;; esac'
  stub systemctl 'case "$*" in
    "restart artlens-k3s-firewall") exit "${FIREWALL_EXIT:-0}" ;;
    "is-active artlens-k3s-firewall") echo "${FIREWALL:-active}" ;;
    is-active*) echo active ;; is-enabled*) echo enabled ;; esac'
  # A different secret each time. OPENSSL_FAILS is the number of the call that fails.
  stub openssl 'n=$(grep -c "^openssl" "$STUBS/calls"); [ "$n" != "${OPENSSL_FAILS:-}" ] || exit 1; echo "topsecret$n"'
  stub sleep '[ "$1" = 2 ] || exec /bin/sleep "$1"'   # the long waits take no time here
  stub helm 'exit "${HELM_EXIT:-0}"'
  stub docker 'case "$*" in save*) echo image ;; *pg_dump*) echo dump; exit "${DUMP_EXIT:-0}" ;; esac'
  stub df 'printf "Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/sda2 9 9 %s 9%% /\n" "$((${FREE_GB:-70} * 1048576))"'
  stub umount '[ -z "${BUSY:-}" ] || exit 32
    awk -v path="$1" "\$2 == path && !done { done = 1; next } { print }" "$STUBS/root/proc/self/mounts" > "$STUBS/mounts"
    cp "$STUBS/mounts" "$STUBS/root/proc/self/mounts"'
  stub kubectl 'case "$*" in
    *"get nodes"*) echo node/artlens ;;
    *"get application artlens"*) [ -n "${ARGOCD:-}" ] ;;
    # With Argo CD the setup job is back at the third look, unless NO_JOB is set.
    *"get job"*) [ -n "${NO_JOB:-}" ] || [ "$(grep -c "get job" "$STUBS/calls")" -lt 3 ] || echo job.batch/artlens-setup ;;
    *"get service"*) [ -z "${NO_CLUSTER:-}" ] || exit 1; printf "%b" "${SERVICES:-ClusterIP\nClusterIP\n}" ;;
    *"get secret"*jsonpath*) [ -s "$STUBS/secret" ] && printf topsecret-new | base64 ;;
    *"get secret"*) [ -s "$STUBS/secret" ] ;;
    *"create secret"*) cat > "$STUBS/secret" ;;
    *"create namespace"*) echo namespace ;;
    *"apply -f -"*) cat >/dev/null ;;
    *readyReplicas*) echo 1 ;; *Available*|*ScalingActive*) echo True ;;
    *pg_restore*) cat > "$STUBS/restored"; exit "${RESTORE_EXIT:-0}" ;;
    *build_index*) exit "${INDEX_EXIT:-0}" ;;
    *"nc -z"*) echo "${ACROSS:-no}" ;;
    *import\ socket*) echo "${REACH:-yes yes yes}" ;;
    *port-forward*) echo "$$" > "$STUBS/forward"
      exec python3 -I -c "import socket, time; s = socket.create_server((\"127.0.0.1\", 26333)); time.sleep(60)" ;;
    esac'
  # Writes a line for each request: method, address and the key that it was given in a file.
  stub curl 'method=GET out=/dev/stdout key="" url=""
    while [ $# -gt 0 ]; do case "$1" in
      -X) method=$2; shift ;; -o) out=$2; shift ;; -H) key=$(cat "${2#@}"); shift ;; -F) [ -s "${2#*@}" ] || exit 26; shift ;;
      -m|--retry) shift ;; http*) url=$1 ;; esac; shift; done
    echo "$method $url ${key#api-key: }" >> "$STUBS/requests"
    if [ -n "${FAILS:-}" ] && [[ "$method $url" == $FAILS ]]; then exit 22; fi
    case "$method $url" in
      *k3s-io/k3s/*/install.sh) printf "echo setup.sh ran with \$INSTALL_K3S_SKIP_DOWNLOAD >> %q/calls\necho cluster-key > %q/root/etc/rancher/k3s/k3s.yaml\n" "$STUBS" "$STUBS" > "$out" ;;
      "GET "*/collections) list=""; for one in ${COLLECTIONS-art words}; do list="$list,{\"name\":\"$one\"}"; done
        echo "{\"result\":{\"collections\":[${list#,}]}}" > "$out" ;;
      "POST "*/snapshots?wait=true) echo "{\"result\":{\"name\":\"${SNAPSHOT:-one.snapshot}\"}}" > "$out" ;;
      *) echo file > "$out" ;;
    esac'
}
setup() {
  rm -rf "${work:?}/app" "${work:?}/root" "${work:?}/home" "${work:?}/staging" "${work:?}/data"
  rm -f "$work/secret" "$work/restored" "$work/forward" "$work/image"
  : > "$work/calls"; : > "$work/requests"
  mkdir -p "$work/app/infra" "$work/home" "$work/staging" "$work/data/"{images,keypoints,keypoints-lowres,vocabulary,models} "$work/root/usr/local/bin" "$work/root/proc/self"
  cp -R "$here/k3s" "$work/app/infra/k3s"
  echo "another cluster" > "$work/other-kubeconfig"
  printf 'QDRANT_PORT=6333\nQDRANT_API_KEY=topsecret-live\n' > "$work/settings"
}
run() {
  env PATH="$bin:$PATH" HOME="$work/home" ARTLENS_DIR="$work/app" SUDO="" ROOT="$work/root" STAGING="$work/staging" \
    ENV_FILE="$work/settings" ARTLENS_DATA="$work/data" KUBECONFIG="$work/other-kubeconfig" DOCKER=docker NAMESPACE=artlens-test TAG="${TAG:-}" \
    bash "$install" "$@" > "$work/out" 2>&1
}
changed() { grep -qE '^helm|^kubectl .*(create|apply|label|delete)' "$work/calls"; }
called() { grep -q -- "$1" "$work/calls"; }
line() { grep -n -m 1 -- "$1" "$work/calls" | cut -d: -f1; }
closed() { # the port-forward is gone; a stopped process may need a moment
  for _ in $(seq 20); do (: < /dev/tcp/127.0.0.1/26333) 2>/dev/null || return 0; sleep 0.1; done
  return 1
}
tidy() { # what: no password in a command or in the output, and nothing left behind
  ! grep -q topsecret "$work/calls" "$work/out" || fail "$1: a password in a command or in the output"
  [ -z "$(ls "$work/staging")" ] || fail "$1: the work folder was left behind"
  [ "$(cat "$work/other-kubeconfig")" = "another cluster" ] || fail "$1: changed the settings of another cluster"
  if [ -s "$work/forward" ] && ! closed; then
    fail "$1: the way into the cluster was left open"; kill "$(cat "$work/forward")"
  fi
}
works() { # what, command...
  local what=$1; shift
  run "$@" || fail "$what: $(cat "$work/out")"
  tidy "$what"
}
refuses() { # what, text it must say, command...
  local what=$1 text=$2; shift 2
  run "$@" && fail "$what: accepted" || true
  grep -q -- "$text" "$work/out" || fail "$what: said $(cat "$work/out")"
  tidy "$what"
}

run && fail "no command: accepted" || true

# cluster
setup; works cluster cluster
[ -n "$(line 'systemctl restart artlens-k3s-firewall')" ] && [ "$(line 'systemctl restart artlens-k3s-firewall')" -lt "$(line 'setup.sh ran')" ] \
  || fail "cluster: k3s was installed before the firewall ran"
[ "$(line 'setup.sh ran')" -lt "$(line 'systemctl restart k3s')" ] || fail "cluster: k3s does not read its new settings"
called 'setup.sh ran with true' || fail "cluster: k3s downloads itself again, unchecked"
called 'systemctl enable artlens-k3s-firewall' || fail "cluster: the firewall does not start at boot"
cmp -s "$here/k3s/firewall.nft" "$work/root/etc/artlens/k3s-firewall.nft" || fail "cluster: the firewall rules are not installed"
[ -n "$(find "$work/root/etc/rancher/k3s/config.yaml" -perm 644)" ] || fail "cluster: kubectl can't read config.yaml and warns on every call"
[ -n "$(find "$work/home/.kube/artlens.yaml" -perm 600)" ] || fail "cluster: the kubeconfig is readable by others"
[ "$(cat "$work/home/.kube/artlens.yaml")" = cluster-key ] || fail "cluster: no kubeconfig"
chmod 644 "$work/home/.kube/artlens.yaml"
works "cluster again" cluster
[ -n "$(find "$work/home/.kube/artlens.yaml" -perm 600)" ] || fail "cluster again: the kubeconfig is readable by others"

for file in k3s setup.sh helm.tar.gz; do
  setup; BAD_FILE=$file refuses "a wrong $file" "nothing was installed" cluster
  [ -z "$(find "$work/root" -type f)" ] && ! called 'setup.sh ran' && ! called systemctl || fail "a wrong $file: something was installed"
done
setup; FAILS='*/k3s' run cluster && fail "a failed download: accepted" || true
[ -z "$(find "$work/root" -type f)" ] || fail "a failed download: something was installed"
setup; FIREWALL_EXIT=1 refuses "a firewall that fails" "k3s was not installed" cluster
[ ! -e "$work/root/usr/local/bin/k3s" ] && ! called 'setup.sh ran' || fail "a firewall that fails: k3s was installed"
setup; WHO=root refuses "root" "not root" cluster
setup; MACHINE=aarch64 refuses "another processor" "x86_64" cluster
! called curl || fail "another processor: it downloaded something"

# build
setup; works build build
[ "$(cat "$work/image")" = image ] && called "docker build .*:$commit" || fail "build: the cluster did not get the image"
setup; DIRTY=' M Dockerfile' refuses "changes that are not committed" "not committed" build
! called 'docker build' || fail "changes that are not committed: built"

# artlens, and its passwords
setup; works artlens artlens
called "helm upgrade --install artlens .*--set-string api.tag=$commit --set-string catalogue.path=$work/data --set api.user=1234 --set api.group=5678" \
  || fail "artlens: the chart got $(grep '^helm' "$work/calls")"
called 'helm upgrade --install .*--take-ownership --force-conflicts' || fail "artlens: Helm can't take over what Argo CD made"
called "stat -c %u $work/data/images" || fail "artlens: the owner of another folder"
called 'pod-security.kubernetes.io/enforce=restricted' || fail "artlens: pods may ask for admin rights"
[ "$(grep -cE '^[A-Z_]+=topsecret[0-9]+$' "$work/secret")" = 6 ] && [ "$(cut -d= -f2 "$work/secret" | sort -u | wc -l | tr -d ' ')" = 6 ] \
  || fail "secrets: not six different passwords"
echo "the first passwords" > "$work/secret"
works "artlens again" artlens
[ "$(cat "$work/secret")" = "the first passwords" ] || fail "secrets: an existing Secret was replaced"
for n in 1 4; do
  setup; OPENSSL_FAILS=$n run artlens && fail "a password that can't be made: accepted" || true
  [ ! -e "$work/secret" ] || fail "a password that can't be made: a Secret without it was stored"
done
for tag in main 0123456 "${commit}0" "$commit,api.user=0"; do
  setup; TAG=$tag refuses "the tag $tag" "full commit" artlens
  ! changed || fail "the tag $tag: something was changed"
done
for folder in images keypoints keypoints-lowres vocabulary models; do
  setup; rmdir "$work/data/$folder"; refuses "a data folder without $folder" "has no folder $folder" artlens
  ! changed || fail "a data folder without $folder: something was changed"
done

setup; ARGOCD=1 refuses "artlens while Argo CD runs" "infra/argocd/install.sh remove" artlens
! changed || fail "artlens while Argo CD runs: something was changed"

# copy-data
ready() { setup; echo passwords > "$work/secret"; }
live_only_read() { # what: reads, and making and deleting snapshots, is all that the live side gets
  local other
  other=$(grep ':6333/' "$work/requests" | grep -vE '^(GET http://127.0.0.1:6333/collections|POST http://127.0.0.1:6333/collections/[a-z]+/snapshots\?wait=true|GET http://127.0.0.1:6333/collections/[a-z]+/snapshots/one.snapshot|DELETE http://127.0.0.1:6333/collections/[a-z]+/snapshots/one.snapshot\?wait=true) topsecret-live$' || true)
  [ -z "$other" ] || fail "$1: the live Qdrant got $other"
  other=$(grep '^docker' "$work/calls" | grep -v 'exec -T postgres sh -c pg_dump ' || true)
  [ -z "$other" ] || fail "$1: the live Postgres got more than pg_dump"
}
deleted() { # what: each snapshot made on the live side was deleted there
  local made gone
  made=$(grep -c '^POST .*:6333/' "$work/requests" || true); gone=$(grep -c '^DELETE .*:6333/' "$work/requests" || true)
  [ "$made" = "$gone" ] || fail "$1: $made live snapshots made, $gone deleted"
}
ready; works copy-data copy-data
live_only_read copy-data; deleted copy-data
[ "$(cat "$work/restored")" = dump ] || fail "copy-data: the catalogue was not copied"
for name in art words; do
  grep -q "^POST http://127.0.0.1:26333/collections/$name/snapshots/upload?wait=true&priority=snapshot topsecret-new$" "$work/requests" || fail "copy-data: $name was not copied"
done
called 'build_index --refill-cache' || fail "copy-data: the cache was not filled"

called 'helm upgrade artlens .*--reuse-values' || fail "copy-data: the setup job was not made again"
ready; ARGOCD=1 works "copy-data with Argo CD" copy-data
! called '^helm' || fail "copy-data with Argo CD: Helm put back an old version"
[ "$(line 'delete job')" -lt "$(line 'get job')" ] && [ "$(grep -c 'get job' "$work/calls")" = 3 ] && [ "$(line 'get job')" -lt "$(line 'wait --for=condition=Complete job')" ] \
  || fail "copy-data with Argo CD: did not wait for the setup job"
ready; ARGOCD=1 NO_JOB=1 refuses "Argo CD that makes no job" "did not make the setup job" copy-data
! called 'rollout restart' && ! called '^helm' || fail "Argo CD that makes no job: it went on"

stops() { # what, the step that fails: copy-data gets that far, tidies up, and does not go on
  run copy-data && fail "$1: accepted" || true
  grep -q -- "$2" "$work/requests" "$work/calls" || fail "$1: it stopped before that: $(cat "$work/out")"
  tidy "$1"; live_only_read "$1"
  ! called 'rollout restart' || fail "$1: it went on"
}
ready; FAILS='GET *:6333/collections' stops "the live list fails" ":6333/collections topsecret-live"
[ ! -e "$work/restored" ] || fail "the live list fails: the catalogue was replaced already"
ready; FREE_GB=14 refuses "a disk that is nearly full" "14 GB of disk is free" copy-data
! called docker && ! grep -q '^POST' "$work/requests" || fail "a disk that is nearly full: something was copied"
ready; COLLECTIONS="" refuses "no live collections" "no search collections" copy-data
ready; COLLECTIONS='../x' refuses "a strange collection" "unexpected name" copy-data
ready; SNAPSHOT='a/../../x' refuses "a strange snapshot" "unexpected name" copy-data
ready; DUMP_EXIT=1 stops "pg_dump fails" "pg_dump"; [ ! -e "$work/restored" ] || fail "pg_dump fails: half a catalogue was restored"
ready; RESTORE_EXIT=1 stops "pg_restore fails" "pg_restore"
ready; FAILS='POST *:6333/*' stops "making a snapshot fails" "^POST .*:6333/"
ready; FAILS='GET *:6333/*/one.snapshot' stops "downloading a snapshot fails" "^GET .*one.snapshot"; deleted "downloading a snapshot fails"
ready; FAILS='POST *:26333/*' stops "uploading a snapshot fails" "^POST .*:26333/"; deleted "uploading a snapshot fails"
! grep -q words "$work/requests" || fail "uploading a snapshot fails: it went on with the next collection"
ready; FAILS='DELETE *' refuses "a live snapshot that can't be deleted" "by hand: art one.snapshot" copy-data
ready; INDEX_EXIT=1 stops "filling the cache fails" "build_index"; deleted "filling the cache fails"
setup; refuses "no Secret yet" "install.sh artlens" copy-data
! called docker && [ ! -s "$work/requests" ] || fail "no Secret yet: something ran"
ready; echo 'QDRANT_PORT=6333' > "$work/settings"; refuses "no live key" "QDRANT_API_KEY" copy-data
ready; python3 -I -c 'import socket, time; s = socket.create_server(("127.0.0.1", 26333)); time.sleep(60)' & taken=$!
for _ in $(seq 50); do (: < /dev/tcp/127.0.0.1/26333) 2>/dev/null && break; sleep 0.1; done
refuses "a port that something else uses" "already in use" copy-data
kill "$taken"; wait "$taken" 2>/dev/null || true
! grep -q ':26333/' "$work/requests" || fail "a port that something else uses: it got the key"

# check
setup; works check check
! grep -q WRONG "$work/out" || fail "check: $(cat "$work/out")"
setup; FIREWALL=inactive refuses "the firewall is off" "WRONG artlens-k3s-firewall runs" check
setup; RULES="" refuses "the rules are gone" "WRONG the firewall rules" check
setup; SERVICES='ClusterIP\nNodePort\n' refuses "a NodePort" "WRONG no Service opens a port" check
setup; SERVICES='LoadBalancer\n' refuses "a LoadBalancer" "WRONG no Service opens a port" check
setup; NO_CLUSTER=1 refuses "a cluster that does not answer" "WRONG no Service opens a port" check
setup; ACROSS=yes refuses "a database open to another pod" "WRONG a database can't call out" check
setup; REACH="yes no yes" refuses "a database that the API can't reach" "WRONG the API reaches" check
setup; ENCRYPTED=Disabled refuses "passwords that are not encrypted" "WRONG passwords" check

# remove
for answer in "" y remove "remove artlens" "remove the cluster" "Remove artlens-test"; do
  setup; refuses "remove, answered '$answer'" "nothing changed" remove <<< "$answer"
  ! changed || fail "remove, answered '$answer': something was removed"
done
setup; works remove remove <<< "remove artlens-test"
called 'helm uninstall artlens --namespace artlens-test' && called 'kubectl delete namespace artlens-test' || fail "remove: nothing was removed"
[ -d "$work/data/images" ] || fail "remove: the pictures are gone"
setup; ARGOCD=1 refuses "remove while Argo CD runs" "infra/argocd/install.sh remove" remove <<< "remove artlens-test"
! changed || fail "remove while Argo CD runs: something was removed"
setup; HELM_EXIT=1 run remove <<< "remove artlens-test" && fail "a helm uninstall that fails: reported as removed" || true

# remove-cluster. k3s's own scripts delete /var/lib/kubelet with rm -rf, and the real pictures are
# mounted in there. So neither script may run while something is still mounted.
pods=/var/lib/kubelet/pods/1234
with_cluster() {
  setup; mkdir -p "$work/home/.kube"; echo cluster-key > "$work/home/.kube/artlens.yaml"
  for name in k3s-killall k3s-uninstall; do
    # shellcheck disable=SC2016
    printf '#!/bin/sh\necho "%s with $(grep -c /var/lib/kubelet/ "$STUBS/root/proc/self/mounts") mounts" >> "$STUBS/calls"\n' "$name" > "$work/root/usr/local/bin/$name.sh"
    chmod +x "$work/root/usr/local/bin/$name.sh"
  done
  # The pictures twice at one place: unmounting once would leave them there. The data folder on a disk of
  # its own, and a disk for /var/lib/rancher, are not the cluster's mounts.
  printf '%s\n' "/dev/sda2 / ext4 rw 0 0" "/dev/sdb1 $work/data ext4 rw 0 0" "/dev/sdc1 /var/lib/rancher ext4 rw 0 0" \
    "tmpfs $pods/volumes/kubernetes.io~projected/token tmpfs rw 0 0" \
    "/dev/sda2 $pods/volume-subpaths/artlens-test-artlens-catalogue/api/1 ext4 rw 0 0" \
    "/dev/sda2 $pods/volume-subpaths/artlens-test-artlens-catalogue/api/1 ext4 rw 0 0" > "$work/root/proc/self/mounts"
}
untouched() { ! called 'k3s-killall\|k3s-uninstall' || fail "$1: k3s's scripts ran"; }
for answer in "" yes "remove artlens-test" "remove the cluster now"; do
  with_cluster; refuses "remove-cluster, answered '$answer'" "nothing changed" remove-cluster <<< "$answer"
  [ ! -s "$work/calls" ] || fail "remove-cluster, answered '$answer': ran $(cat "$work/calls")"
done
with_cluster; ARGOCD=1 works remove-cluster remove-cluster <<< "remove the cluster"
called 'k3s-killall with 0 mounts' && called 'k3s-uninstall with 0 mounts' || fail "remove-cluster: k3s's scripts ran with the pictures mounted: $(grep '^k3s-' "$work/calls")"
[ "$(line 'systemctl stop k3s')" -lt "$(line umount)" ] || fail "remove-cluster: k3s could mount the pictures again"
[ "$(line 'k3s-uninstall')" -lt "$(line 'nft delete table inet artlens_k3s')" ] || fail "remove-cluster: the ports were opened before k3s was gone"
! called "umount $work/data" && ! called 'umount /var/lib/rancher$' || fail "remove-cluster: unmounted a disk of the server"
[ ! -e "$work/home/.kube/artlens.yaml" ] || fail "remove-cluster: the kubeconfig is still there"
with_cluster; BUSY=1 refuses "pictures that stay mounted" "still mounted" remove-cluster <<< "remove the cluster"
untouched "pictures that stay mounted"
with_cluster; rm "$work/root/proc/self/mounts"
run remove-cluster <<< "remove the cluster" && fail "an unknown list of mounts: accepted" || true
untouched "an unknown list of mounts"

((failures == 0)) && echo "all k3s checks passed" || exit 1
