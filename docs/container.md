# The API as a container image

One image holds the API and the matcher (#533). The live server does not use it yet; it is the base for running on our own server (#530).

- **Where:** `ghcr.io/kishor-git22/artlens-api:<commit>`, for x86 servers. CI publishes one for every commit on `main`, after the tests and a Trivy scan passed. The exception is a CI run on the Mac instead of GitHub's runners: the Mac builds for ARM, so that image is not published.
- **In it:** the code and its Python packages, run by a user without admin rights (id 10001).
- **Not in it:** settings, secrets, the ArtLens-1 model, the catalogue pictures and the keypoints. CI checks this for every image.

## Build it yourself

```bash
make image      # builds artlens-api:local, tests it and scans it, as CI does
```

## Run it

You need the databases running (`make up`), a filled-in `.env`, and the `data` folder with the model, pictures and keypoints. From the repository root:

```bash
docker run -d --name artlens-api --restart unless-stopped \
  --network artlens_default -p 127.0.0.1:8001:8001 \
  --user "$(id -u):$(id -g)" -v "$PWD/data:/data" \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  --env-file .env -e POSTGRES_USER= -e POSTGRES_PASSWORD= -e GRAFANA_PASSWORD= -e DATA_DIR=/data \
  -e POSTGRES_HOST=postgres -e POSTGRES_PORT=5432 \
  -e VALKEY_HOST=valkey -e VALKEY_PORT=6379 -e QDRANT_URL=http://qdrant:6333 \
  artlens-api:local
```

| Part | Why |
|---|---|
| `--network artlens_default` and the `_HOST`, `_PORT` and `_URL` values | The container reaches the databases inside Docker's network, not through this machine's ports |
| `-p 127.0.0.1:8001:8001` | Only this machine can reach the API; a proxy with HTTPS goes in front |
| `--user` | The container writes to `data` (its log and gallery uploads) as you |
| Empty `POSTGRES_USER=`, `POSTGRES_PASSWORD=` and `GRAFANA_PASSWORD=` | The API never needs the database owner's account or Grafana, so the container does not get them |

**Behind a proxy**, also one on the same machine, add `-e FORWARDED_ALLOW_IPS=<address>` with the address the container sees for that proxy. Without it, all callers share one limit. A proxy on the same machine appears as the gateway of Docker's network:

```bash
docker network inspect artlens_default -f '{{(index .IPAM.Config 0).Gateway}}'
```

Never set it to `*`: callers could then pretend to be someone else.

## Is it working?

```bash
docker inspect -f '{{.State.Health.Status}}' artlens-api   # healthy
curl http://127.0.0.1:8001/status                          # {"status":"ok"}
```

It becomes `unhealthy` when the API stops answering or a database is down. `/health`, with the details, answers only inside the container.
