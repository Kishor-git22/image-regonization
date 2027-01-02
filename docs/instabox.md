# Running ArtLens on InstaBox (free)

How to run the whole server side (API, matcher, ArtLens-1, Postgres, Qdrant and Valkey) on a free [InstaBox](https://instabox.sh/) machine, until a 24/7 host is available (#255).

**The free plan in short:**
- one Debian 13 machine: 4 vCPU, 8 GiB RAM, a 16 GiB system disk and 20 GiB of persistent `/data`;
- Docker with Compose, `uv` and `gh` already installed; passwordless `sudo` and systemd;
- HTTPS public URLs per port, and 5 snapshots.

**Limits to accept:**
- **Sleeps after 30 min idle.** A visit to the public URL wakes it in up to 45 s; the uptime monitor below keeps it awake.
- **Pauses after 2–8 h of running,** then a cooldown of 5–20 min or more before it can start again. Not 24/7, and no uptime guarantee.
- **Request bodies are capped at 32 MiB.** Scans (8 MB) are fine, but a 10-photo gallery upload batch (up to ~80 MB) is refused.
- **Terms:** check InstaBox's terms on public servers before sharing the URL widely.

Commands marked **Mac** run on your Mac in the repo; **box** runs on the InstaBox machine (`instabox ssh artlens`).

## 1. Create the machine

**Mac:**
```bash
npx instabox@latest login
instabox create --name artlens          # default template: agent-browser (has Docker and Compose)
instabox ssh artlens
```

**box**, check what you got:
```bash
whoami; nproc; free -g; df -h / /data
docker compose version; uv --version
```

## 2. Get the code

The repo is public, so the clone and every `git fetch` need no login. The model download (`make model`) and the deploy script, which asks GitHub whether a commit passed CI, do: they use `gh`, which needs a token. Don't use a full `gh auth login`: the box is on the internet, and that token could reach all your repos. Make one that can only read what is public anyway.

**GitHub, in the browser:** Settings → Developer settings → Fine-grained tokens → Generate new token:
- Repository access: **Public repositories**;
- Permissions: none;
- an expiry date (90 days, for example). When it runs out, the model download and deploys stop working until you make a new one.

**box:**
```bash
cd /data/home
git clone https://github.com/Kishor-git22/image-regonization.git artlens
cd artlens
read -rs GH_TOKEN_IN && printf '%s' "$GH_TOKEN_IN" | gh auth login --with-token && unset GH_TOKEN_IN
```

Paste the token at the silent prompt, so it stays out of the shell history.

## 3. Secrets: made on the box, never copied

**box:**
```bash
cp .env.example .env
chmod 600 .env
```

Fill in every empty value. Make each password and key **new** here with `openssl rand -hex 32`. Never reuse the Mac's, and never copy the Mac's `.env`. Set `DATA_DIR=data` and `API_DOCS=false`. `HEALTH_TOKEN` is required here: it keeps `/health` private even if the proxy looks local (step 7). Write every value unquoted (`HEALTH_TOKEN=3f9a…`), as the step 8 `health` helper reads it as is. `.env` is git-ignored and must never be committed or put in a shared snapshot.

## 4. Start the services

**box:**
```bash
make up                                 # Qdrant, Postgres, Valkey, all on 127.0.0.1 only
uv sync --all-packages --locked
```

Check that the database volumes survive a stop, before putting data in them. The volumes matter, not the images, which can be pulled again.

**box:**
```bash
docker info -f '{{.DockerRootDir}}'    # where Docker keeps volumes; on the 16 GiB system disk
docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres \
  sh -c 'touch "$PGDATA/.persist-check" && ls "$PGDATA/.persist-check"'
```

**Mac:** `instabox stop artlens && instabox start artlens`

**box:** `make up`, then run the same `exec` with only `ls "$PGDATA/.persist-check"`. It must still be there. If it's gone, the volumes don't survive a stop: report it on #255 before going further.

## 5. Copy the data from the Mac

The catalogue is about 11 GB. `instabox push` takes a folder only up to 1 GiB, so send split archives of under 4 GiB each. Uploads into the machine aren't speed-limited. `data/eval` is left out: it's only past evaluation results.

**Mac**, the database and the files. The API keys' data stays behind: the box gets its own keys in step 10. The rest is the whole catalogue, so it still goes in a private folder:
```bash
umask 077
out=$(mktemp -d)
docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" -Fc --no-owner --no-privileges --exclude-table-data=api_keys "$POSTGRES_DB"' \
  > "$out/artlens.dump"
tar -cf - data/images data/keypoints data/keypoints-lowres data/vocabulary data/sources data/gallery \
  | split -b 3900m - "$out/artlens-data.part."
instabox push artlens "$out/artlens.dump"
for part in "$out"/artlens-data.part.*; do instabox push artlens "$part"; done
```

**box**, first make the copies readable only by you. Don't take a snapshot until they're deleted below:
```bash
chmod 600 /data/home/artlens.dump /data/home/artlens-data.part.*
```

Then put the files in place and restore the database. `/data` is only 20 GiB, and the parts plus the unpacked data would need about 22 GB. So each part is deleted as soon as it has been read; the peak is about 15 GB:
```bash
umask 077
df -h /data                             # the parts take ~11 GB; need ~4 GB more free to unpack
cd /data/home/artlens
for part in /data/home/artlens-data.part.*; do cat "$part" && rm "$part"; done | tar -xf -
docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --clean --if-exists' \
  < /data/home/artlens.dump
rm /data/home/artlens.dump
uv run python -m artlens_ai.migrate
uv run python -m artlens_ai.setup_api_user
df -h /data                             # keep a few GiB free
```

**Mac:** `rm -r "$out"`

## 6. The model and the search index

**box:**
```bash
make model                              # downloads ArtLens-1 with your gh login and checks its SHA-256
uv run python -m artlens_ai.build_index # fills Qdrant and Valkey from the copied catalogue
```

`build_index` takes a while on 4 vCPUs: the ArtLens-1 embeddings alone took ~10 min on the Mac.

## 7. Find out what address the proxy uses: before publishing the API

`/health` answers only callers on the machine itself (127.0.0.1) that also send `HEALTH_TOKEN` (step 3). InstaBox doesn't document what address its public proxy connects from. If it's a loopback address, every internet caller looks local, and only the token keeps `/health` private. Check which it is with a throwaway server that only prints who called: it decides the address the API listens on.

**box:**
```bash
python3 - <<'PY' &
import http.server, socket
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        print("client:", self.client_address[0], dict(self.headers), flush=True)
        self.send_response(204); self.end_headers()
class Both(http.server.HTTPServer):  # IPv6 and IPv4, so a proxy on ::1 shows up too
    address_family = socket.AF_INET6
    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()
Both(("::", 8099), H).serve_forever()
PY
instabox-port publish 8099 --name probe
```

**Mac:** run `curl -s -H 'X-Forwarded-For: 203.0.113.7' <url>` (a made-up address), then read the `client:` line on the box. Note two things: the address after `client:`, and the `X-Forwarded-For` header InstaBox passed on.

**box:** `kill %1`

**Mac:** `instabox port unpublish artlens 8099`

Decide where Caddy listens (`HOST`) from the address:

| The proxy connects from | Caddy listens on | Safe? |
|---|---|---|
| a non-loopback address (e.g. `10.x`, `172.x`) | `0.0.0.0` | Yes: outside callers are never "local", and the token is a second lock. |
| `127.0.0.1`, `::1` or `::ffff:127.0.0.1` | `127.0.0.1` | Yes, **only with `HEALTH_TOKEN` set**: every caller looks local, so the token is the lock. Check `grep -c '^HEALTH_TOKEN=.\{32,\}' .env` prints 1 first. |
| no `client:` line at all | — | **No.** The probe didn't see the request, so the answer is unknown. Don't publish. |

Then decide whether Caddy may believe InstaBox's `X-Forwarded-For` (`TRUSTED`). The API counts its per-network limits by the caller's address:

| InstaBox's `X-Forwarded-For` | `TRUSTED` | Effect |
|---|---|---|
| ends with **your Mac's public address** (after `203.0.113.7`, or alone), and `client:` was a non-loopback address | that address's private range, e.g. `10.0.0.0/8` | Each caller is counted by their own address. Caddy reads only the last address InstaBox added, so the made-up one is ignored. |
| ends with `203.0.113.7`, is missing, or `client:` was a loopback address | empty | Caddy trusts nothing: every caller counts as the InstaBox proxy, so the per-network limits act as one shared limit. The per-key limits and the overall ceiling still hold. |

Never set `TRUSTED` to a loopback range or to `0.0.0.0/0`: then anyone could pick the address the API sees, or look local. The install in step 8 refuses those, public ranges, and anything wider than `/8`.

Behind every per-key and per-network limit, the API also caps `/v1` at 3000 requests a minute for all callers together (#163). It keeps a flood from taking down the one worker, but while it lasts, everyone gets 429 until the minute ends. `/status` is never counted, so the uptime monitor still sees the API.

## 8. Run the API and Caddy as services

The API listens on `127.0.0.1:8001` only. [Caddy](https://caddyserver.com) (free) takes port 8000 in front of it (#163):
- it refuses bodies over 81 MiB, before they reach the API;
- it adds HSTS and `nosniff`, and removes the `Server` header, on every answer, its own errors included;
- it replaces `X-Forwarded-For` with the caller's address (step 7), so callers can't pick the address the API's limits count.

InstaBox still provides the HTTPS certificate.

**box**, install Caddy 2.10 or newer from Caddy's own Debian repository (Debian's own package is too old for this config):
```bash
sudo apt-get update                     # the box's package lists can be old
sudo apt-get install -y apt-transport-https curl gnupg   # Debian 13: no extra keyring package needed
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
caddy version                           # v2.10 or newer
```

**box**, with `HOST` and `TRUSTED` set from step 7. The whole install runs in one `set -e` subshell, so if a check fails, nothing after it runs:
```bash
HOST=                                   # from step 7: 0.0.0.0 or 127.0.0.1
TRUSTED=                                # from step 7: e.g. 10.0.0.0/8, or empty
(
  set -euo pipefail
  case "$HOST" in 0.0.0.0|127.0.0.1) ;; *) echo "HOST must be 0.0.0.0 or 127.0.0.1"; exit 1 ;; esac
  python3 - "$TRUSTED" <<'TRUSTED_CHECK'
import ipaddress, sys
# Only private ranges, no wider than /8 (IPv4) or /32 (IPv6), touching no loopback,
# unspecified or IPv4-mapped address: else a caller could look local or pick their address.
never = [ipaddress.ip_network(n) for n in ("0.0.0.0/8", "127.0.0.0/8", "::/127", "::ffff:0:0/96")]
for text in sys.argv[1].split():
    try:
        net = ipaddress.ip_network(text, strict=True)
    except ValueError:
        sys.exit(f"TRUSTED: {text!r} is not a range like 10.0.0.0/8")
    widest = 8 if net.version == 4 else 32
    if net.prefixlen < widest or not net.is_private or any(
        net.version == bad.version and net.overlaps(bad) for bad in never
    ):
        sys.exit(f"TRUSTED: {text} is too wide, public or loopback")
TRUSTED_CHECK
  case "$PWD$(whoami)" in *[!A-Za-z0-9/._-]*) echo "unexpected characters in the path or user name"; exit 1 ;; esac
  sed "s#@USER@#$(whoami)#g; s#@DIR@#$PWD#g" infra/instabox/artlens-api.service \
    | sudo tee /etc/systemd/system/artlens-api.service >/dev/null
  sed "s#@HOST@#$HOST#g; s#@TRUSTED@#$TRUSTED#g" infra/instabox/Caddyfile | sudo tee /etc/caddy/Caddyfile >/dev/null
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  sudo systemctl daemon-reload
  # restart, not just enable --now: a running API must move to port 8001 before Caddy takes 8000
  sudo systemctl enable artlens-api caddy
  sudo systemctl restart artlens-api
  sudo systemctl restart caddy
)
curl -s localhost:8000/status           # {"status":"ok"}
health() { curl -s -H @<(printf 'X-Health-Token: %s\n' "$(sed -n 's/^HEALTH_TOKEN=//p' .env)") localhost:8000/health; }
health                                  # services up, and ArtLens-1 loaded, in_use true
curl -s localhost:8000/health           # {"detail":"Not Found"}: no token, no details
```

`health` reads the token from `.env` and passes it through a file descriptor, so it never shows up in the shell history or the process list.

These checks go through Caddy on port 8000, as the world does.

Logs: `journalctl -u artlens-api -f` and `journalctl -u caddy -f`. Caddy's log holds no keys and no visitor's address. When the API is down, look in the API's log: Caddy writes nothing about it.

`deploy.sh` does not touch Caddy. If a release changes `infra/instabox/Caddyfile`, run the install commands above again with the same `HOST` and `TRUSTED`, which the installed file still has (not after the move to our own server: then `forward.Caddyfile` is installed here):

```bash
sudo sed -n 's/^[[:space:]]*bind //p' /etc/caddy/Caddyfile                       # HOST
sudo sed -n 's/^[[:space:]]*trusted_proxies static *//p' /etc/caddy/Caddyfile    # TRUSTED
```

## 9. Publish the API, and check what the world can see

**box:** `instabox-port publish 8000 --name api`, which prints `https://8000-<id>.<domain>/`. To take it down again, on the Mac: `instabox port unpublish artlens 8000`.

**Mac**, every line must match:
```bash
URL=https://8000-<id>.<domain>
curl -s -o /dev/null -w "%{http_code}\n" $URL/status    # 200
curl -s -o /dev/null -w "%{http_code}\n" $URL/health    # 404: never the service details
curl -s -o /dev/null -w "%{http_code}\n" -H "X-Health-Token: wrong" $URL/health  # 404
curl -s -o /dev/null -w "%{http_code}\n" $URL/docs      # 404
curl -s -o /dev/null -w "%{http_code}\n" -X POST $URL/v1/scan  # 401: needs an API key
curl -sI $URL/status | grep -i strict-transport-security    # max-age=31536000
curl -sI $URL/status | grep -ci '^server:'                  # 0: no Server header
head -c 90000000 /dev/zero | curl -s -o /dev/null -w "%{http_code}\n" -X POST --data-binary @- $URL/v1/scan  # 413
```

Only port 8000 is published. Postgres, Qdrant and Valkey listen on `127.0.0.1` inside the machine and are never published.

### If Caddy misbehaves

Use this when, after step 8, a step 9 check fails: `/status` isn't 200, or normal scans from the phone get 502 or 429, or the uptime monitor alerts. It puts the API back on port 8000 without Caddy, so the app works again while you look.

**box**, with `HOST` from step 7 (`0.0.0.0` or `127.0.0.1`):
```bash
HOST=                                   # from step 7: 0.0.0.0 or 127.0.0.1
(
  set -euo pipefail
  case "$HOST" in 0.0.0.0|127.0.0.1) ;; *) echo "HOST must be 0.0.0.0 or 127.0.0.1"; exit 1 ;; esac
  sudo systemctl disable --now caddy
  sudo sed -i "s#--host 127.0.0.1 --port 8001 --proxy-headers --forwarded-allow-ips 127.0.0.1#--host $HOST --port 8000 --no-proxy-headers#" \
    /etc/systemd/system/artlens-api.service
  sudo systemctl daemon-reload
  sudo systemctl restart artlens-api
)
curl -s localhost:8000/status           # {"status":"ok"}
```

Without Caddy:
- the API's own limits still hold: 8 MB per scan, ~80 MB per batch, the overall ceiling, HSTS and `nosniff`;
- `X-Forwarded-For` is ignored (`--no-proxy-headers`), so every caller counts as the InstaBox proxy.

Then run step 9's checks again. Find the cause in `journalctl -u caddy`, and go back through steps 7 and 8 to put Caddy in front again.

## 10. The phone

**box:** `uv run python -m artlens_ai.api_keys create --label "My iPhone (InstaBox)"`. It prints the key once.

In the app (Settings → **Advanced**, if it is already set up), enter `https://8000-<id>.<domain>` as the API address and paste the key. It's HTTPS, so release builds accept it too.

## 11. Uptime monitor (free)

In [UptimeRobot](https://uptimerobot.com) (free plan), add an HTTP(s) monitor for `https://8000-<id>.<domain>/status`, every 5 minutes, alerting on anything but 200. It emails you when the API is down and keeps the machine from idling off. It can't stop the free plan's 2–8 h pauses.

Once our own server answers first ([own-server.md](own-server.md) step 10), **no monitor may ask this address**: InstaBox must sleep until it is needed.

Add a second monitor that keeps checking `/health` stays hidden, because step 7 looked at the proxy only once: a **Keyword** monitor on `https://8000-<id>.<domain>/health`, every 5 minutes, alerting when the keyword `services` **exists**. `/health` answers `{"detail":"Not Found"}` to outside callers, so `services` showing up means the details are public: unpublish port 8000 at once (Mac: `instabox port unpublish artlens 8000`) and report it on #255. Every deploy checks the same when you pass `PUBLIC_URL` (below).

## 12. Snapshot

Take one once everything works.

**Mac:**
```bash
instabox stop artlens
instabox snapshot save artlens --name artlens-ready
instabox start artlens
```

The snapshot holds `.env`, the data and the GitHub token from step 2, so never share it or make a machine from it for anyone else. The free plan keeps 5. If a snapshot might have leaked, revoke the token on GitHub and change every value in `.env`.

**Visitors' photos (#494):** a snapshot also copies `data/contributions/`, where photos must be gone after 90 days, or at once when a visitor asks. Before taking one, once `PHOTO_CONTRIBUTIONS_ENABLED` has been on, empty that folder, or skip the snapshot.

## 13. Nightly backups (#28)

Snapshots stay with InstaBox, so losing the machine or the account loses them too. Every night, [`infra/instabox/backup.sh`](../infra/instabox/backup.sh):

1. dumps Postgres (roles and the database);
2. snapshots every Qdrant collection;
3. copies the pictures that galleries uploaded (`data/images/gallery`), which can't be downloaded again;
4. sends all of it to [Backblaze B2](https://www.backblaze.com/cloud-storage) (free up to 10 GB) with [restic](https://restic.net).

restic encrypts on the box, so B2 only stores ciphertext, and it stores only what changed since the last night. It keeps 7 daily and 4 weekly backups. The API keeps running: Postgres is dumped and counted inside one database snapshot, and a Qdrant collection that changes during its snapshot is snapshotted again. On the 1st of each month, a restore drill restores the newest backup into throwaway containers and checks every table's row count and every collection's point count against the backup. It fails if the newest backup is more than 36 hours old. The live databases are never touched by the drill.

**Size and the free 10 GB.** Measured on the Mac's copy of the data: the first backup is about 700 MB (restic compresses it). After that, a night adds only what changed: a few MB on a normal day. Rebuilding a whole Qdrant collection (the crop index, for example) adds up to its size again, and that stays for 4 weeks of weeklies plus 30 days of kept prior versions (longer with Object Lock). Expect about 1–2 GB normally, and up to about 5 GB after a couple of rebuilds in one month. The monthly drill fails, and pings `/fail`, when the repository passes 8 GB (`MAX_REPO_MB`). If B2's cap is reached anyway, uploads fail, so the nightly backup fails and pings `/fail`; the backups already stored stay readable. To free room: `restic forget --keep-daily 3 --keep-weekly 2 --prune`, after the 30-day versions expire.

Disk: the work folder is `/var/tmp/artlens-backup` (on the root disk, with Docker). It must be yours with mode 700: the script makes it so, and refuses one made by anyone else. A backup needs about twice its size free there, and the drill about three times. Both check first and stop if there isn't enough.

The rest of `data/` (museum images and keypoints) isn't backed up: it can be downloaded and built again. That also keeps visitors' photos (`data/contributions/`) out of the backups, as promised to them: never add that folder.

Once InstaBox is only the standby ([own-server.md](own-server.md) step 10), it makes no backups of its own: `backup.sh copy` brings our own server's here instead. Its old backups are then no longer pruned, so the owner deletes them four weeks after the switch.

**How long something deleted stays in the backups:** up to 4 weeks (the 4 weekly ones), and then up to 30 days more as an older version that Backblaze keeps (step 2 below). That holds for an artwork, a key and a picture that a gallery uploaded. All of it is encrypted.

**Backblaze (browser):**
1. Create a **private** bucket, for example `artlens-backup-<something random>`, in the region closest to the box (EU Central for InstaBox). Turn default encryption on and **Object Lock off**: locked files can't be deleted, so restic's nightly prune would fail. Note the bucket's **Endpoint** (for example `s3.eu-central-003.backblazeb2.com`).
2. In its lifecycle settings, choose **Keep prior versions for 30 days**. Then a deleted or overwritten backup can still be recovered for 30 days, even if the box is broken into.
3. Under Application Keys, add a key **allowed to access this bucket only**, with read and write. It must not be able to manage keys or other buckets (a bucket-only key can't). restic needs delete too, to prune old backups, so anyone who takes over the box can delete backups with it: the 30-day setting in step 2 is what lets you get them back.
4. The key ID and key are shown once: put them straight into your password manager, and nowhere else (not a chat, ticket or file in git). If one is ever exposed, delete the key in Backblaze and make a new one.
5. Under **Caps & Alerts**, turn on the email alerts. Without a card on the account, Backblaze keeps every cap at the free daily amount, so going over the free tier stops the call instead of charging you; changing a cap needs a card. Reads are capped too: about 1 GB of downloads and 2,500 read (Class B) calls a day, reset at 00:00 UTC. A nightly backup reads very little, and the monthly drill (about 700 MB) fits, but several drills or restores in one day use it up: every run then fails with `download_cap_exceeded` until the reset, the nightly backup included.

**Box:** write the settings into a file only you can read. Type the values in the editor, never on the command line, where they'd stay in the shell history:
```bash
mkdir -p ~/.config
install -m 600 /dev/null ~/.config/artlens-backup.env
nano ~/.config/artlens-backup.env
```
```
RESTIC_REPOSITORY=s3:<endpoint>/<bucket name>/artlens
RESTIC_PASSWORD=<new: openssl rand -hex 32>
AWS_ACCESS_KEY_ID=<key ID>
AWS_SECRET_ACCESS_KEY=<key>
AWS_DEFAULT_REGION=<the region in the endpoint, e.g. eu-central-003>
BACKUP_PING_URL=<optional: a free healthchecks.io check URL>
```

This uses B2's S3-compatible API, which restic's own guide recommends for B2 over its native `b2:` backend. Write values without quotes. `BACKUP_PING_URL` is optional but recommended: the backup and the drill ping it when they finish, and ping `<url>/fail` when they fail, so [healthchecks.io](https://healthchecks.io) (free) emails you when a night fails or never runs. Set its period to 1 day and its grace to a few hours.

**Save `RESTIC_PASSWORD` in your password manager now.** Without it the backups can't be read, by anyone. Nobody can reset it. Keep it out of `.env` and out of every snapshot you share.

Install restic and the timers, then make the repository and the first backup, and run the drill once:
```bash
cd /data/home/artlens
sudo apt-get install -y restic
(
  set -e
  case "$PWD$(whoami)$HOME" in *[!A-Za-z0-9/._-]*) echo "unexpected characters in the path or user name"; exit 1 ;; esac
  sed "s#@USER@#$(whoami)#g; s#@DIR@#$PWD#g; s#@HOME@#$HOME#g" infra/instabox/artlens-backup@.service \
    | sudo tee /etc/systemd/system/artlens-backup@.service >/dev/null
  sudo cp infra/instabox/artlens-backup.timer infra/instabox/artlens-backup-verify.timer /etc/systemd/system/
  sudo systemctl daemon-reload
)
bash infra/instabox/backup.sh init
sudo systemctl start artlens-backup@backup      # the first backup: about 700 MB stored in B2
sudo systemctl start artlens-backup@verify      # the restore drill: ends with "verify passed"
sudo journalctl -u artlens-backup@backup -u artlens-backup@verify --since today --no-pager | grep 'backup:'
sudo systemctl enable --now artlens-backup.timer artlens-backup-verify.timer
systemctl list-timers 'artlens-backup*'
```

On the free plan the box sleeps and pauses (see the top of this page). A backup due while it's off runs when it starts again (the timer is `Persistent`), so a night can be late. A backup that fails is tried 4 times, 15 minutes apart; the monthly drill is not, because each try could download the whole backup again. A backup missed for more than 36 hours fails the next drill.

A failed run shows, after its last try, as `failed` in `systemctl status artlens-backup@backup` (or `@verify`), with the reason in `sudo journalctl -u artlens-backup@backup`, and pings the monitor's `/fail`. In the drill, "role … already exists" is expected. Only one run happens at a time: a backup or drill waits up to an hour for the other one, and a restore stops with "another backup run is active".

After a power cut or a kill, the next run cleans up by itself: the copies in the work folder, the drill's containers, the lock in the restic repository and the finished snapshot inside Qdrant that it was working on (the next backup removes that one, not the drill). restic removes a lock only when its process is gone or after 30 minutes, so that run can wait up to 35 minutes. It never deletes a `pre-restore-*.dump`, nor a Qdrant snapshot that it can't prove is its own. After a power cut while Qdrant was still writing a snapshot, Qdrant removes the unfinished file itself when it starts. If only the script was killed at that point, Qdrant may finish the snapshot and it stays: look in the Qdrant container under `/qdrant/snapshots/<collection>/` if the disk fills up.

If another machine is reading the same repository (a long restore, for example), the backup is still saved, but old ones can't be pruned. The next tries then only prune, and the run fails if that doesn't work either: the log says "the backup is saved, but old ones could not be pruned".

When a new version changes a backup service or timer file, install it again: run the block between `(` and `)` above.

**After an update that changes `backup.sh`**, don't trust the next night's backup until one backup and one drill have passed by hand, against the real Backblaze store. Do this on each server (the tests use a stand-in store):

1. Run both. Each must end without an error:
   ```bash
   sudo systemctl start artlens-backup@backup
   sudo systemctl start artlens-backup@verify
   sudo journalctl -u artlens-backup@backup -u artlens-backup@verify --since today --no-pager | grep 'backup:'
   ```
   The drill downloads the whole backup (about 700 MB). If one was downloaded earlier that day, run the drill after 00:00 UTC.
2. With `BACKUP_PING_URL` set, check on healthchecks.io that both runs pinged.
3. Write on the issue that the update belongs to: the server, the date, that both passed and that the pings arrived.

The timers run as your login user, which is in the `docker` group and so can do anything on the box. Keep the box itself locked down; the backup can't add protection beyond that.

**Restore for real** (the databases are lost or broken): this replaces the live Postgres database and Qdrant collections with the newest backup.
```bash
sudo systemctl stop artlens-api
bash infra/instabox/backup.sh restore           # refuses while the API runs; asks you to type: restore artlens
shred -u /var/tmp/artlens-backup/pre-restore-*.dump   # once the restored data looks right
sudo systemctl start artlens-api
```

Without a card on the Backblaze account, a restore must fit in that day's free downloads (about 1 GB): run no drill or test restore earlier the same day.

It first saves the live database to `/var/tmp/artlens-backup/pre-restore-<time>.dump`, kept in case the backup was the wrong one, and restores Postgres in one transaction, so a failure leaves it as it was. Qdrant collections are replaced one by one. Qdrant aliases are saved but not put back (ArtLens uses none). That copy is plaintext user data: delete it (the `shred` line) as soon as the restore is confirmed. The restore also puts back the database roles' passwords as they were at the backup: if you changed a role's password since, set it again afterwards. Without `systemctl` (on the Mac, for example), restore can't check that the API is stopped and refuses; once it is, run it with `ALLOW_NO_SYSTEMCTL=1`. On a new machine, do steps 1–4 first (the services must be running), then write `~/.config/artlens-backup.env` again with the same values and install restic.

The drill also runs anywhere with Docker and restic, the Mac included: set the same four values in the environment and run `bash infra/instabox/backup.sh verify` from the repo root.

## Deploy a new version

**box:**
```bash
cd /data/home/artlens && PUBLIC_URL=https://8000-<id>.<domain> bash infra/instabox/deploy.sh
```

It:
- moves to the newest of the last 20 `origin/main` commits whose **CI status** check passed (the KPI bot's commits have no CI run, so it skips past them);
- runs `uv sync` and the migrations;
- restarts `artlens-api`, then checks `/status`;
- with `PUBLIC_URL`, checks that `/health` still answers 404 from outside, and fails loudly if not.

It doesn't run the tests: CI already ran them on that exact commit, and on the box they'd run against the only copy of the data.

If any step after the move fails, it goes back to the commit that was running and restarts it. If it can't fetch, finds no commit that passed CI, or can't move to it (a checkout that has its own commits), it stops and leaves the running API alone.

A rollback doesn't undo migrations, so write migrations the previous code can still run on. Take a snapshot before a risky deploy.

### Once, after the faint-artworks fix (#323)

A catalogue indexed before #323 keeps faint artworks (pale pencil sketches) with too few keypoints to match; a plain `build_index` skips them because they are already indexed. Re-fingerprint only those.

**Mac**, first, because the snapshot is the way back:
```bash
instabox stop artlens
instabox snapshot save artlens --name artlens-pre-faint
instabox start artlens
```

**box:**
```bash
cd /data/home/artlens && uv run python -m artlens_ai.build_index --refresh-faint data/backup-faint
sudo systemctl restart artlens-api
```

It logs `<id>: <before> -> <after> keypoints` for each artwork (a few minutes) and ends with the counts. On the Mac's catalogue (11 Dec) it gave `faint 302, refreshed 302, still_faint 16, failed 0`; a different catalogue gives different numbers; `failed` above 0 names the artworks in the warnings above it. Running it again picks only the ones still faint.

**Check:** scan #30 *Diana and Callisto* (`aic:23547`) from the demo slideshow with the phone; it should match.

**Roll back:** `instabox restore artlens --snapshot artlens-pre-faint` on the Mac. The refresh also rewrites each artwork's visual words, low-res reference and embedding in Qdrant, so copying back `data/backup-faint/` (the old keypoint files) alone does not undo it; that copy is only for comparing before and after.

### Once, after the artwork crops (#268)

The scanner searches 14 crops of every artwork only once 99% of artworks have them; until then it works as before. A plain `build_index` adds the crops and skips everything else already indexed. On the Mac it took ~100 min for 10,045 artworks and grew Qdrant from 415 to 701 MB. On the box (4 vCPU / 8 GB, 14 Dec) it took 8 h 14 min, 406 → 692 MB: it slowed from about 13 to 3 artworks a minute after the first ~3,000, likely CPU throttling, so start it in the morning. `tmux` isn't installed on the box; `nohup` keeps it running after you disconnect.

**Mac**, first:
```bash
instabox stop artlens
instabox snapshot save artlens --name artlens-pre-crops
instabox start artlens
```

**box**, in the background so a dropped connection doesn't stop it, timed and with Qdrant's size before and after:
```bash
cd /data/home/artlens
docker compose --env-file .env -f infra/docker-compose.yml exec -T qdrant du -sh /qdrant/storage
nohup bash -c 'time uv run python -m artlens_ai.build_index' > crops-build.log 2>&1 &
tail -f crops-build.log   # Ctrl+C stops watching, not the build
# when the log ends with `finished` and `real`:
docker compose --env-file .env -f infra/docker-compose.yml exec -T qdrant du -sh /qdrant/storage
```

Crops are used once 99% of the artworks with an ArtLens-1 vector have them; if `crops_too_small` plus `crops_failed` in the summary is over 1% of the catalogue, they stay off and the API logs `ArtLens-1 crops of N of M artworks` each minute. It logs `crops: {...}` every 500 artworks and ends with `ArtLens-1 crops: {'crops_indexed': ..., 'crops_too_small': ..., 'crops_failed': 0}`. Stopped halfway, run it again: it carries on where it stopped. No restart is needed; the API notices the crops within a minute.

**Check that crops are live**, a minute after the build ends (a close-up that matches doesn't prove it: the whole image may have matched):
```bash
cd /data/home/artlens && uv run python -c "from artlens_ai import index, search; from artlens_ai.settings import Settings; s = Settings(); print('crops live:', s.crop_embeddings and search._crops_ready(index.qdrant(s)))"
sudo journalctl -u artlens-api --since "-5 min" | grep "ArtLens-1 crops of" || echo "no crops-not-ready warning"
```
It must print `crops live: True` and `no crops-not-ready warning`. The log needs `sudo`: without it, `journalctl` hides the API's messages and always prints "no warning".

**If crops stay off** (`False`, or the warning, which says how many artworks have crops), scanning still works exactly as before; nothing needs rolling back. Read the build summary:
- `crops_failed` above 0: run the same `build_index` again. It retries only the artworks without crops, and the warnings above the summary name each failure.
- `crops_too_small` plus any lasting `crops_failed` over 1% of the catalogue: crops stay off by design, because crops of only some artworks would favour those. Add `CROP_EMBEDDINGS=false` to the API's environment, `sudo systemctl restart artlens-api` to stop the warning, and open an issue with the counts. Don't lower the threshold on the box.

**Scan a close-up:** open *Landscape with a Battle between Two Rams* (`met:437084`, https://www.metmuseum.org/art/collection/search/437084) on a laptop screen and photograph only one corner, about a quarter of the picture, with the phone. It should match `met:437084`. In the eval, a close-up of it matched only with crops.

**Record:** post the `real` time from `time`, both `du` sizes and the build summary on #268, then close #268.

**Turn off without rolling back:** add `CROP_EMBEDDINGS=false` to the API's environment and `sudo systemctl restart artlens-api`.

**Roll back:** `instabox restore artlens --snapshot artlens-pre-crops` on the Mac.

## Roll back further, or start over

- **A whole machine:** on the Mac, `instabox restore artlens --snapshot artlens-ready` puts back the machine as it was at the snapshot (data included); everything since is lost.
- **A fresh copy:** on the Mac, `instabox create --name artlens2 --snapshot artlens-ready`.

## After a pause

A machine that paused itself wakes on the next request. One you paused or stopped doesn't: on the Mac, run `instabox resume artlens` or `instabox start artlens`.

Docker restarts the databases on its own (`restart: unless-stopped`), and systemd starts the API. Check with `health` on the box (step 8; define it again in a new shell).

## References

- InstaBox docs: [quickstart](https://instabox.sh/docs/quickstart.md), [CLI](https://instabox.sh/docs/reference/cli.md), [ports](https://instabox.sh/docs/access/ports.md), [files](https://instabox.sh/docs/machines/files.md), [snapshots](https://instabox.sh/docs/machines/snapshots.md), [limits](https://instabox.sh/docs/account/limits.md)
- [backend/README.md](../backend/README.md): `/status` and `/health`
- [docs/ci-cd.md](ci-cd.md): the CI checks a deploy relies on, and the Mac deploy
