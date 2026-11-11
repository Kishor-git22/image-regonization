# CI helper scripts

Used by `.github/workflows/ci.yml` and `make ci`. Both are standard-library Python with their own tests (`test_*.py`), which CI runs as the "ci" target.

## `detect_changes.py`

Decides which test targets a pull request needs from its changed files.

```bash
git diff --name-only origin/main...HEAD | python3 .github/scripts/detect_changes.py
```

Rules, checked per file:

1. **Ignored** (no tests): Markdown, `docs/`, `.claude/`, Dependabot, deploy and release files.
2. **Security-sensitive** → run everything: auth, upload validation, rate limit, catalog, the DB role, downloads, migrations.
3. **Shared** → run everything: `pyproject.toml`, `uv.lock`, `infra/`, `Makefile`, `.env.example`, CI files.
4. **Modules:** `backend/` → `api`; `ai/` → `ai` and `api`.
5. **Anything else** → run everything, so an unknown path is never left untested.

**Adding a module:** add it to `MODULES` (and `DEPENDENTS` if other modules import it), add a "Test <name>" step in `ci.yml`, and add the name to `KNOWN_TARGETS` there. CI fails if a target has no step.

## `check_audit.py`

Reads `pip-audit`'s JSON report and fails on any vulnerability not on `.audit-allowlist.json`. A missing or broken report fails too.

**Allowing an advisory** (only when no fix exists yet), in `.audit-allowlist.json`:

```json
{
  "allowlist": {
    "GHSA-xxxx-xxxx-xxxx": { "added": "2026-11-11", "expires": "2026-12-01", "reason": "no fixed release yet" }
  }
}
```

An entry may last at most 30 days and must be renewed deliberately. The advisory can be listed by its id or any alias.
