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

- **No router port is opened.** `cloudflared` dials out to Cloudflare, and visitors come back through that connection.
- **Only the API is published.** Everything listens on `127.0.0.1`.
- **Same files as InstaBox:** the API service, Caddy's rules, the deploy and the backups. The one difference is where Caddy reads the visitor's address: from `CF-Connecting-IP`, which Cloudflare sets itself whatever the visitor sends. The API's per-network limits count by that address, and `infra/tests/test_own_server.sh` checks it with the real Caddy.

**You need:** Ubuntu 24.04 with 4 cores, 8 GB of memory and 40 GB free; a domain managed by Cloudflare's free plan; the Mac with the catalogue. If Ubuntu runs in a virtual machine, set the virtual machine to start with its host.

Never write the server's home address, its hardware or any key in an issue, a pull request or this file.

Commands marked **server** run on the new server as your login user, **Mac** on the Mac in the repo, **InstaBox** on the InstaBox machine.

## 1. Programs

**Server:** install Docker with Compose from [Docker's Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/), Caddy 2.10 or newer from [Caddy's guide](https://caddyserver.com/docs/install#debian-ubuntu-raspbian), `cloudflared` from [Cloudflare's package repository](https://pkg.cloudflare.com/) and `uv` from [its guide](https://docs.astral.sh/uv/getting-started/installation/). Then:

```bash
sudo apt-get install -y restic gh git make
sudo usermod -aG docker "$USER"         # sign out and in again afterwards
caddy version && cloudflared --version && uv --version && docker compose version
```

## 2. The code and its secrets

**Server:** follow [instabox.md](instabox.md) steps 2 and 3 for the read-only GitHub token and `.env`, with the folder `~/artlens`. Make every password and key new. Also set:

- `CORS_ORIGINS`, `REGISTRATION_ENABLED` and the other switches as on InstaBox;
- `HEALTH_TOKEN`: required, the install refuses to go on without it.

```bash
cd ~/artlens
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
install -m 600 /dev/null ~/.config/instabox-backup.env && nano ~/.config/instabox-backup.env
cd ~/artlens
BACKUP_ENV_FILE=~/.config/instabox-backup.env bash infra/instabox/backup.sh restore   # type: restore artlens
bash infra/own-server/install.sh passwords                     # the restore brought InstaBox's passwords
uv run python -m artlens_ai.build_index --refill-cache         # Valkey is not in the backup
shred -u /var/tmp/artlens-backup/pre-restore-*.dump
```

Without a card, Backblaze allows about 1 GB of downloads a day: one restore, and no restore drill on the same day.

## 5. Start everything

**Server:**

```bash
bash infra/own-server/install.sh api
```

It checks the settings first and installs nothing if one is unsafe. It then starts the API and Caddy, now and after every reboot.

## 6. Nightly backups, in a place of their own

Two servers must **never** share one backup folder: each would delete the other's old backups, and a restore could pick the wrong server's.

Write `~/.config/artlens-backup.env` ([instabox.md](instabox.md) step 13) with a new bucket, a key for that bucket only and a new `RESTIC_PASSWORD`, all kept in your password manager. Then:

```bash
bash infra/instabox/backup.sh init
sudo systemctl start artlens-backup@backup      # the first backup
bash infra/own-server/install.sh api            # turns the nightly and monthly timers on
```

The next day, so that Backblaze's daily download limit is free again after step 4, run the restore drill once. It restores the backup into throwaway databases and must end with `verify passed`:

```bash
sudo systemctl start artlens-backup@verify
sudo journalctl -u artlens-backup@verify --since today --no-pager | grep 'backup:'
```

**Set `BACKUP_PING_URL` too.** It is the only warning when backups fail or stop. Make a free check at [healthchecks.io](https://healthchecks.io) for this server alone, with a period of 1 day and a grace of a few hours, and put its address into `~/.config/artlens-backup.env`. The address is a secret: anyone who has it can report a backup that never ran. Without it the backups still run, and `install.sh api` and `install.sh check` print a `WARNING`.

A backup missed while the server was off runs when it starts again, within about 15 minutes. One that fails, because the internet or Postgres is not ready yet for example, is tried 4 times, 15 minutes apart, and `systemctl start` waits that long too; `sudo journalctl -u artlens-backup@backup` has the reason at once. If the power goes **during** a backup, the next one is the next night's: systemd counts the started one as done. To get one sooner, run `sudo systemctl start artlens-backup@backup`. `data/images`, `data/keypoints` and the uploads of galleries are not in it; keep the Mac's copy.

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
# sign in again, wait two minutes:
cd ~/artlens && bash infra/own-server/install.sh check https://api.<domain>
```

Every line must say `ok`: each service starts at boot and runs, nothing but SSH listens on the network, `/health` is hidden and a scan needs a key.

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
| `check` names an address that listens on the network | Stop that program, or make it listen on `127.0.0.1` |

When the server is off, the API is off: the app keeps the photo and tries again later, and Better Stack sends an email. Nothing switches to InstaBox by itself.
