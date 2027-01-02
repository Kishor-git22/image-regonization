# Running ArtLens on our own server (#531)

How to run the API, the matcher, ArtLens-1, Postgres, Qdrant and Valkey on a Linux machine of our own. A [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) gives it an address. [InstaBox](instabox.md) answers only when this server can't be reached (step 10).

```mermaid
flowchart LR
    V[Phone or website] -->|HTTPS| C[Cloudflare]
    C -->|tunnel, opened from our side| D[cloudflared]
    subgraph server ["Our server, 127.0.0.1 only"]
        D --> K[Caddy :8000]
        K --> A[API :8001]
        A --> P[(Postgres, Qdrant, Valkey)]
    end
```

- **No router port is opened.** `cloudflared` dials out to Cloudflare, and visitors come back through that connection. (Only the [optional Tailscale](#grafana-from-your-own-devices-optional) may ask your router for a port.)
- **Only the API is published.** Everything listens on `127.0.0.1`.
- **Same files as InstaBox:** the API service, Caddy's rules, the deploy and the backups. The one difference is where Caddy reads the visitor's address: from `CF-Connecting-IP`, which Cloudflare sets itself whatever the visitor sends. The API's per-network limits count by that address, and `infra/tests/test_own_server.sh` checks it with the real Caddy.

**You need:** Ubuntu 24.04 with 4 cores, 8 GB of memory and 40 GB free; a domain managed by Cloudflare's free plan; the Mac with the catalogue. If Ubuntu runs in a virtual machine, set the virtual machine to start with its host.

Stay on Ubuntu 24.04: never run `do-release-upgrade` on the server. These steps are only tested on 24.04, and it gets its security updates from the normal `sudo apt-get update && sudo apt-get upgrade`.

Never write the server's home address, its hardware or any key in an issue, a pull request or this file.

Commands marked **server** run on the new server as your login user, **Mac** on the Mac in the repo, **InstaBox** on the InstaBox machine.

## 1. Programs

**Server:** install Docker with Compose from [Docker's Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/), `cloudflared` from [Cloudflare's package repository](https://pkg.cloudflare.com/) and `uv` from [its guide](https://docs.astral.sh/uv/getting-started/installation/).

Caddy must be 2.10 or newer. Ubuntu's own package is too old for our settings, so add [Caddy's package repository](https://caddyserver.com/docs/install#debian-ubuntu-raspbian) first:

```bash
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update && sudo apt-get install -y caddy
```

Then the rest:

```bash
sudo apt-get install -y restic gh git make
sudo usermod -aG docker "$USER"
```

Sign out and in again, so that you may use Docker. Inside `tmux` that is not enough, because a running `tmux` keeps the old rights: end it with `tmux kill-server` and start it again, or reboot. Then check:

```bash
docker ps                               # must not say "permission denied"
caddy version && cloudflared --version && uv --version && docker compose version
```

## 2. The code and its secrets

The repository is public, so the clone and every `git fetch` need no GitHub login. The model download (`make model`) and the deploy script, which asks GitHub whether a commit passed CI, do: they use `gh`, which needs a token. Give it one that can only read what is public anyway, never one for your whole account.

**GitHub, in the browser:** Settings → Developer settings → Fine-grained tokens → Generate new token:

- Repository access: **Public repositories**;
- Permissions: none;
- an expiry date (90 days, for example). When it runs out, the model download and deploys stop working until you make a new one.

**Server:** paste the token at the silent prompt, so it stays out of the shell history:

```bash
git clone https://github.com/Kishor-git22/image-regonization.git ~/artlens
cd ~/artlens
read -rs GH_TOKEN_IN && printf '%s' "$GH_TOKEN_IN" | gh auth login --with-token && unset GH_TOKEN_IN
cp .env.example .env && chmod 600 .env
nano .env
```

In `.env`, write every value without quotes:

- **Passwords and keys:** make each one new with `openssl rand -hex 32`. Never copy the Mac's or InstaBox's.
- **`HEALTH_TOKEN`:** required, made the same way. The install refuses to go on without it.
- **`DATA_DIR=data`** and **`API_DOCS=false`**.
- **`CORS_ORIGINS`:** `https://artlens.dev,https://image-regonization.vercel.app`. Without the first, the website's dashboard and team page stay empty after the move.
- **`REGISTRATION_ENABLED`** and the other switches: as on InstaBox.
- **`GLITCHTIP_DSN`:** leave it empty, or paste the whole address GlitchTip gives ([error-tracking.md](error-tracking.md)). With any other value, `off` for example, the API does not start.

```bash
make up
uv sync --all-packages --locked
make model
```

## 3. The pictures and keypoints

Only what galleries uploaded is in the nightly backup. **Mac**, over your own network (run it again if it stops; it carries on):

```bash
rsync -a --partial --progress data/images data/keypoints data/keypoints-lowres data/vocabulary data/sources data/gallery \
  <user>@<server>:artlens/data/
```

Some files exist only on InstaBox: artworks that galleries uploaded there. Its list of visual words (`data/vocabulary`) must also be the one its search index was made with. Copy those on top of the Mac's:

**InstaBox:** pack them, with no copy readable by others:
```bash
cd /data/home/artlens && umask 077
tar -cf ~/only-here.tar $(ls -d data/vocabulary data/gallery data/images/gallery data/keypoints/gallery data/keypoints-lowres/gallery 2>/dev/null)
```

**Mac:**
```bash
umask 077
instabox pull artlens only-here.tar ./only-here.tar      # the path is relative to the login folder
scp ./only-here.tar <user>@<server>:artlens/
ssh <user>@<server> 'cd artlens && tar -xf only-here.tar && rm only-here.tar'
rm ./only-here.tar
instabox ssh artlens -- rm only-here.tar
```

## 4. The databases, from InstaBox's newest backup

This brings over the catalogue, the search index and the phones' keys, so phones don't need a new key.

**Server:** write **InstaBox's** backup values ([instabox.md](instabox.md) step 13) into a file of their own, `~/.config/instabox-backup.env`. Never put them in `artlens-backup.env`: the nightly backup reads that one (step 6).

```bash
mkdir -p ~/.config                      # a new server doesn't have this folder yet
install -m 600 /dev/null ~/.config/instabox-backup.env && nano ~/.config/instabox-backup.env
cd ~/artlens
BACKUP_ENV_FILE=~/.config/instabox-backup.env bash infra/instabox/backup.sh restore   # type: restore artlens
bash infra/own-server/install.sh passwords                     # the restore brought InstaBox's passwords
uv run python -m artlens_ai.build_index --refill-cache         # Valkey is not in the backup
shred -u /var/tmp/artlens-backup/pre-restore-*.dump
```

Without a card, Backblaze allows about 1 GB of downloads a day, and one full restore can use it up. After that every backup, restore and restore drill **of that Backblaze account** fails with `download_cap_exceeded` until the limit resets at 00:00 UTC. So do one restore a day, and no restore drill on the same day.

## 5. Start everything

**Server:**

```bash
bash infra/own-server/install.sh api
```

It checks the settings first and installs nothing if one is unsafe. It then starts the API and Caddy, now and after every reboot.

## 6. Nightly backups, in a place of their own

Two servers must **never** share one backup folder: each would delete the other's old backups, and a restore could pick the wrong server's.

In Backblaze, make a new bucket and a key for that bucket only, as in [instabox.md](instabox.md) step 13, "Backblaze (browser)", with the region closest to this server. Then write the settings listed there into `~/.config/artlens-backup.env`, with a new `RESTIC_PASSWORD`. Keep them all in your password manager:

```bash
mkdir -p ~/.config
install -m 600 /dev/null ~/.config/artlens-backup.env && nano ~/.config/artlens-backup.env
cd ~/artlens
bash infra/instabox/backup.sh init
sudo systemctl start artlens-backup@backup      # the first backup
bash infra/own-server/install.sh api            # turns the nightly and monthly timers on
```

The next day, after 00:00 UTC, when Backblaze's daily download limit is free again after step 4, run the restore drill once. It restores the backup into throwaway databases and must end with `verify passed`:

```bash
sudo systemctl start artlens-backup@verify
sudo journalctl -u artlens-backup@verify --since today --no-pager | grep 'backup:'
```

**Set `BACKUP_PING_URL` too.** It is the only warning when backups fail or stop. Make a free check at [healthchecks.io](https://healthchecks.io) for this server alone, with a period of 1 day and a grace of a few hours, and put its address into `~/.config/artlens-backup.env`. The address is a secret: anyone who has it can report a backup that never ran. Without it the backups still run, and `install.sh api` and `install.sh check` print a `WARNING`.

A backup missed while the server was off runs when it starts again, within about 15 minutes. One that fails, because the internet or Postgres is not ready yet for example, is tried 4 times, 15 minutes apart, and `systemctl start` waits that long too; `sudo journalctl -u artlens-backup@backup` has the reason at once. If the power goes **during** a backup, the next one is the next night's: systemd counts the started one as done. To get one sooner, run `sudo systemctl start artlens-backup@backup`. It holds the databases and the pictures that galleries uploaded (`data/images/gallery`). `data/images`, `data/keypoints` and `data/vocabulary` are otherwise not in it; keep the Mac's copy. Photos that visitors sent are never in it, as promised to them.

After an update that changes `backup.sh`, run one backup and one drill by hand, and record the result, as in [instabox.md, step 13](instabox.md#13-nightly-backups-28).

## 7. The address

**Server:**

```bash
cloudflared tunnel login                        # opens a page: choose the domain
cloudflared tunnel create artlens               # prints the tunnel's id
cloudflared tunnel route dns artlens api.<domain>
bash infra/own-server/install.sh tunnel <tunnel id> api.<domain>
shred -fu ~/.cloudflared/cert.pem ~/.cloudflared/<tunnel id>.json   # no longer needed here
```

**Cloudflare, in the browser,** for the domain: SSL/TLS → Edge Certificates → turn on **Always Use HTTPS**, and set the minimum TLS version to 1.2. Leave Bot Fight Mode off: the phone app can't solve its puzzles.

Cloudflare can read the traffic it passes on, scan photos included, as InstaBox's proxy can today. The privacy text names it on the day of the move (step 10).

## 8. Check it, then restart the machine and check again

**Server:**

```bash
bash infra/own-server/install.sh check https://api.<domain>
sudo reboot
# sign in again and wait about a minute:
cd ~/artlens && bash infra/own-server/install.sh check https://api.<domain>
```

After a boot it takes about a minute until everything runs. If a line says `WRONG` before that, wait and run the check again. It may ask for your `sudo` password, to see which program holds each open port.

Then every line must say `ok`: each service starts at boot and runs, nothing but SSH listens on the network over TCP (Tailscale's own ports are fine, if you [use it](#grafana-from-your-own-devices-optional)), `/health` is hidden and a scan needs a key.

Then, from a phone on **mobile data**, confirm that the limits see your own address: **server**, `sudo journalctl -u artlens-api -n 20` shows the phone's public address on its scan, not `127.0.0.1`.

## 9. Scan times, before and after

Connect the Mac to the phone's hotspot, so its requests go over **mobile data**. **Mac**, once for each server, with a key made on that server (`uv run python -m artlens_ai.api_keys create --label "Move timing"`) in `ARTLENS_API_KEY`:

```bash
uv run python .github/scripts/network_timing.py --api <address> --photos 10 --profiles 4G
```

The script also adds its own 4G limits, the same for both servers, so compare the two results and don't read them as plain scan times. Then scan ten artworks with the phone on each server. Post both medians, and how many of the ten matched on each, on #531.

## 10. Our own server first, InstaBox only when it is off

After this step our own server answers every request. Only when it can't be reached does InstaBox answer, from a copy. The container has its own check, [below](#the-container-later).

```mermaid
flowchart LR
    N[App and website] --> W[Cloudflare Worker]
    O[Apps that only know InstaBox] --> F[InstaBox: Caddy]
    F -->|passed on| W
    W -->|1. always first| S[Our own server]
    W -->|2. only when 1 can't be reached| I[InstaBox: its own API, a copy]
```

[`infra/worker/fallback.js`](../infra/worker/fallback.js) decides, on Cloudflare's free plan:

| Situation | What happens |
|---|---|
| Our server answers, an error included (401, 429, a 503 "busy") | The visitor gets that answer. InstaBox is not asked |
| The tunnel is down, Caddy can't reach the API (502, 504, 520–527, 530), or nothing comes within 15 seconds | Scans (8 MB at most) and reading go to InstaBox. For 30 seconds our server isn't asked again; then one request tries it, and if it answers, everything goes there again. One slow answer alone (504, 524 or 15 seconds) doesn't count as off: only two in a row do. Cloudflare runs many copies of the Worker, and each finds out for itself |
| The same, for a sign-up, an upload, a photo sent or its deletion | It is sent **once**, and never to InstaBox. If it surely never arrived, the answer is that ArtLens can't save this right now, with `Retry-After`. If our server may have saved it although no answer came, the answer says so, and to check before sending it again |
| InstaBox sleeps | It wakes up in up to 45 seconds, so the first scan is slow or must be tried again. Its "waking up" page is never passed on as an answer: the visitor gets a 503 in plain words. The app tries 3 times by itself, then keeps the photo and sends it when it can, for 24 hours |
| Both are off | "ArtLens is not available right now. Try again in a few minutes." The app keeps the photo as above |
| The Worker's 100,000 free requests a day are used up (until 00:00 UTC) | Cloudflare leaves the Worker out and asks our server directly (**Fail open**, below). Limits still count each visitor. InstaBox doesn't step in until then, and apps that only know InstaBox get an answer only while our server is on |

**InstaBox as a standby** (`STANDBY=true`) answers scans and reading, and refuses with 503 and `Retry-After` everything that would be saved: the next copy would delete it without a word. A phone that signed up after the copy gets 503 too, not "wrong key", or the app would try to sign up again.

**The copy.** Our server makes its nightly backup, now with the pictures that galleries uploaded, and then wakes InstaBox with one request. InstaBox looks once an hour while it is awake, and once right after waking, whether there is a newer backup, and takes over the database (about 2 MB), the pictures that differ and the search index of new artworks. The pictures and then the database are in use **as soon as they are replaced**, the database in one step. Only the note of how old the copy is comes last. So after a copy that is cut off, InstaBox may already answer from the new data while the note is still the old one; the next run does the rest. Meanwhile a new artwork may not be found yet, but never a wrong one.

- **What it refuses:** before it changes anything, the copy stops if our server's backup holds no artworks or no keys, or fewer than half the artworks that InstaBox has: a server that lost its data makes backups too. It also stops if the backup holds fewer than half the gallery pictures that InstaBox has. Look at our server first. If the artworks were removed on purpose, run it once by hand on InstaBox: `cd /data/home/artlens && ALLOW_FEWER_ARTWORKS=1 bash infra/instabox/backup.sh copy` (for pictures: `ALLOW_FEWER_PICTURES=1`).
- **When its monitor hears of a failure:** the copy failed, pictures could not be indexed (until a later copy has them), or our server's newest backup is over 52 hours old. One night that our server was off is not reported.
- **How old it is:** normally up to a day, plus the time our server was off.
- **The longest time:** a copy older than 7 days answers nothing (`STANDBY_MAX_AGE_HOURS=168`). So a revoked key or a deleted artwork lives on InstaBox for 7 days at most, usually one. For an urgent one, also run `sudo systemctl start artlens-backup@backup` on our server, then `sudo systemctl start artlens-backup@copy` on InstaBox.
- **Deleted is not gone everywhere at once:** a picture that a gallery deleted stays in our encrypted backups for up to 4 weeks (7 daily and 4 weekly ones are kept), and Backblaze keeps what was pruned for 30 days more. Only who holds our keys could read it, and only a restore would bring it back. The pruning runs only with the nightly backup, so it waits while our server is off.
- **Not copied:** photos visitors sent, the activity log and test results. While InstaBox answers, `/live` and the team page show its own few lines.
- **A new model, vocabulary or a change to many museum pictures** is not copied either: run the same command on both servers. A new model makes the copy stop with a message.

**The gap that stays.** InstaBox's free plan runs for about 8 hours and then rests for about 2 hours. If our server is off for longer than that, both can be off together. Leaving our server on at night, with sleep turned off, is the only real cure; everything here works either way.

### Before the day

Nothing changes for visitors yet.

- **The owner has accepted step 9's results on #531.**
- **The same version on both:** deploy on InstaBox and here (both must have `infra/worker/fallback.js`), then here `bash infra/own-server/install.sh api`. Changes to the catalogue made by hand are done on both.
- **The same time zone:** `timedatectl show -p Timezone --value` prints the same on both. If not, **server:** `sudo timedatectl set-timezone <InstaBox's zone>`, then `sudo systemctl restart artlens-api`.
- **Backups:** one backup and one drill by hand after the update (step 6), and one nightly backup seen that ran **by itself**: `systemctl list-timers 'artlens-backup*'` shows when. One that was due while the server was off runs within minutes after it is back. `BACKUP_PING_URL` is set here.
- **restic on InstaBox is 0.17 or newer:** `restic version`. The copy needs `restore --delete`.
- **Cloudflare lets the app through:** in the domain's Security Settings, turn **Browser Integrity Check** off, like Bot Fight Mode (step 7). It is [on by default](https://developers.cloudflare.com/waf/tools/browser-integrity-check/) and stops callers that are not a usual browser.
- **A large upload fits.** Cloudflare waits [125 seconds](https://developers.cloudflare.com/fundamentals/reference/connection-limits/) for an answer. Over the phone's hotspot, send 10 large photos of your own to a test event here, with the command in [galleries.mdx](../api-docs/galleries.mdx) ("Add artworks to an event") and `-w '%{http_code} %{time_total}\n'` added. It must end with `201` in under 100 seconds. The last restore (below) removes these test artworks.
- **The secret,** which proves to each side that a visitor's address is right. **Server:**
  ```bash
  (umask 077; openssl rand -hex 32 > ~/forward-secret)
  sudo install -m 640 -g caddy ~/forward-secret /etc/caddy/forward-secret
  ```
  Take it to InstaBox as `~/forward-secret` too, by way of the Mac as in step 3, with `chmod 600`.
- **The Worker. Only the owner can do this, in Cloudflare:**
  1. Workers & Pages → Create → a Worker from the "Hello World" example, named `artlens-fallback`. Then **Edit code**, replace everything with [`fallback.js`](../infra/worker/fallback.js) and deploy.
  2. Its Settings → Variables and Secrets: `API_HOST` (`api.<domain>`) and `INSTABOX_HOST` (InstaBox's host) as text, both without `https://`, and `FORWARD_SECRET` as a **secret**, the content of `~/forward-secret`. Without all three it answers every request with an error.
  3. Its Settings → Domains & Routes: turn off `workers.dev` and the preview addresses. Add a **Route**, not a custom domain: `api.<domain>/*`, with the failure mode **Fail open**.
  - **Check:** `bash infra/own-server/install.sh check https://api.<domain>` says `ok` everywhere, and a scan through the new address shows the phone's own public address in `sudo journalctl -u artlens-api -n 20`.
  - **Way back:** delete the route. The address then goes straight to the tunnel, as before.
- **A key that can only read.** In Backblaze, add an application key for **this server's** bucket only, with the access **Read Only**. InstaBox gets this one, never the key that can delete.

### On the day

Choose a quiet hour on a day without a restore drill: the restore in 2 uses most of Backblaze's free downloads. From 1 until 3 is done, scans don't work; the app keeps the photo and tries again later.

**1. Stop the API on InstaBox and make its last backup.** It must be this fresh: phones that signed up since an earlier restore would be refused.

```bash
cd /data/home/artlens                                    # InstaBox
sudo systemctl disable --now artlens-api
sudo systemctl start artlens-backup@backup
uv run python -m artlens_ai.api_keys list | wc -l        # note this number
umask 077
tar -cf ~/only-here.tar $(ls -d data/vocabulary data/gallery data/images/gallery data/keypoints/gallery data/keypoints-lowres/gallery \
  data/contributions data/logs/api.log* data/results.json 2>/dev/null)
```

The last three of `data` are in no backup: photos visitors chose to send, the activity log that the team dashboard reads, and the test results. The photos move only now, so one that was deleted on InstaBox before can't come back.

- **Check:** `sudo journalctl -u artlens-backup@backup -n 5 --no-pager` shows a finished backup, and `tar -tf ~/only-here.tar` lists the files.
- **Way back:** `sudo systemctl enable --now artlens-api`.

**2. Bring everything to our own server.** First empty its own test log and results, and any sent photos from a test or an earlier try, then bring the file over as in step 3 ("**Mac**", second part):

```bash
cd ~/artlens                                             # server
sudo systemctl stop artlens-api
rm -rf data/contributions data/logs/api.log* data/results.json
```

When the file is unpacked, do step 4 again, with `install.sh passwords`, and then:

```bash
uv run python -m artlens_ai.api_keys list | wc -l        # server: the same number as on InstaBox
ls data/images/gallery | wc -l                           # server: the same number as on InstaBox, or 3 deletes some there
bash infra/own-server/install.sh api                     # starts the API and waits until it answers
bash infra/own-server/install.sh check https://api.<domain>
sudo systemctl start artlens-backup@backup               # what InstaBox copies in 3
```

- **Check:** the numbers match, every line says `ok`, the backup finished, and scans through the new address work (step 9's script, with a new key).
- **Way back:** as in 1, and on the server `rm -rf ~/artlens/data/contributions`: a photo that is deleted on InstaBox later must not stay here. Nobody uses this server yet, so nothing is lost.

**3. Make InstaBox the standby.** From here on, its own databases are replaced by the copy.

First its settings. Keep the old backup settings for the way back, and write new ones with **our own server's** `RESTIC_REPOSITORY`, `RESTIC_PASSWORD` and region, the **read-only** key, and a `BACKUP_PING_URL` of its own (a check with a period of 1 day and a grace of 1 day, because InstaBox sleeps):

```bash
cd /data/home/artlens                                    # InstaBox
sudo systemctl disable --now artlens-backup.timer artlens-backup-verify.timer
mv -n ~/.config/artlens-backup.env ~/.config/artlens-backup.env.before-move
install -m 600 /dev/null ~/.config/artlens-backup.env && nano ~/.config/artlens-backup.env
nano .env                                                # STANDBY=true
sudo cp infra/instabox/artlens-copy.timer /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl start artlens-backup@copy                 # the first copy
sudo journalctl -u artlens-backup@copy -n 20 --no-pager  # must end with "the copy is complete"
sudo systemctl enable --now artlens-copy.timer artlens-api
curl -s http://127.0.0.1:8001/status                     # {"status":"ok"}: it has a usable copy
```

Then the way in, which passes on what old apps send:

```bash
NEW=api.<domain>
sudo cp -n /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-move   # -n: a second try keeps the first copy
HOST=$(sed -n 's/^[[:space:]]*bind //p' /etc/caddy/Caddyfile.before-move)
TRUSTED=$(sed -n 's/^[[:space:]]*trusted_proxies static *//p' /etc/caddy/Caddyfile.before-move)
sudo install -m 640 -g caddy ~/forward-secret /etc/caddy/forward-secret
sed "s#@HOST@#$HOST#g; s#@TRUSTED@#$TRUSTED#g; s#@NEW_HOST@#$NEW#g" infra/instabox/forward.Caddyfile > ~/forward.Caddyfile
[ -n "$HOST" ] && caddy validate --config ~/forward.Caddyfile --adapter caddyfile &&
  sudo cp ~/forward.Caddyfile /etc/caddy/Caddyfile && sudo systemctl restart caddy
```

**Server:** add `STANDBY_URL=https://<InstaBox's host>` to `~/.config/artlens-backup.env`, so that each backup wakes InstaBox.

- **Check,** from the Mac, with **InstaBox's** address: `/status` answers 200, `/health` 404 and `curl -X POST <address>/v1/scan` 401. Then scan with the published app: the scan appears on the **server**, in `sudo journalctl -u artlens-api -n 20`, with the phone's own public address. If it shows InstaBox's public address instead, the secrets differ. If it shows a private address, InstaBox's `TRUSTED` is empty, and that is expected (see below).
- **Check the switch-over.** **Server:** `sudo systemctl stop artlens-tunnel`. Within a minute a scan with the app works again, and is in InstaBox's `sudo journalctl -u artlens-api -n 20`. `curl -i -X POST https://api.<domain>/v1/register` answers 503 in plain words. Then `sudo systemctl start artlens-tunnel`: after about half a minute scans are on the server again.
- **Way back:** stop the server's API and copy its `data/contributions` back to InstaBox, then delete it on the server. On InstaBox:
  ```bash
  cd /data/home/artlens
  sudo systemctl disable --now artlens-copy.timer artlens-api
  mv ~/.config/artlens-backup.env.before-move ~/.config/artlens-backup.env
  nano .env                                              # STANDBY=false
  bash infra/instabox/backup.sh restore                  # its own last backup, from 1
  sudo cp /etc/caddy/Caddyfile.before-move /etc/caddy/Caddyfile
  sudo systemctl enable --now artlens-api artlens-backup.timer artlens-backup-verify.timer && sudo systemctl restart caddy
  ```
  What changed on our server since (new phones' keys, gallery uploads) is then not on InstaBox. Backblaze's free downloads allow one such restore a day, so this way back may have to wait until 00:00 UTC.
- **The same day,** once the checks pass, delete what must not stay behind. InstaBox: `cd /data/home/artlens && rm -rf data/contributions data/logs/api.log* ~/only-here.tar && shred -u ~/forward-secret`. Server: `shred -u ~/forward-secret ~/.config/instabox-backup.env`. A visitor who deletes a photo now deletes it on our server only.
- **Four weeks after the switch. Only the owner can do this: put the date in your calendar today.** InstaBox's old backups are no longer pruned once its backup timer is off, so what was deleted since, keys and gallery pictures included, would stay in them for ever. When the way back above is no longer needed:
  1. **Backblaze:** look at the bucket's name twice: it must be **InstaBox's old one**, not our server's. Delete its files and then the bucket, with all versions, and its application key.
  2. **InstaBox:** `shred -u ~/.config/artlens-backup.env.before-move`, and also `shred -u /var/tmp/artlens-backup/pre-restore-*.dump` if there are any.
  3. Delete the old `RESTIC_PASSWORD` from your password manager, and write the date on #711.

  From then on, going back to InstaBox means restoring our own server's newest backup there, with our server's own key in the settings: a restore needs one that can also write, for restic's lock.

**4. Better Stack and every other monitor. Only the owner can do this.**

- Move the monitor of `/status` to `https://api.<domain>/status`. It is up as long as **either** server answers.
- **Remove every monitor of InstaBox's own address,** the one of `/health` included (watch `https://api.<domain>/health` instead). One request every few minutes keeps InstaBox awake all day, and then it rests when it is needed.
- Move the monitor of `/status/scans` only once `https://api.<domain>/status/scans` answers 200. It answers 503 when more than half of the newest scans (up to 50, of the last 24 hours) found nothing, or the slowest took over 2 seconds: so test scans of bad photos cause it too. It clears by itself once newer scans go well, or after 24 hours.
- To hear that **our own server** is off although InstaBox answers: in Cloudflare, Notifications → add → **Tunnel Health Alert**.
- While our server is off, the monitor's requests reach InstaBox and keep it awake. So visitors don't wait for it to wake up, but its 8 hours run out sooner. If you turn our server off every night, pausing the monitor for the night is the alternative.
- **Way back:** put the old addresses back.

**5. Change the address, in the second pull request of #711.** It changes the website, its security policy, the API docs, the `Makefile` and the privacy text, which names Cloudflare from then on. Merge it on the same day, and not before 3 is checked.

- `FORMER_SERVERS` in `mobile/src/settings.ts` stays as it is: it must keep InstaBox's address, or no phone moves.
- **Check:** open the dashboard and sign in on the team page.
- **Way back:** revert the pull request. The old address still works, through InstaBox.

**6. Release the phone app.** Set `EXPO_PUBLIC_API_URL` in `mobile/.env` and make a new app release. An updated app finds InstaBox's address in `FORMER_SERVERS` and moves to the new one with the same key.

- **Check:** update a phone that had the old app and scan. The scan is on the server, and InstaBox's Caddy log (below) has no new line.
- **Way back:** see [Roll back](#roll-back-or-go-back-to-instabox).

**7. In the first week, find out how long InstaBox lasts.** Not known yet: whether sleeping by day gives it its full 8 hours back.

- After a quiet day, look at how long it was awake, in InstaBox's own overview. If it never sleeps, something still asks its address: `sudo journalctl -u caddy --since today`.
- Then turn our server off for an evening and note when `https://api.<domain>/status` stops answering. Write the hours on #711.

#### What this means for the limits

Every visitor keeps limits of their own on every way: directly, through InstaBox, and when InstaBox answers. Cloudflare would name InstaBox or the Worker as the caller, so each of them sends the visitor's address along (`X-ArtLens-Visitor`) with the secret that only they hold (`/etc/caddy/forward-secret` and the Worker's `FORWARD_SECRET`). Both first delete whatever a caller sent under these names. Without the right secret the address isn't believed, and InstaBox refuses a request that only claims to come from the Worker. What the Worker sent to InstaBox is never passed on again, so nothing goes round in a circle.

If the secret ever leaks, its holder can only dodge the limits per address: write a new one in all three places.

InstaBox can name only the visitors it can tell apart itself. If its `TRUSTED` is empty ([instabox.md](instabox.md) step 7), old apps share one limit, exactly as they do today.

### When nobody uses InstaBox's address any more

Phones update by hand, from the Downloads page, so plan for about eight weeks after 6. InstaBox writes one line for each scan that reaches its address, without the visitor's address or key. Count the last week's:

```bash
sudo journalctl -u caddy --since "7 days ago" --no-pager | grep -c '"uri":"/v1/scan'      # InstaBox
```

Scans that InstaBox answered as the standby count too. InstaBox then stays as the standby. To give it up: delete the Worker's route first, then `sudo shred -u /etc/caddy/forward-secret` on the server and take `STANDBY_URL` out. An app that was never updated stops working when InstaBox is switched off.

## The container, later

This server runs the API directly, as InstaBox does. The [container](container.md) must **not** take over until every match was the same here **and the owner has seen every other difference and accepted the result on #531**.

**Server,** with the API running directly (step 5), start the container of the same commit next to it:

1. Use the command in [container.md, "Run it"](container.md#run-it) with four changes: the name `artlens-api-test`, the port `-p 127.0.0.1:8002:8001`, the image `ghcr.io/kishor-git22/artlens-api:$(git rev-parse HEAD)`, and `--tmpfs /data/logs` added, so the two don't write to one log file. Leave out `--restart unless-stopped`.
2. Put a scan key in `ARTLENS_API_KEY` (`uv run python -m artlens_ai.api_keys create --label "Container check"`) and send the same 70 photos to both, which takes about three minutes:
   ```bash
   uv run python .github/scripts/compare_apis.py --first http://127.0.0.1:8001 --second http://127.0.0.1:8002
   ```
3. Post the whole output on #531: matches, both scan times on Linux x86, and every weak suggestion that differs. The script ends with `A MATCH DIFFERS` if a match is not the same; the container then doesn't go live.
4. `docker rm -f artlens-api-test`, and revoke the key.

Only after the owner writes on #531 that they accept the result: add the numbers to [container.md](container.md) and plan the switch.

## Grafana from your own devices (optional)

[Grafana](metrics.md) listens on `127.0.0.1:3000` only. An SSH tunnel is enough for a look now and then. For an address that always works, use [Tailscale](https://tailscale.com/) (free for personal use): a private network between your own devices. Nobody else can open the address, as long as you invite nobody to your Tailscale network and share the server with nobody.

You open no router port for it yourself, but Tailscale may ask the router for a UDP port (through UPnP, NAT-PMP or PCP), to connect your devices directly. That port carries only Tailscale's own encrypted traffic, never Grafana in the open. If you don't want it, turn those functions off in the router; Tailscale then goes through its own relay servers when it can't connect directly.

1. **Tailscale, in the browser:** make an account. On the admin console's DNS page, turn on MagicDNS and **HTTPS Certificates**. The server's name in Tailscale then appears in a [public list of certificates](https://tailscale.com/kb/1153/enabling-https), so give it a name that says nothing about you, the place or the machine, before step 3.
2. **Server:** install Tailscale from [its guide](https://tailscale.com/kb/1031/install-linux), then run `sudo tailscale up` and open the link it prints. Rename the server on the admin console's Machines page. There, also choose **Disable key expiry** for it, or it drops out of the network after some months.
3. **Server:**
   ```bash
   sudo tailscale serve --bg 3000          # prints the private address; still on after a reboot
   bash infra/own-server/install.sh check  # must still say ok everywhere
   ```
4. Install Tailscale on your phone or computer, sign in to the same account and open that address.

**Never use `tailscale funnel`:** it puts Grafana on the public internet. `check` says `WRONG` if Funnel is on. It accepts only the ports that Tailscale itself holds on its own private addresses, and still names every other open TCP port. It does not list UDP ports. To stop sharing: `sudo tailscale serve reset`.

## Deploy a new version

**Server:** the same script as on InstaBox. It takes the newest commit that passed CI, and goes back by itself if the API doesn't come up healthy.

```bash
cd ~/artlens && PUBLIC_URL=https://api.<domain> bash infra/instabox/deploy.sh
```

**InstaBox**, right after it: the copy stops until both run the same version. With `STANDBY=true` the script asks InstaBox's own API, not port 8000, which leads here. A copy that is missing or too old doesn't stop the update, because the next copy may need it; the script then says that scans wait for that copy:

```bash
cd /data/home/artlens && bash infra/instabox/deploy.sh
```

A change to `infra/worker/fallback.js` must be pasted into Cloudflare by hand (step 10).

If a release changes Caddy's rules, a service file or the tunnel, run `install.sh api` (and `install.sh tunnel …`) again.

## Roll back, or go back to InstaBox

- **A bad version:** the deploy script goes back by itself. To go back later, revert the change on `main` and deploy again.
- **The tunnel:** `sudo systemctl stop artlens-tunnel` takes the API off the internet at once.
- **Only the switch-over:** delete the Worker's route. Everything then goes to this server, and nothing to InstaBox.
- **Back to InstaBox:** take the ways back of step 10 from the last one you did to the first, and make an app release with InstaBox's address in which `FORMER_SERVERS` holds the new server's address instead. InstaBox still has its own last backup, until the owner deletes it four weeks after the switch (step 10); after that, restore this server's newest one there. What changed on the new server since the move (new phones' keys, gallery uploads) is not there.

## When something is wrong

| What you see | Look at |
|---|---|
| The address gives a Cloudflare error 1033 or 530 | The Worker's route is missing or its daily limit is used up, and the tunnel is down: `systemctl status artlens-tunnel`, `journalctl -u artlens-tunnel -n 50` |
| `{"detail":"Service unavailable. Try again shortly."}` | Caddy runs, the API doesn't: `journalctl -u artlens-api -n 50` |
| Scans say the key is refused, or the API can't sign in to Postgres | `install.sh passwords` was not run after a restore |
| `check` says `WRONG` just after a boot | Wait about a minute and run it again |
| The API stops at once and its log names `GLITCHTIP_DSN` | Empty it in `.env` or paste the whole address, then `sudo systemctl restart artlens-api` |
| The address says "The Worker has no settings" | `API_HOST`, `INSTABOX_HOST` or `FORWARD_SECRET` is missing in the Worker's settings (step 10) |
| The address says "ArtLens does not answer at this address" | The Worker's route covers more than `api.<domain>/*`, or `API_HOST` is another name |
| InstaBox's `/status` on port 8001 says `"copy":"missing or too old"` | It has no copy, or one older than 7 days: `sudo journalctl -u artlens-backup@copy -n 30` on InstaBox |
| The copy says "the copy here stays as it is" | Our server's backup holds no data, or far fewer artworks: look at our server first (step 10, "What it refuses") |
| The copy says "deploy the same version on both" | Deploy on both servers, then make a new backup here |
| `docker` says "permission denied" | Your session is older than the `docker` group: step 1 |
| A backup or restore fails with `download_cap_exceeded` | Backblaze's daily limit is used up: wait until 00:00 UTC, then run it again |
| `check` names an address that listens on the network | Stop that program, or make it listen on `127.0.0.1` |

When the server is off, InstaBox answers by itself (step 10), and this server takes over again when it is back. When both are off, the app keeps the photo and tries again later, and Better Stack sends an email.
