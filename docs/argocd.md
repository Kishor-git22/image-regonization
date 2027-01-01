# Deploy to the test cluster from main (#535)

[Argo CD](https://argo-cd.readthedocs.io/) runs in the [cluster on our own server](kubernetes.md) and keeps the test namespace the same as `main`. It **fetches** changes from this public repository, so GitHub has no login to the server. The live API is not part of this.

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "fontSize": "15px", "primaryColor": "#ffffff", "primaryTextColor": "#111111", "primaryBorderColor": "#111111", "lineColor": "#4b5563", "clusterBkg": "#ffffff", "clusterBorder": "#111111", "titleColor": "#111111", "edgeLabelBackground": "#ffffff"}}}%%
flowchart LR
    subgraph all["With Argo CD"]
        direction LR
        M["Merge to main"] --> C["CI: tests and scans"]
        C -->|"all green"| I["Image published, named after the commit"]
        I --> B["Branch deploy/test moves to that commit"]
        C -->|"red"| S["Nothing moves"]
        subgraph home["Our own server"]
            A["Argo CD"] -->|"chart and image of that commit"| T["Namespace artlens-test"]
            H["Manual change"] --> T
            A -->|"puts it back"| T
        end
        A -.->|"looks every 3 minutes"| B
    end
    classDef main fill:#111111,stroke:#111111,color:#ffffff
    classDef store fill:#ffffff,stroke:#111111,color:#111111
    class A,C main
    class M,I,B,S,T,H store
    style all fill:#ffffff,stroke:#111111
    style home fill:#f3f4f6,stroke:#6b7280
```

**How a version gets there**

- The branch `deploy/test` is only a pointer: CI only ever sets it to a commit of `main`, and only after it has published that commit's image. It has no commits of its own. Don't push to it by hand, except when it is stuck (below).
- Argo CD takes the chart from that commit and runs the image with the same commit, so the two always fit together.
- Every commit on `main` gets an image, so each one restarts the test API once, also when only a text changed.
- **If the job "7 · Mark for the test cluster" fails** with a message about workflows, GitHub did not let CI move the branch to a commit that changes a workflow file. The cluster keeps its version. The owner then moves the branch once, to a commit of `main` whose CI is green: `git push origin <commit>:refs/heads/deploy/test`.
- When CI ran on the Mac instead of GitHub's runners, no image is published, and the test cluster keeps the version it has.

**How it is kept safe**

- **No page to attack:** the Argo CD page is not in the cluster. `install.sh page` shows it on the server's own address (127.0.0.1) until you stop it.
- **Few rights:** Argo CD can change only the kinds of things the chart makes, and only in `artlens-test`, plus the one disk entry for the pictures. It can see the databases' disk entries, but not change them. It can't read the passwords there.
- **Small:** three parts, without the ones we don't use. Together they ask for 416 MB of memory and can't use more than 1.4 GB.
- **Fixed versions:** a checksum for each download, a digest for each image.

## Set it up

Once, on the **server**, in the repository folder, after steps 1 to 5 of [kubernetes.md](kubernetes.md). The branch `deploy/test` must exist; CI makes it at the first merge after this change.

```bash
bash infra/argocd/install.sh install
bash infra/argocd/install.sh status
```

After a few minutes, `status` must say `Synced` and `Healthy`. Run `install` again after a change in `infra/argocd`: Argo CD does not update itself. After a rollback, `install` stays on that version until `resume`.

From now on, don't use `helm` for this namespace: Argo CD would undo it. `infra/k3s/install.sh` refuses `artlens` and `remove` while Argo CD runs. Its `copy-data` and `check` work as before.

## The page

On the **server**:

```bash
bash infra/argocd/install.sh page
```

The command prints the `ssh -L` line for your own computer. The page has no login, so stop it with Ctrl+C when you are done.

## Go back to an earlier version

```bash
bash infra/argocd/install.sh status              # lists the last versions
bash infra/argocd/install.sh rollback <commit>   # goes there, and says how many seconds it took
bash infra/argocd/install.sh resume              # follows main again
```

- It refuses a commit that is not on `main` or has no published image.
- The running version keeps answering until the other one is ready. If that one never starts, nothing is lost.
- Until `resume`, new versions wait, and manual changes are still put back.
- It changes the program, not the data: tables that a newer version added stay.

| | Time |
|---|--:|
| Going back to the previous version | not measured yet |

## Check it on the server

1. **Manual changes are put back:** `kubectl -n artlens-test delete service artlens-api`. Within a minute, `kubectl -n artlens-test get service artlens-api` shows it again.
2. **A new version arrives:** after the next merge, `status` shows the new commit, a few minutes after CI is green.
3. **Going back:** run `rollback` with the previous commit, then `resume`, and write the time in the table above.
4. **Nothing is open:** with the page running, this must fail on another computer: `nc -z -w 3 <server> 8088`.

## Why this way

| Option | Why not |
|---|---|
| Argo CD follows `main` itself | It would deploy a commit before CI has finished |
| CI writes the version into a file on `main` | Needs a pull request for every merge |
| Argo CD Image Updater | One more program in the cluster, and the chart and the image could be from different commits |
| CI logs in to the server | The point of this issue is that it doesn't |

To remove Argo CD and leave ArtLens running: `bash infra/argocd/install.sh remove`. Then bring this folder to the commit that `remove` prints, or a newer one, and run `bash infra/k3s/install.sh artlens` once, so that Helm looks after it again. From an older folder it would install an older version.
