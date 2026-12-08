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

The repo is private, so the box needs a GitHub login. Don't use a full `gh auth login`: the box is on the internet, and that token could reach all your repos. Make a token that can only read this one repo.

**GitHub, in the browser:** Settings → Developer settings → Fine-grained tokens → Generate new token:
- Repository access: only `Kishor-git22/image-regonization`;
- Permissions: Contents **read-only** and Checks **read-only** (Metadata read-only comes with them); nothing else;
- an expiry date (90 days, for example); make a new token when it runs out.

That covers the clone, every `git fetch`, the model download (`make model` reads a release) and the deploy script's CI check (it reads check runs). It can't push, open pull requests or touch your other repos.

**box:**
```bash
read -rs GH_TOKEN_IN && printf '%s' "$GH_TOKEN_IN" | gh auth login --with-token && unset GH_TOKEN_IN
gh auth setup-git                       # git fetch uses the same read-only token
cd /data/home
gh repo clone Kishor-git22/image-regonization artlens
cd artlens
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

**Mac:** open the printed URL, or run `curl -s <url>`, then read the `client:` line on the box.

**box:** `kill %1`

**Mac:** `instabox port unpublish artlens 8099`

Decide from the address:

| The proxy connects from | Listen on | Safe? |
|---|---|---|
| a non-loopback address (e.g. `10.x`, `172.x`) | `0.0.0.0` | Yes: outside callers are never "local", and the token is a second lock. |
| `127.0.0.1`, `::1` or `::ffff:127.0.0.1` | `127.0.0.1` | Yes, **only with `HEALTH_TOKEN` set**: every caller looks local, so the token is the lock. Check `grep -c '^HEALTH_TOKEN=.\{32,\}' .env` prints 1 first. |
| no `client:` line at all | — | **No.** The probe didn't see the request, so the answer is unknown. Don't publish. |

## 8. Run the API as a service

**box**, with `HOST` set from step 7. The whole install runs in one `set -e` subshell, so if a check fails, nothing after it runs:
```bash
HOST=                                   # from step 7: 0.0.0.0 or 127.0.0.1
(
  set -euo pipefail
  case "$HOST" in 0.0.0.0|127.0.0.1) ;; *) echo "HOST must be 0.0.0.0 or 127.0.0.1"; exit 1 ;; esac
  case "$PWD$(whoami)" in *[!A-Za-z0-9/._-]*) echo "unexpected characters in the path or user name"; exit 1 ;; esac
  sed "s#@USER@#$(whoami)#g; s#@DIR@#$PWD#g; s#@HOST@#$HOST#g" infra/instabox/artlens-api.service \
    | sudo tee /etc/systemd/system/artlens-api.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now artlens-api
)
curl -s localhost:8000/status           # {"status":"ok"}
health() { curl -s -H @<(printf 'X-Health-Token: %s\n' "$(sed -n 's/^HEALTH_TOKEN=//p' .env)") localhost:8000/health; }
health                                  # services up, and ArtLens-1 loaded, in_use true
curl -s localhost:8000/health           # {"detail":"Not Found"}: no token, no details
```

`health` reads the token from `.env` and passes it through a file descriptor, so it never shows up in the shell history or the process list.

Logs: `journalctl -u artlens-api -f`.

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
```

Only port 8000 is published. Postgres, Qdrant and Valkey listen on `127.0.0.1` inside the machine and are never published.

## 10. The phone

**box:** `uv run python -m artlens_ai.api_keys create --label "My iPhone (InstaBox)"`. It prints the key once.

In the app, enter `https://8000-<id>.<domain>` as the API address and paste the key. It's HTTPS, so release builds accept it too.

## 11. Uptime monitor (free)

In [UptimeRobot](https://uptimerobot.com) (free plan), add an HTTP(s) monitor for `https://8000-<id>.<domain>/status`, every 5 minutes, alerting on anything but 200. It emails you when the API is down and keeps the machine from idling off. It can't stop the free plan's 2–8 h pauses.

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
