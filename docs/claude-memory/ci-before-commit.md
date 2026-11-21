---
name: ci-before-commit
description: "Before handing over any commit/push commands, run every CI check locally the way CI runs it, and confirm each exit code."
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-12T10:30:18.401Z
---

Before giving the user commit, push or PR commands, run **all** CI checks locally exactly as `.github/workflows/ci.yml` runs them, and confirm every step's **exit code is 0**. Not just the summary line.

**Why:** on PR #4 (chore/ci-staged-pipeline) CI failed in "4 · Tests" because each per-module pytest step applied the global 90% `fail_under` to a partial run (api 28.5%, ai 73.8%). The same commands were run locally first, but only `| tail -1` was read, which showed "46 passed" and hid the coverage failure and non-zero exit. The user then made this a rule (2026-11-11): "test all the CI checks finally before committing the code".

**How to apply:**
- Reproduce CI's conditions, not the dev machine's: per-module test steps with their own `COVERAGE_FILE`, the merged coverage gate, and **no local data** (point `DATA_DIR` and `ARTLENS_DATA_DIR` at an empty temp dir), since CI has no indexed images and skips data-dependent tests.
- Run every stage: lint/format, `uv sync --locked`, audit + allow-list checker, bandit, Semgrep, each test step, merged coverage. Check `$?` / `${pipestatus[1]}` for each, never only the tail of the output.
- Only then hand over the commit commands, and state which checks ran and passed.
- Known gap (2026-11-12, PR #44): `make ci` empties the data dir but still uses the local Postgres, which has ~10k artworks; CI's is empty. Code that only runs on an empty catalog went uncovered and CI's merged coverage hit 89% while local said 90%. Until `make ci` uses an empty database, keep a margin above 90% and check the CI coverage artifact (`gh run download <id> -n coverage-parts`).
- If a local check can't match CI (e.g. Gitleaks on PR commits), say so explicitly.

Related: [[branch-per-issue]], [[pr-description-format]]
