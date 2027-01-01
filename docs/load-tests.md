# Load and failure tests for the cluster (#536)

How many scans can [ArtLens on Kubernetes](kubernetes.md) answer, what happens when a part of it dies, and should the live API move there? These tests run on [our own server](own-server.md), against the test namespace.

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "fontSize": "15px", "primaryColor": "#ffffff", "primaryTextColor": "#111111", "primaryBorderColor": "#111111", "lineColor": "#4b5563", "clusterBkg": "#ffffff", "clusterBorder": "#111111", "titleColor": "#111111", "edgeLabelBackground": "#ffffff"}}}%%
flowchart LR
    subgraph home["Our own server"]
        direction LR
        R["infra/load/run.sh"] -->|"starts"| K["k6 pods"]
        R -.->|"reads /status, stops if live is not well"| L["Live API"]
        subgraph ns["Namespace artlens-test"]
            K -->|"scans"| A["Test API, 1 to 2 copies"]
            A --> D[("Postgres, Qdrant, Valkey")]
        end
    end
    classDef main fill:#111111,stroke:#111111,color:#ffffff
    classDef store fill:#ffffff,stroke:#111111,color:#111111
    class A,L,K main
    class R,D store
    style home fill:#ffffff,stroke:#111111
    style ns fill:#f3f4f6,stroke:#6b7280
```

**Live is never loaded**

- The address of the test API is written in [`scan.js`](../infra/load/scan.js). There is no setting for it.
- Network rules let the k6 pods reach the test API and nothing else.
- The test stops by itself when a tenth of one step's scans have failed, when the live API is not well, or when the server has less than 1 GB of memory left.
- The live API shares the processor with the test, so its scans can still be slower for a while. Choose a quiet hour.

**The API's limits stay as they are.** It allows 60 scans a minute for each key and 300 for each address. Four k6 pods, each with its own address and six keys, can send up to 18 scans a second within those limits. The keys are made for one test, work only in the test namespace, are never shown, and are turned off at the end.

## Run the tests

All commands run on the **server**, in the repository folder, after every step of [kubernetes.md](kubernetes.md).

**1. Rising load**, about 15 minutes: a warm-up, and then 1, 2, 3, 4, 6, 8, 12 and 16 scans a second, 90 seconds each. It stops earlier when too many scans fail.

```bash
bash infra/load/run.sh load
```

**2. Deleted pods**, about 15 minutes. It sends one scan a second and deletes the API, Qdrant, Valkey and Postgres pods in turn. If one does not come back, it stops there.

```bash
bash infra/load/run.sh failures
```

**3. A restart of the server.** This also stops the live API for a few minutes. Count first, restart, sign in again, and count again:

```bash
bash infra/load/run.sh reboot-before
sudo reboot
bash infra/load/run.sh reboot-after
```

**4. The results**, as tables to copy into this page:

```bash
bash infra/load/run.sh report
```

They are also in `data/load-tests`, which git ignores. If a test was cut off, for example by a lost connection, run `bash infra/load/run.sh clean`. It removes the pods and turns the keys off.

## Results

The server has 6 cores, and its data is on a hard disk. Restarts of the databases take longer there than on an SSD. The API and Qdrant could each use all 6 cores. For Qdrant that was set by hand: the chart allows it 2.

### Rising load

Measured on 1 January 2027, commit 6ab8252.

| Scans a second | Sent | p50 | p95 | Errors | Matched |
|--:|--:|--:|--:|--:|--:|
| 2 (warm-up) | 184 of 180 | 1,031 ms | 2,846 ms | 0 | 93% |
| 1 | 92 of 90 | 771 ms | 2,097 ms | 0 | 96% |
| 2 | 183 of 180 | 1,094 ms | 3,188 ms | 0 | 93% |
| 3 | 272 of 270 | 1,729 ms | 5,290 ms | 0 | 93% |
| 4 | 247 of 360 | 4,938 ms | 12,863 ms | 36 (8x 0, 28x 503) | 94% |
| 6 to 16 | not reached | | | | |

**Slows down:** at 3 scans a second. No scan failed up to there. At 4, a tenth failed and the test stopped itself.

**Processor during the test:** 61% working, 1% waiting for the disk. So the disk does not look like the limit, and the processor most likely is. Both numbers are averages of the whole test, with its quiet steps.

- **Slows down** is the first step where the p95 is more than twice that of the first step after the warm-up, more than 1% of the scans fail, or fewer than 95% could be sent.
- **The warm-up** is there because the first scans are slow: the server still has to read the files from its hard disk, and the second copy of the API starts.
- **Errors** shows the HTTP status of each failed scan: 503 is a busy API or a database that is down, 429 is a limit, 0 is no answer within 15 seconds.

### Deleted pods

Measured on 1 January 2027, commit 6ab8252, at one scan a second.

| Deleted | New pod ready | Scans work again | Failed scans | Lost data |
|---|--:|--:|--:|---|
| api | 9 s | 8 s | 2 (2x 0) | none |
| qdrant | 18 s | 17 s | 15 (15x 500) | none |
| valkey | 6 s | never stopped | 0 | none |
| postgres | 7 s | 6 s | 6 (5x 500, 1x 503) | none |

**Scans work again** is the time of the last failed scan, once scans have gone well for 70 seconds after the new pod was ready. The wait is needed because the API notices a missing database only after up to a minute.

### Server restart

Measured on 1 January 2027, commit 6ab8252.

| After the server started | |
|---|--:|
| valkey ready | 129 s |
| postgres ready | 139 s |
| qdrant ready | 197 s |
| api ready | 212 s |
| For comparison: the live API's service started | 51 s |
| Scans work | yes |
| Lost data | none |

**Lost data** compares the rows in each Postgres table, the points in each Qdrant collection and the picture fingerprints in Valkey, before and after. It counts them and does not compare what is in them. Pods are deleted the normal way, with time to save; a power cut is not tested.

## Should live move to Kubernetes?

**Decision of the owner, 1 January 2027: live stays as it is.** Everything came back by itself and no data was lost, but the tests did not show enough room for a busy day. Live moves only if all six points are true.

| Question | Needed to move | Measured | |
|---|---|---|---|
| Is any data lost? | None, in every test | None, after each deleted part and after the restart | yes |
| Does each part come back by itself? | Yes, and scans work again within 60 seconds | Within 17 seconds | yes |
| Does everything come back after a restart? | Yes, without help, within 5 minutes | 212 seconds | yes |
| Is a scan as fast as on live? | The median is at most 20% slower, in the comparison in [kubernetes.md](kubernetes.md#real-scans-compared-with-the-live-setup) | 9% slower | yes |
| Is there room for a busy day? | It slows down above 3 scans a second, or later than live does today | It slows down at 3. Live was not measured, because these tests never load it | **not shown** |
| Did live stay well during the tests? | Yes, no test stopped because of it | No test stopped because of it | yes |

- **What the cluster adds on this server is small.** It restarts a broken part, which systemd and Docker also do for live. Its second copy of the API shares the same processor.
- **What would change the answer:** a server with more or faster cores, a second server, or faster scans. Then run these tests again.

One server stays one server: Kubernetes restarts a broken part, but does not help when the whole machine is off.
