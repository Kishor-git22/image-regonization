# Data services

Qdrant, PostgreSQL and Valkey run in Docker from `docker-compose.yml`. The Python code runs natively, outside Docker, so it can use the Mac's GPU.

```bash
make up      # start and wait until healthy
make down    # stop; data is kept in Docker volumes
```

Both read `.env` from the repository root.

| Service | Image | Port (127.0.0.1 only) | Holds |
|---|---|---|---|
| Qdrant | `qdrant/qdrant:v1.20.0` | 6333 | Vectors: `artworks`, `artwork_words` |
| PostgreSQL | `postgres:16-alpine` | 5433 | Catalog: `artworks`, `artists` |
| Valkey | `valkey/valkey:8-alpine` | 6380 | pHash buckets, scan rate limits |

Ports 5433 and 6380 avoid clashing with a Postgres or Redis already running on the Mac. Nothing is reachable from the network.

## Settings (`.env`)

Copy `.env.example` to `.env` and fill every empty value. Generate each secret with `openssl rand -hex 32`. Never commit `.env`; it is git-ignored.

App installs don't use a setting: each gets its own API key, stored hashed and revocable. Create one with `uv run python -m artlens_ai.api_keys create --label "My iPhone"` (shown once; paste it into the app's Settings). A gallery that adds its artworks gets an **upload key**: `... create --label "Gallery ABC iPad" --gallery 1` (the gallery's id); only such a key can upload, and only to that gallery's events, list them with `... list`, and stop one with `... revoke <id>` (it stops working within 60 s; restart the API to cut it off at once). After `artlens_ai.migrate`, re-run `artlens_ai.setup_api_user` so the API role can read new tables such as `api_keys`; until then the API answers 503.

| Variable | Used for |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` | Owner account, used by ingest and migrations |
| `API_POSTGRES_USER`, `API_POSTGRES_PASSWORD` | Read-only role the API uses; create it with `uv run python -m artlens_ai.setup_api_user` |
| `VALKEY_PASSWORD`, `VALKEY_PORT` | Valkey admin user (`default`), used by ingest |
| `VALKEY_API_PASSWORD` | Valkey user the API connects as (`artlens_api`): only `rate:*` and `phash:*`, only the commands it uses. Generate with `openssl rand -hex 32`; after adding it, run `make up` (recreates Valkey) and restart the API |
| `QDRANT_API_KEY`, `QDRANT_PORT` | Qdrant |
| `DATA_DIR` | Where images, keypoints and the vocabulary live (default `data`) |
| `INGEST_USER_AGENT` | Sent to museum servers to identify the ingest; no personal details |

Scan alerts (`SCAN_ALERT_*`) are explained [below](#scan-alerts-better-stack-free). Scan metrics (`METRICS_PORT`, `METRICS_HOST`, `GRAFANA_PASSWORD`) are optional: [docs/metrics.md](../docs/metrics.md).

## After a reboot

Start the Docker runtime first (`colima start`, or `brew services start colima` once to make it automatic), then `make up`.

## Planned

Nothing. The API runs on an InstaBox machine ([docs/instabox.md](../docs/instabox.md)): systemd starts it, Caddy fronts it, InstaBox gives it a public HTTPS address (so no launchd or Tailscale), and nightly backups go to Backblaze B2 (#28). The next step is [our own server](../docs/own-server.md) first and InstaBox as the standby, chosen by a Cloudflare Worker ([worker/fallback.js](worker/fallback.js), #711).

## Self-hosted runners restart themselves

The three Mac runners (`artlens-mac`, `-2`, `-3`) run as LaunchAgents. `./svc.sh install` sets them to start at login but not to restart, so a runner that exits (for example when its GitHub session expires while the Mac sleeps) stays offline and CI waits forever. After installing or re-installing a runner, run:

```bash
bash infra/runner-keepalive.sh
```

It sets `KeepAlive` (restart whenever it exits) and `ThrottleInterval` 30 s on every runner's plist and reloads the ones it changed, one after another. **Run it while the runners are idle:** reloading a runner ends any job it is running. Running it again changes nothing, except that it loads any runner that isn't loaded. `./svc.sh stop` still stops a runner.


## Uptime monitor (Better Stack, free)

- **Monitor:** Better Stack Uptime checks `GET /status` on the InstaBox API every 3 minutes from Asia and Europe (30 s timeout, so a slow wake is not an outage) and emails the owner when the API is unreachable, times out or returns an error. A `degraded` answer is an HTTP 503, so it sends an email too. The checks should also keep InstaBox from going to sleep (not yet measured).
- **Status page:** <https://artlens.betteruptime.com/>, linked from the website's home page. The [dashboard](https://artlens.dev/dashboard) shows its answer and uptime: the visitor's browser reads `https://artlens.betteruptime.com/index.json`, the only Better Stack address `website/vercel.json` allows. It shows only "ArtLens API" and its uptime, never the server's address.
- `/status` is public and says only `ok` or `degraded`; `/health` (with the details) stays local-only.
- Nothing about Better Stack is in this repo: no token, no account id. Change the monitor in the Better Stack dashboard (Monitors → ArtLens API → Configure).
- If the API moves (for example off InstaBox), update the monitor's URL there and the API address in `website/vercel.json` here.

### Scan alerts (Better Stack, free)

A second monitor emails the owner when scans go wrong while the server itself is fine (#374). It checks `GET /status/scans`, which looks at the newest scans in the activity log (at most 50, at most 24 hours old) and answers 503 when either is true:

| Limit | Default | Why |
|---|---|---|
| Scans without a sure match, server failures included | more than 50% (`SCAN_ALERT_MISS_RATE`) | Usually about 20% miss: 21% in the test of 30 December 2026 (1,262 of 1,600 matched, 200 of them unknown artworks) and 19% in the live phone sessions of 3 and 7 December (50 of 62, 17 of 21). At 21%, chance alone puts 20 scans over half less than once in 1,000 times |
| Slowest 5%, the server's own time | over 2 s (`SCAN_ALERT_P95_MS`) | The same limit as the `SlowScans` alert ([docs/metrics.md](../docs/metrics.md)). The tests of 30 and 31 December took 0.95 and 1.31 s. The photo's upload does not count |

With fewer than 20 scans (`SCAN_ALERT_MIN_SCANS`) in the last 24 hours (`SCAN_ALERT_HOURS`), or when the log can't be read, it answers 200: **a quiet day never alerts, and neither does a broken log.** To change a limit, set it in `.env` on the server and restart the API.

**Set it up** (once, after the server runs this version):

1. Open `https://<the API's address>/status/scans` in a browser. It must say `{"status":"ok"}`. "Not Found" means the server still runs an older version.
2. In Better Stack: **Monitors → Create monitor**. URL to monitor: that same address. Keep the default alert, for a URL that becomes unavailable (any answer but 2xx).
3. Name it "ArtLens scans", choose email, a check every 3 minutes and a 30-second timeout, and save.
4. Do not add it to the status page: that page and the dashboard are about the server only.

**When it emails:** open the team page. The scan log shows the misses, and "Slowest scans" shows where the time went. The alert ends by itself when newer scans go well, or when the bad ones are a day old.

**Know this:**

- When the server is unreachable, both monitors email. Better Stack can't make one wait for the other here.
- The address is public, but says only yes or no. `/live` already shows today's match rate and times to anyone.
- Anyone with a scan key can send 20 bad photos and cause a false email. That is all it does: nothing is switched off. Many visitors scanning artworks that ArtLens does not know also look like misses; if that happens often, raise `SCAN_ALERT_MISS_RATE`.

## Merge rules (`main`)

A pull request can merge into `main` only when all of these hold. A repository ruleset
("main merge rules") enforces them:

- **CI status** passed (`.github/workflows/ci.yml`).
- **SonarCloud Code Analysis** passed: SonarSource's own check, which fails when the Quality Gate
  fails. The scan runs in CI stage 6.
- **One approval** on the latest commit. Approvals are dismissed on every push. This is the
  `claude[bot]` product review (`.github/workflows/claude-product-review.yml`), which runs on every
  push of every PR, bot PRs too. On people's PRs it checks issue fit, product, flow and business; on
  bot PRs (Dependabot, the KPI report, release-please) that the change is only what that bot makes.
- All review conversations resolved; the branch is up to date with `main`.
- No force-push to `main` and no deleting it.

**Every PR runs by itself.** Nobody has to start or approve a workflow, whoever opened the PR:

- A workflow that opens a PR uses the ArtLens Bot app's token, never the default `github.token`,
  whose PRs wait for someone to approve their checks. The KPI report and release-please both do.
- `CLAUDE_CODE_OAUTH_TOKEN` is stored twice, as an Actions secret and as a **Dependabot** secret:
  GitHub hides Actions secrets from runs Dependabot starts. Set the second one with
  `gh secret set CLAUDE_CODE_OAUTH_TOKEN --app dependabot` (it asks for the value).
- PRs a person opens are assigned to them (`.github/workflows/assign-author.yml`).
- To accept a finding, such as a new major version of a dependency, resolve its conversation: Claude
  doesn't raise it again.
- PRs from forks are the exception: outsiders' code waits for approval and never gets a secret.
- Claude can't review a PR that changes `claude-product-review.yml` itself: its app refuses a
  workflow that differs from `main`. The admin merges those.

The KPI report (`.github/workflows/kpi.yml`, after each real merge, #397) follows the same rules. Instead of pushing to
`main`, it force-pushes the latest report to the `kpi/update` branch and opens one pull request
(or updates the open one). It does this as the repo's **ArtLens Bot** GitHub App, with a one-hour
token for this repository only (Contents and Pull requests: write), so CI and SonarCloud run on
the pull request. The app has no bypass. release-please opens its PR with the same app. The app's ID is the `BOT_APP_ID` variable and its private key the `BOT_APP_KEY`
secret.

The repository admin can bypass the rules in an emergency (Claude or SonarCloud down); GitHub
records each bypass on the pull request.

To re-apply the ruleset (needs admin):

```bash
gh api -X POST repos/Kishor-git22/image-regonization/rulesets --input infra/main-ruleset.json
```

## Website deployments (Vercel)

- Vercel's free plan allows 100 deployments a day. Every push to a branch with a preview counts, and so does every merge to `main`.
- `git.deploymentEnabled` in `website/vercel.json` turns off previews for the automatic pull requests: `kpi/update`, `release-please--*` and `dependabot/**`. Merging one still updates the live site, because that deploys `main`.
- Once the limit is reached, Vercel's check fails with "retry in 24 hours" and the live site stays on its last version. The check is not required for merging.
