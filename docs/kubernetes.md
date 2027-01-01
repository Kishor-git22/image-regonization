# ArtLens on Kubernetes (#534)

ArtLens can run on [k3s](https://docs.k3s.io/), a small Kubernetes, on [our own server](own-server.md). It is a **test area next to the live API**: no visitor reaches it, and the live API and its databases stay as they are. Whether live moves there is decided after the load and failure tests (#536).

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "fontSize": "15px", "primaryColor": "#ffffff", "primaryTextColor": "#111111", "primaryBorderColor": "#111111", "lineColor": "#4b5563", "clusterBkg": "#ffffff", "clusterBorder": "#111111", "titleColor": "#111111", "edgeLabelBackground": "#ffffff"}}}%%
flowchart LR
    subgraph home["Our own server"]
        direction LR
        O["Owner"] -->|"kubectl port-forward"| A
        F["Pictures, keypoints and model"] -->|"read only"| A
        F --> L["API, run directly"]
        L --> LD[("Its databases")]
        LD -.->|"copied once, by hand"| cluster
        subgraph cluster["k3s, namespace artlens-test"]
            A["API, 1 to 2 copies"] --> P[("Postgres")]
            A --> Q[("Qdrant")]
            A --> K[("Valkey")]
            S["Setup job"] --> P
        end
    end
    classDef main fill:#111111,stroke:#111111,color:#ffffff
    classDef store fill:#ffffff,stroke:#111111,color:#111111
    class A,L main
    class O,F,S,LD,P,Q,K store
    style home fill:#ffffff,stroke:#111111
    style cluster fill:#f3f4f6,stroke:#6b7280
```

| Part | What it does |
|---|---|
| [`infra/helm/artlens`](../infra/helm/artlens) | The chart: the API, the databases, their disks, health checks, limits and network rules. Settings are in `values.yaml` |
| [`infra/k3s/install.sh`](../infra/k3s/install.sh) | Installs k3s and the chart on the server, copies the catalogue, checks everything, and removes it again |
| [`infra/k3s/firewall.nft`](../infra/k3s/firewall.nft) | Closes the cluster's ports to the network |

**How it is kept safe**

- **The control API** can't be reached from the internet or the home network: no router port is open, and the firewall closes its port before the cluster first starts.
- **Passwords** are made on the server and kept only in the cluster, encrypted on the disk. They are not in git, and they are not the live ones.
- **Network rules:** only the API reaches the databases, plus the setup job for Postgres. Nothing else in the namespace can talk, in or out.
- **No admin rights:** every part runs as a normal user, can't change its own files and has no login to the cluster. Kubernetes refuses anything else in this namespace.
- **The pictures** are mounted for reading only.

**How it stays up**

- Each part has three health checks: has it started, is it alive, and is it ready for work. A database that is down takes the API out of use but doesn't restart it.
- The API goes from one to two copies when scans need more CPU, and back when it is quiet. All copies write one activity log, a line at a time.
- The databases keep their data on the server's disk through a restart, an update and a removal of the chart.

## Install it

You need [our own server](own-server.md) running, with 6 GB of free memory and 15 GB of free disk. All commands run on the **server**, in the repository folder.

**1. The cluster** (k3s and Helm, from downloads with fixed checksums):

```bash
bash infra/k3s/install.sh cluster
```

**2. The image.** CI publishes one for every commit on `main`, once all checks are green. Skip this step for those. For a branch, build it on the server:

```bash
bash infra/k3s/install.sh build
```

**3. ArtLens.** It uses this folder's commit, or another one with `TAG=<full commit>` in front:

```bash
bash infra/k3s/install.sh artlens
```

**4. A copy of the live catalogue.** The live databases are only read; each search collection gets a snapshot, which is deleted right after the copy:

```bash
bash infra/k3s/install.sh copy-data
```

**5. Check it.** Every line must start with `ok`:

```bash
bash infra/k3s/install.sh check
```

Then, from **another computer** on the same network, the control API must not answer:

```bash
nc -z -w 3 <server> 6443 && echo "OPEN: stop here" || echo "closed"
```

## Real scans, compared with the live setup

On the **server**. First make a scan key in the live database and the same one in the copy, by making it before step 4, or by running step 4 again. Then:

```bash
export KUBECONFIG=~/.kube/artlens.yaml
kubectl -n artlens-test port-forward service/artlens-api 8002:8001 &
uv run python .github/scripts/compare_apis.py --first http://127.0.0.1:8001 --second http://127.0.0.1:8002
kill %1
```

It needs the key in `ARTLENS_API_KEY` and sends the same 70 photos to both, taking turns.

| | Live setup | Cluster |
|---|--:|--:|
| Matches | 64 | 64 |
| Median scan | 233 ms | 255 ms |
| Slowest 5% | 2,300 ms | 2,940 ms |

Measured on 1 January 2027 on our own server, with 6 cores and its data on a hard disk.

- **Scans are about 9% slower in the cluster,** and the slowest ones 28%. Only a few of the 70 photos are that slow, so the second number is rough.
- **One answer names another artwork.** The photo shows a pair of Japanese screens (`aic:127643`). One screen of that pair is also an artwork of its own (`aic:127644`). The live setup names the single screen, the cluster the pair. A scan stops at the first artwork it is sure about, so the likely cause is a slightly different order of the search results after the copy. The script ends with "A MATCH DIFFERS" because of it.
- **The API may use all 6 cores.** In an earlier run with a limit of 4, the median was 303 ms against 226 ms for the live setup, and Kubernetes had paused one copy in 274 of 1,987 time slices since its start. That is the likely reason, as the two runs also differ by chance.
- **The search database** was allowed 6 cores too in the run above. The chart keeps its limit of 2, because with 2 it was never paused in the earlier run.
- **The control API** did not answer from another computer on the home network, and no router port is open.

## Everyday use

```bash
export KUBECONFIG=~/.kube/artlens.yaml
kubectl -n artlens-test get pods                     # what runs
kubectl -n artlens-test logs deployment/artlens-api  # the API's log
helm -n artlens-test history artlens                 # the installed versions
helm -n artlens-test rollback artlens                # back to the one before
```

Once [Argo CD](argocd.md) runs this namespace, use its own `rollback` and not the last two lines.

**Remove it.** Both ask you to type a sentence first, and both leave the live API and the pictures alone:

```bash
bash infra/k3s/install.sh remove           # ArtLens and its copied data
bash infra/k3s/install.sh remove-cluster   # k3s itself
```

**Never run k3s's own `k3s-uninstall.sh`.** It deletes the cluster's folders while the real pictures may still be mounted in them. `remove-cluster` unmounts them first, and stops if it can't.

After a change to `infra/k3s/`, run `install.sh cluster` again. It restarts the cluster for a moment.

## Moving to a cloud cluster later

The chart uses only standard Kubernetes. Two things belong to our own server: the pictures come from a folder on its disk (`templates/storage.yaml`), and the disks use k3s's default storage. A cloud cluster needs a shared disk for the first and has its own default for the second.
