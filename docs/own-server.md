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

After the move InstaBox keeps its address but only **passes every request on** to this server. The published app knows no other address, so leaving the API running there would split the data: a photo moved here could not be deleted from an old app, because InstaBox would answer 404 to its code.

### Before the day

All of these must be true. Nothing live changes yet, so there is nothing to undo.

- **Two weeks without an outage.** The server has run day and night for two weeks, ending on the day of the move. Better Stack: add a monitor for `https://api.<domain>/status`, not shown on the public status page. An outage starts the two weeks again.
- **The same time zone.** The activity log is written in local time, so "today" and "the last 24 hours" would be wrong after a move between zones. On both, `timedatectl show -p Timezone --value` must print the same. If not, **server:** `sudo timedatectl set-timezone <InstaBox's zone>`, then `sudo systemctl restart artlens-api`.
- **Cloudflare lets the app through.** In the domain's Security Settings, turn **Browser Integrity Check** off, like Bot Fight Mode (step 7). It is [on by default](https://developers.cloudflare.com/waf/tools/browser-integrity-check/) and challenges callers that are not a usual browser, such as the app and InstaBox.
- **A large upload fits.** Cloudflare waits [125 seconds](https://developers.cloudflare.com/fundamentals/reference/connection-limits/) for an answer, then shows error 524, and only its Enterprise plan can change that. Over the phone's hotspot, send 10 large photos of your own to a test event on the new server, with the command in [galleries.mdx](../api-docs/galleries.mdx) ("Add artworks to an event") and `-w '%{http_code} %{time_total}\n'` added. It must end with `201` in under 100 seconds. That time includes sending the photos, so it is stricter than Cloudflare's limit. If it takes longer, don't move: make the upload quicker first. The last restore (below) takes these test artworks out of the catalogue again.
- **Old apps fit the shared limits.** After the move, all phones on the old app count as one visitor ([why](#what-forwarding-means-for-the-limits)). On InstaBox, take the busiest hour's sign-ups and the busiest minute's scans of the last two weeks:
  ```bash
  log() { sudo journalctl -u artlens-api --since "14 days ago" -o short-iso --no-pager; }
  log | grep 'POST /v1/register' | cut -c1-13 | sort | uniq -c | sort -rn | head -1     # at most 10 (limit: 20 an hour)
  log | grep 'POST /v1/scan' | cut -c1-16 | sort | uniq -c | sort -rn | head -1         # at most 150 (limit: 300 a minute)
  log | head -1                                                                         # must be about two weeks old
  ```
  Write both numbers on the issue. They also count the website's visitors, who leave InstaBox with step 4, so the real load will be lower. If one is over half its limit, don't move yet: first make InstaBox send each visitor's address with a secret that only the two servers know.
- **InstaBox has the forwarding rules:** deploy there once more, then `ls infra/instabox/forward.Caddyfile`.
- **The privacy text names Cloudflare** (step 7).

### On the day

Choose a quiet hour. From 1 until 3 is done, scans don't work: the app keeps the photo and tries again later.

**1. Stop the API on InstaBox and make its last backup**, so nothing new arrives that would be left behind.

```bash
cd /data/home/artlens                                    # InstaBox
sudo systemctl disable --now artlens-api
sudo systemctl start artlens-backup@backup
uv run python -m artlens_ai.api_keys list | wc -l        # note this number
umask 077
tar -cf ~/only-here.tar $(ls -d data/vocabulary data/gallery data/images/gallery data/keypoints/gallery data/keypoints-lowres/gallery \
  data/contributions data/logs/api.log* data/results.json 2>/dev/null)
```

The last three are in no backup: photos visitors chose to send, the activity log that the team dashboard reads, and the test results. The photos move only now, so one that was deleted on InstaBox before can't come back.

- **Check:** `sudo journalctl -u artlens-backup@backup -n 5 --no-pager` shows a finished backup, and `tar -tf ~/only-here.tar` lists the files.
- **Way back:** `sudo systemctl enable --now artlens-api`.

**2. Bring it to the new server.** First empty its own test log and results, and any sent photos from a test or an earlier try, then bring the file over as in step 3 ("**Mac**", second part):

```bash
cd ~/artlens                                             # server
sudo systemctl stop artlens-api
rm -rf data/contributions data/logs/api.log* data/results.json
```

When the file is unpacked, do step 4 again (one restore can use up Backblaze's download limit for the day, so do no other that day), and then:

```bash
uv run python -m artlens_ai.api_keys list | wc -l        # server: the same number as on InstaBox
sudo systemctl start artlens-api
until curl -fs -o /dev/null http://127.0.0.1:8000/status; do sleep 2; done     # nothing after 2 minutes: Ctrl+C, see the API's log
bash infra/own-server/install.sh check https://api.<domain>
```

Once every check below passes: `shred -u ~/.config/instabox-backup.env`.

- **Check:** the numbers match, every line says `ok`, and scans through the new address work (step 9's script, with a new key).
- **Way back:** as in 1, and on the server `rm -rf ~/artlens/data/contributions`: a photo that is deleted on InstaBox later must not stay here. Nobody uses the new server yet, so nothing is lost.

**3. Make InstaBox pass everything on.**

```bash
cd /data/home/artlens                                    # InstaBox
NEW=api.<domain>
sudo cp -n /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-move   # -n: a second try keeps the first copy
HOST=$(sed -n 's/^[[:space:]]*bind //p' /etc/caddy/Caddyfile.before-move)
sed "s#@HOST@#$HOST#g; s#@NEW_HOST@#$NEW#g" infra/instabox/forward.Caddyfile > ~/forward.Caddyfile
[ -n "$HOST" ] && caddy validate --config ~/forward.Caddyfile --adapter caddyfile &&
  sudo cp ~/forward.Caddyfile /etc/caddy/Caddyfile && sudo systemctl restart caddy
```

- **Check,** from the Mac, with InstaBox's address: `/status` answers 200, `/health` 404 and `curl -X POST <address>/v1/scan` 401. Then scan with the published app: the scan must appear on the **server**, in `sudo journalctl -u artlens-api -n 20`.
- **Way back:** stop the server's API, copy its `data/contributions` back in place of InstaBox's and delete it on the server. Then on InstaBox, `sudo cp /etc/caddy/Caddyfile.before-move /etc/caddy/Caddyfile`, `sudo systemctl enable --now artlens-api` and `sudo systemctl restart caddy`. What else changed on the new server since (new phones' keys, gallery uploads) is not on InstaBox.
- **The same day,** once the check passes, delete what must not stay behind, on InstaBox: `cd /data/home/artlens && rm -rf data/contributions data/logs/api.log* ~/only-here.tar`. A visitor who deletes a photo now deletes it on the new server only. After this, the way back starts with copying these folders back from the new server.

Don't run the deploy script on InstaBox any more: its health check would ask the new server.

#### What forwarding means for the limits

The new server sees every forwarded phone at one address, InstaBox's. So all of them **together** get 20 sign-ups an hour, 300 scans a minute, 30 first uses of a key a minute, 5 gallery uploads a minute and 100 sent photos a day. Over that they are told to try again later. The limits per key stay as they are, and phones and browsers that use the new address are counted one by one. InstaBox sends no visitor's address along, because the new server could not tell it from one that anybody made up: it believes only Cloudflare. Never make it trust a forwarded address without a secret that proves InstaBox sent it.

Phones update by hand, from the Downloads page, so plan for old apps to stay in use for about eight weeks after step 5. Once a week until InstaBox goes, count the refused requests on the **server**, with InstaBox's address found as in [When InstaBox can go](#when-instabox-can-go):

```bash
sudo journalctl -u artlens-api --since "7 days ago" --no-pager | grep -F ' <address>:' | grep -c '" 429 '
```

It should be 0. If not, old apps are reaching a limit: tell their users to update, or go back (3, above) and add the secret first.

**4. Change the address, in one pull request.** **Mac:** list every place that has the old one:

```bash
git grep -lI 'instabox\.tech' -- ':!mobile/src/settings.ts'
```

- Leave `FORMER_SERVERS` in `mobile/src/settings.ts` as it is: it must keep InstaBox's address, or no phone moves.
- `website/vercel.json` lists the addresses a browser may call: add the new one and keep the old one until InstaBox is switched off.
- In the `Makefile`, change the address, then run `make api-docs`.
- In `docs/crypto.md`, measure the connection again with the new host.
- **Check:** CI passes. Tests compare the website, its security policy and the API docs, and fail if one was forgotten. After the merge, scan on the website and open the dashboard.
- **Way back:** revert the pull request. The old address still works, through InstaBox.

**5. Release the phone app.** Set `EXPO_PUBLIC_API_URL` in `mobile/.env` and make a new app release. Phones keep the address they signed up with, so the app itself moves them: an updated app finds InstaBox's address in `FORMER_SERVERS` and goes to the new server with the same key.

- **Check:** update a phone that had the old app and scan. On the server, the scan's line shows the phone's own address, not InstaBox's.
- **Way back:** see [Roll back](#roll-back-or-go-back-to-instabox).

**6. Better Stack:** change the address of both monitors (`/status` and `/status/scans`), and use the extra one from before the move to watch InstaBox's address while phones still use it.

- **Check:** all are up, and the website's dashboard shows the API as up.
- **Way back:** put the old addresses back.

### When InstaBox can go

Leave InstaBox running until nobody scans through it any more. Find the address it calls from, then count the last week's scans from it. Its address can change, so look it up on several days of that week and count the scans of every address you found:

```bash
curl -s "https://api.<domain>/status?from=instabox"      # InstaBox
sudo journalctl -u artlens-api --since "10 min ago" | grep 'from=instabox'                                # server: shows <address>:0
sudo journalctl -u artlens-api --since "7 days ago" | grep -F ' <address>:' | grep -c 'POST /v1/scan'     # server
```

An app that was never updated stops working when InstaBox is switched off.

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
- **Back to InstaBox:** take the ways back of step 10 from the last one you did to the first: point the monitors back, make InstaBox's own API answer again, revert the address change, and make an app release with InstaBox's address in which `FORMER_SERVERS` holds the new server's address instead. InstaBox still has its own databases and backups. What changed on the new server since the move (new phones' keys, gallery uploads) is not there.

## When something is wrong

| What you see | Look at |
|---|---|
| The address gives a Cloudflare error 1033 or 530 | The tunnel is down: `systemctl status artlens-tunnel`, `journalctl -u artlens-tunnel -n 50` |
| `{"detail":"Service unavailable. Try again shortly."}` | Caddy runs, the API doesn't: `journalctl -u artlens-api -n 50` |
| Scans say the key is refused, or the API can't sign in to Postgres | `install.sh passwords` was not run after a restore |
| `check` names an address that listens on the network | Stop that program, or make it listen on `127.0.0.1` |

When the server is off, the API is off: the app keeps the photo and tries again later, and Better Stack sends an email. Nothing switches to InstaBox by itself.
