# CI/CD

## Before every commit

```bash
make ci      # reproduces the CI workflow locally, under CI's conditions; needs `make up` and Docker
```

Other targets: `make format`, `make lint`, `make test`, `make test-all`, `make coverage`, `make security`, `make sast`, `make secrets`, `make help` for the full list.

## CI: `.github/workflows/ci.yml`

Runs on every pull request and every push to `main`, as a chain. Each stage starts only when the previous one passed.

```
1 · Detect changes ─► 2 · Lint & format ─► 3 · Security ─► 4 · Tests ─► 5 · Coverage ─► CI status
```

| Stage | What it does |
|---|---|
| 1 · Detect changes | Picks what to test from the files a PR changed. `backend/` → api; `ai/` → ai and api (the API imports it); security-sensitive, shared or unknown files → everything; docs and release files → no tests. Pushes to `main` test everything. Rules: [`.github/scripts`](../.github/scripts/README.md) |
| 2 · Lint & format | `uv sync --locked` (a stale lockfile fails), `ruff format --check`, `ruff check` |
| 3 · Security | `pip-audit` against `.audit-allowlist.json` (fails closed); `bandit`; Gitleaks on the PR's commits; Semgrep with Python, secrets and OWASP Top 10 rules |
| 4 · Tests | Starts the data services, then "Test api", "Test ai", "Test ci". Every step runs even if one failed |
| 4 · Container image | When the API or the matcher changed: builds the image, tests it, and scans it with Trivy (fails on high and critical findings that have a fix). On `main`, the same image is then published as `ghcr.io/kishor-git22/artlens-api:<commit>` ([container.md](container.md)) |
| 5 · Coverage | Merges the api and ai tests' coverage; skipped when neither ran. Full runs fail below 90% (`fail_under` in `pyproject.toml`) |
| CI status | One summary check for the whole chain |
| 7 · Mark for the test cluster | On `main` only, after the image is published: moves the branch `deploy/test` to that commit. Argo CD runs it in the test cluster ([argocd.md](argocd.md)) |

Actions are pinned to commit SHAs, Gitleaks is checksum-verified, Semgrep and Trivy are pinned by image digest, the token is read-only (only the job that publishes the image may write packages, and only the job that moves `deploy/test` may write to the repository), and CI generates its own throwaway secrets. Nothing fails silently.

Branch protection (requiring CI status before merge) isn't available for private repositories on GitHub's free plan.

## Dependabot: `.github/dependabot.yml`

Weekly on Monday: grouped patch and minor updates for Python dependencies and GitHub Actions. Security updates arrive at once. The container image gets new builds of its Python version, but no newer Python (see [container.md](container.md)). It only opens PRs; it never merges.

## Releases: `.github/workflows/release.yml`

1. Every merge to `main` updates one open pull request, **"chore: release x.y.z"**, with the next version and a `CHANGELOG.md` built from commit messages.
2. Merging that pull request creates the `vX.Y.Z` tag and the GitHub Release, then attaches the `artlens_api` and `artlens_ai` packages (wheels and source archives).

Commit messages decide the version: `feat:` → new minor version, `fix:` → patch, `feat!:` or a `BREAKING CHANGE:` footer → major. Changelog sections: Features, Bug Fixes, Performance, Documentation, Maintenance (`chore:`, `ci:`).

The version is stamped into the packages at build time, so `pyproject.toml` and `uv.lock` never change on a release. The release pull request is opened by the repo's ArtLens Bot app, so CI and Claude's review run on it by themselves.

## Mobile app job

When `mobile/` changes, and on every full run, the "4 · Mobile app" job runs `npm ci`, ESLint, the TypeScript check, Jest with a 90% line-coverage threshold, and `npm audit --omit=dev --audit-level=high`. It needs only Node, so it runs alongside the Python tests and doesn't wait on the data services. `make mobile` runs the same steps locally.

## KPI report: `.github/workflows/kpi.yml`

After every real merge to `main` (not after merging a KPI or release pull request, #397), and when run by hand, rebuilds [docs/kpi/](kpi/README.md) and the KPI block in the main README from GitHub (pull requests, CI runs, issues, milestones, releases) and the repository (tests, endpoints), then commits the result to `main`.

- What it shows: [docs/kpi/settings.toml](kpi/settings.toml). Periods, history, headline figures, sections and targets; an unknown name fails the job.
- Recognition figures: run `eval --kpi "What changed"` locally and merge the new row in `docs/kpi/recognition.csv`. CI has no image index to measure.
- A one-off range: Actions → KPI report → Run workflow, with a period and dates. That report goes to the run summary, not to `main`.
- Its commit uses the default token, so it starts no other workflow.

## Deploy: `.github/workflows/deploy.yml`

Runs on a self-hosted runner on the server Mac, labelled `artlens-mac`. Installs dependencies, applies migrations, runs the tests against the live services, restarts the API, checks `/health`, and rolls back to the previous commit if the check fails.

It is **manual** for now: start it from the Actions tab with "Run workflow". Automatic deploys on merge return once the runner and the launchd service exist.

## Pull requests

One branch per change: `feat/…`, `fix/…`, `chore/…`, `docs/…`. Labels for type, area, priority and status are set up on the repository.

### Diagrams

A picture shows a change faster than text. GitHub draws [Mermaid](https://mermaid.js.org/) itself, so there is nothing to install; try one out at [mermaid.live](https://mermaid.live).

- **Every pull request** has **Flow: Before** and **Flow: After**, each with a small diagram of any type. If no flow changes, write one line instead: `**Flow:** No change: <reason>`. The **Flow diagrams** check (`.github/workflows/pr-flow.yml`) looks for one or the other. Bot pull requests are left alone.
- **Issues and documents** use one wherever it explains steps, a bug's cause or connected parts better than text.
- **Pick the type that fits.** These five cover most of ArtLens:

| To show | Mermaid type | Example |
|---|---|---|
| Steps and decisions, before and after | `flowchart` | The picture below |
| Who talks to whom, in order | `sequenceDiagram` | [One scan](architecture.md#scan) |
| Database tables and their links | `erDiagram` | [Data model](architecture.md#data-model) |
| The stages something goes through | `stateDiagram-v2` | [An error's issue](error-tracking.md#every-error-becomes-a-github-issue-with-a-fix-by-time) |
| Servers and services and how they connect | `flowchart` with `subgraph` | [The test cluster](kubernetes.md) |

- Any other type is fine where it fits better: `classDiagram` for code, `gantt` or `timeline` for a plan, `mindmap` for ideas, `gitGraph` for branches, `xychart-beta` or `pie` for a few numbers. mermaid.live lists them all under **Sample Diagrams**. GitHub can run an older Mermaid than mermaid.live, so look at the **Preview** tab before you save.
- Keep it to about 8 boxes, in plain words. Put a label with a comma, a bracket or another sign in quotes: `A["Our server, at home"]`. Never put a key, a private address or a visitor's data in one.

**The ArtLens look.** Diagrams use the website's black, white and grey, not Mermaid's blue and purple. Start with one of these lines; the PR and issue templates already have the first.

For a `flowchart`, and most other types:

```text
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "fontSize": "15px", "primaryColor": "#ffffff", "primaryTextColor": "#111111", "primaryBorderColor": "#111111", "lineColor": "#4b5563", "clusterBkg": "#ffffff", "clusterBorder": "#111111", "titleColor": "#111111", "edgeLabelBackground": "#ffffff"}}}%%
```

For a `sequenceDiagram`, with all participants between `box rgb(255, 255, 255)` and `end`:

```text
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "actorBkg": "#111111", "actorBorder": "#111111", "actorTextColor": "#ffffff", "actorLineColor": "#9ca3af", "signalColor": "#111111", "signalTextColor": "#111111", "textColor": "#111111"}}}%%
```

- In a `flowchart` with groups, the running parts are black and the databases white. Put everything in one white `subgraph`, or the text outside the boxes is hard to read in GitHub's dark mode. [kubernetes.md](kubernetes.md) has an example to copy.
- Don't use `architecture-beta`: its icons stay blue.

What happens to a pull request:

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Figtree, Helvetica, Arial", "fontSize": "15px", "primaryColor": "#ffffff", "primaryTextColor": "#111111", "primaryBorderColor": "#111111", "lineColor": "#4b5563", "clusterBkg": "#ffffff", "clusterBorder": "#111111", "titleColor": "#111111", "edgeLabelBackground": "#ffffff"}}}%%
flowchart LR
    A[Pull request] --> B[CI, security scans and SonarCloud]
    A --> C["Description checks:<br>who can see it, flow diagrams"]
    A --> D[Claude's review]
    B -->|passed| F[Merge]
    D -->|approved| F
    D -->|finding| E[Fix and push] --> A
```
