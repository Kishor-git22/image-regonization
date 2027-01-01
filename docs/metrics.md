# Scan metrics (Prometheus and Grafana)

How long scans take, where the time goes, how they end, and an alert when something is wrong (#532). Free, self-hosted and optional: without `METRICS_PORT` the numbers are not served anywhere.

## What is measured

| Metric | Labels | Says |
|---|---|---|
| `artlens_requests_total` | `kind`, `status` | Finished `/v1` requests, refused and failed ones too. Not counted: those over the limit for all callers together, which are refused before anything else |
| `artlens_scans_total` | `result` | Answered scans: match, candidates or no match |
| `artlens_scan_seconds` | `result` | The whole scan, the photo's upload included |
| `artlens_scan_server_seconds` | | The scan without the photo's upload: the server's own time |
| `artlens_scan_part_seconds` | `part` | Each part of the scan; together they are the whole |
| `artlens_scan_stage_seconds` | `stage` | Each matching stage; some contain others |

**Never in a metric:** photos, artworks, addresses, keys, install ids or anything else about a person. Every label comes from a short list in the code, and a test checks it.

## Who can read them

The numbers are on a port of their own, never on the public API, which answers `/metrics` with 404. That port listens only on this machine: the API refuses to start with any address but this machine's or Docker's. Never publish the port, and never add it to Caddy.

## Set it up

1. In `.env`, set `METRICS_PORT=9464` (Prometheus reads exactly this port) and a `GRAFANA_PASSWORD` (`openssl rand -hex 32`). Enter it yourself; never paste it into git or a chat.
2. On Linux, also set `METRICS_HOST=172.17.0.1`, Docker's own address, so the Prometheus container can read the API. On a Mac leave it out.
3. Restart the API, then start both services from the repository root. The first line lets the containers read their settings files:

```bash
chmod -R a+rX infra/metrics
docker compose --env-file .env -f infra/metrics/docker-compose.yml up -d
```

4. Open the dashboard on that machine at <http://127.0.0.1:3000> (user `admin`). For a server, open a tunnel first and use the same address: `ssh -L 3000:127.0.0.1:3000 <server>`. For a private address that always works, see [own-server.md](own-server.md#grafana-from-your-own-devices-optional).

Prometheus keeps 30 days, at most 1 GB. To stop: the same command with `down`. To turn the API's numbers off: `METRICS_PORT=0` and restart it.

The dashboard is [`scans.json`](../infra/metrics/grafana/dashboards/scans.json). Change it there; changes made in Grafana are not kept.

## Alerts

| Alert | Fires when |
|---|---|
| `ApiDown` | Prometheus cannot read the API for 2 minutes. If scans still work, only the metrics port is closed: the API runs on without it and logs why |
| `SlowScans` | The slowest 5% take the server over 2 s, for 5 minutes, with at least 10 scans in 15 minutes. Upload time does not count, so a visitor's slow connection raises nothing |
| `ManyErrors` | More than 5% of requests fail on the server (5xx) for 2 minutes, and at least 5 did in 10 minutes. Refused requests (4xx) do not count |

They show on the dashboard ("Alerts now") and in Prometheus at <http://127.0.0.1:9090/alerts>. Nothing is sent by email or phone. The outside uptime monitors do that: when the API is down and, once the owner has set up the second monitor, when recent scans miss too often or are slow ([infra/README.md](../infra/README.md#scan-alerts-better-stack-free)). That slow limit is the same 2 s as here; a test keeps the two equal.

`bash infra/tests/test_metrics.sh` tests every alert with made-up numbers, both firing and staying quiet. CI runs it.

## Cost

Recording one scan's numbers takes about 0.05 ms (median of 20,000, 0.5 ms at the 99th percentile, on an Apple M4 on 31 December 2026). A scan takes about 450 ms, so that is 0.01% of it.
