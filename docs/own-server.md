# Running ArtLens on our own server (#531)

How to run the API, the matcher, ArtLens-1, Postgres, Qdrant and Valkey on a Linux machine of our own. A [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) gives it an address. [InstaBox](instabox.md) stays as the way back until this server has proved stable.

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
- **`CORS_ORIGINS`, `REGISTRATION_ENABLED`** and the other switches: as on InstaBox.
- **`GLITCHTIP_DSN`:** leave it empty, or paste the whole address GlitchTip gives ([error-tracking.md](error-tracking.md)). With any other value, `off` for example, the API does not start.

```bash
make up
uv sync --all-packages --locked
make model
```

## 3. The pictures and keypoints

These are not in the nightly backup. **Mac**, over your own network (run it again if it stops; it carries on):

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

A backup missed while the server was off runs when it starts again. `data/images`, `data/keypoints` and the uploads of galleries are not in it; keep the Mac's copy.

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

Cloudflare can read the traffic it passes on, scan photos included, as InstaBox's proxy can today. Name it in the privacy text before the move.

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

## 10. Move

Do this only after step 9 passes **and the owner has accepted its results on #531**. This moves the API run directly; the container has its own check, [below](#the-container-later).

1. Take InstaBox's last state along. Scans stop for a few minutes:
   - **InstaBox:** turn gallery uploads and visitors' photos off for good (empty `GALLERY_POSTGRES_PASSWORD`, `PHOTO_CONTRIBUTIONS_ENABLED=false` in `.env`), so nothing new arrives that would be left behind. Then `sudo systemctl restart artlens-api` and `sudo systemctl start artlens-backup@backup`.
   - Copy the files that exist only on InstaBox again (step 3, second part), this time with `data/contributions` added to the list: photos visitors chose to send. They move only now, so a photo deleted on InstaBox before this can't come back.
   - **Server:** `sudo systemctl stop artlens-api`, do step 4 again, `sudo systemctl start artlens-api`, and delete InstaBox's backup settings: `shred -u ~/.config/instabox-backup.env`.
   - Once the move is done, delete `data/contributions` on InstaBox: visitors were promised that their photos go after 90 days.
2. **Mac:** list every place with the old address, and change them in one pull request:
   ```bash
   git grep -l 'instabox\.tech' -- website api-docs mobile Makefile ':!mobile/src/settings.ts'
   ```
   Leave `FORMER_SERVERS` in `mobile/src/settings.ts` as it is: it must keep InstaBox's address, or no phone moves.

   `website/vercel.json` lists the addresses a browser may call: keep both until the move is done.
3. **Phone app:** set `EXPO_PUBLIC_API_URL` in `mobile/.env` and make a new app release. Phones keep the address they signed up with, so the app itself moves them: `FORMER_SERVERS` in `mobile/src/settings.ts` lists InstaBox's address, and an updated app goes to the new server with the same key. A phone that signed up after step 1 gets a new key by itself. Phones that don't update keep using InstaBox, so leave it running until nobody scans there any more. **InstaBox:** `sudo journalctl -u artlens-api --since "7 days ago" | grep -c 'event=scan'` counts the last week's scans.
4. **Better Stack:** change the address of both monitors (`/status` and `/status/scans`).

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

If a release changes Caddy's rules, a service file or the tunnel, run `install.sh api` (and `install.sh tunnel …`) again.

## Roll back, or go back to InstaBox

- **A bad version:** the deploy script goes back by itself. To go back later, revert the change on `main` and deploy again.
- **The tunnel:** `sudo systemctl stop artlens-tunnel` takes the API off the internet at once.
- **Back to InstaBox:** revert the address change from step 10, point the monitors back, and make an app release with InstaBox's address in which `FORMER_SERVERS` holds the new server's address instead. InstaBox still has its own databases and backups. What changed on the new server since the move (new phones' keys, gallery uploads) is not there.

## When something is wrong

| What you see | Look at |
|---|---|
| The address gives a Cloudflare error 1033 or 530 | The tunnel is down: `systemctl status artlens-tunnel`, `journalctl -u artlens-tunnel -n 50` |
| `{"detail":"Service unavailable. Try again shortly."}` | Caddy runs, the API doesn't: `journalctl -u artlens-api -n 50` |
| Scans say the key is refused, or the API can't sign in to Postgres | `install.sh passwords` was not run after a restore |
| `check` says `WRONG` just after a boot | Wait about a minute and run it again |
| The API stops at once and its log names `GLITCHTIP_DSN` | Empty it in `.env` or paste the whole address, then `sudo systemctl restart artlens-api` |
| `docker` says "permission denied" | Your session is older than the `docker` group: step 1 |
| A backup or restore fails with `download_cap_exceeded` | Backblaze's daily limit is used up: wait until 00:00 UTC, then run it again |
| `check` names an address that listens on the network | Stop that program, or make it listen on `127.0.0.1` |

When the server is off, the API is off: the app keeps the photo and tries again later, and Better Stack sends an email. Nothing switches to InstaBox by itself.
