---
name: branch-per-issue
description: "Every new issue or piece of work gets its own git branch off the latest main, before any file changes."
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-10T11:41:57.632Z
---

Create a new branch for every new issue, before changing any file. Never work directly on `main`.

**Why:** the user asked for this explicitly ("create new branch for every new issue") after the first PR (#1, CI/CD) was raised from a branch. Each issue then becomes its own reviewable PR into `main`.

**How to apply:**
- Branch from the latest remote main without merging: `git fetch origin` then `git switch --no-track -c <type>/<short-name> origin/main`. `--no-track` matters: without it the branch tracks origin/main, so a plain `git push` would aim at main. The user's first push sets the right upstream with `git push -u origin <branch>`.
- Names use a type prefix: `feat/`, `fix/`, `chore/`, `docs/`, `test/`. Example: `chore/ci-lint-format`, `feat/tile-vectors`.
- Creating the branch is allowed; committing, pushing and opening the PR stay with the user (their CLAUDE.md Git Safety rule). Hand them the commit, push and `gh pr create` commands, with a PR body written to the scratchpad.
- One issue per branch. If a fix for a different problem turns up mid-work, propose it as its own branch rather than folding it in.
- Related: [[pr-description-format]]
