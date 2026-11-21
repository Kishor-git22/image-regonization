---
name: pr-description-format
description: "The user's required PR body template (and PR title / commit subject format); always without DEV-XXXX ids or Linear ticket links/names."
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-11T10:45:08.117Z
---

Every PR description must follow the user's template below, given 2026-11-11, with one standing change the user confirmed the same day: **always leave out DEV-XXXX ids and Linear ticket links and names**. No **Ticket:** line, no `[DEV-XXXX]` prefix, no linear.app URLs, never "not linked".

**Title / commit subject:** `<Short summary of the change>`, plus a `[Staging]` suffix only when the PR targets a staging branch (here it targets `main`, so no suffix). Never a `[DEV-XXXX]` prefix. Commit subject uses the same summary; commit body is a few short bullets.

**Why:** the user asked for it explicitly ("keep it in the rules that this is how my commit and pull request template should look like"). They use the same template across their other repositories.

**How to apply:**
- Write the PR body to the scratchpad in exactly this structure and order; give the user `gh pr create --body-file` (they create PRs themselves).
- **Every PR must carry all six (user rule, 2026-11-11):** (1) the template body; (2) labels via `--label` (type + area + `status: ready for review`); (3) project via `--project "ArtLens Roadmap"` (project #4, owner Kishor-git22), then set its Status to "In review"; (4) `--milestone` for the plan week; (5) release-ready title with a conventional prefix (`feat:`, `fix:`, `docs:`, `chore:`, `ci:`, `perf:`) because PRs are squash-merged and the title becomes the commit release-please reads; (6) Development link: `Closes #N` for the issue it resolves, placed right after the Branch line. If no issue exists for the work, create one first (with labels, milestone, project) so the link exists. When work starts on an issue, move its project Status to "In progress". `gh pr create --project` leaves the board fields empty, so after the user opens a PR, set the PR's Status to "In review" and Track to "Main" (or "ArtLens-1" for model work) with `gh project item-edit`, and move its issue to "In review" too.
- Always include labels in the `gh pr create` command (`--label`): one type label (feature, bug, improvement, security, documentation, ci, refactor, test, dependencies…), the matching `area: …` label(s) (matcher, api, app, ingest, data, infra, eval, artlens-1), and `status: ready for review`. The repo's 35 labels exist; labels are never applied automatically.
- Delete every section marked "Only if" that doesn't apply. Keep the HTML comments out of the final body.
- Security Checklist: tick only what is actually true for this change; for items that don't apply, leave unticked and append "— N/A (<reason>)". Never tick on assumption.
- Tests Added / Updated and Manual Verification must contain real executed results, never planned ones.
- Visual Documentation only with real screenshots/videos at 1920×1080; never mock-ups.

Template (Ticket line removed per the rule above):

```
**Product:** <repo> (<product>)
**Implementation Type:** <Frontend | Backend | UI/UX only | Flow / business logic | Full stack>
**Branch:** <branch> → <staging | main>

**<Bug | Feature | Improvement | Ad-hoc request | Security | Hotfix>**
<Problem or request in 2–3 lines. For bugs, the root cause.>

**Before Implementation**
- <How it worked / looked before>
- <Limitation or bug>

**Changes & Fixes**
- <What changed>

**After Implementation & Benefits**
- <New behaviour>
- <Why it's better>

[Only if UI changed] **Visual Documentation** (1920 × 1080) — table: <Screen / state> | Before | After; then **Videos (full flow)** Before / After links
[Only if a flow or business logic changed] **Flow: Before** / **Flow: After** — mermaid flowcharts
[Only if backend / API behaviour changed] **Sequence: <what happens>** — mermaid sequenceDiagram incl. auth + success/failure branches
[Only if API contract changed] **API Changes** — table: Method | Endpoint | Change (New/Modified/Removed) | Breaking
[Only if the database changed] **Database Changes** — Migration file + Reversible; schema/index/constraint changes; data backfill
[Only if configuration or infrastructure changed] **Configuration & Infrastructure** — new env vars (in .env.example, no secrets); cache, Docker, jobs, third-party

**Security Impact**  (if none, write only: Risk: none)
- **Risk:** <none | low | medium | high>
- **OWASP references applied:** <ASVS, MASVS/MASTG, Proactive Controls, Cheat Sheets, Top 10 lists, SAMM, Threat Modeling>
- **Attack surface change:** <… or "none">
- **Controls applied:** <…>
- **Residual risk / follow-up:** <… or "none">

**Security Checklist**
*Input & data*
- [ ] All external input (user, API, file, header, env, third-party) treated as untrusted
- [ ] Input validated and sanitized at the boundary (allow-list, type, length, range)
- [ ] Output encoded for its context (HTML, URL, JS) — no unsafe HTML rendering
- [ ] Parameterized queries / safe APIs only — no string-built queries or shell commands
*Access control*
- [ ] Authentication enforced on every new or changed endpoint
- [ ] Authorization checked at object level and function level (owner / role)
- [ ] Least privilege and deny by default
*Secrets & sensitive data*
- [ ] No hard-coded secrets, tokens, keys or credentials
- [ ] No credentials, tokens or PII in logs, errors or URLs
- [ ] Sensitive data stored only where needed, and cleared when no longer needed
*No regressions*
- [ ] No existing validation, auth, escaping, sanitization, rate limiting or security headers removed or loosened
- [ ] Cryptography, TLS, CORS and CSP not weakened
- [ ] No security linters, scanners or tests disabled, skipped or suppressed
*Dependencies (if changed)*
- [ ] Existing dependency reused where possible
- [ ] New or upgraded packages checked for known CVEs and maintenance status
*Testing*
- [ ] Authorized and unauthorized scenarios tested
- [ ] Negative and boundary cases tested (invalid, empty, oversized, wrong type)
*Reporting*
- [ ] Existing weak patterns found while working are reported, not silently fixed
- [ ] Where OWASP guidance and project convention conflict, the more secure option was used and the conflict flagged

[Only if tests were added or updated] **Tests Added / Updated**
- `<test file>`: <what each new case checks>
- **Results:** <suites run and actual pass/fail counts>; Lint <result>; Format <result>

**Manual Verification**
1. <step>
- Verified on: <environment>

**Deployment & Rollback**
- Deployment order: <…>
- Feature flag: <name | N/A>
- Rollback plan: <…>

**Out of Scope / Known Limitations**
- <…>

**Reviewer Notes**
- <…>
```

Related: [[branch-per-issue]], [[corrected-plan]]
