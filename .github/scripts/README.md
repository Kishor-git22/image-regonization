# CI helper scripts

Used by `.github/workflows/ci.yml` and `make ci`. Both are standard-library Python with their own tests (`test_*.py`), which CI runs as the "ci" target.

## `detect_changes.py`

Decides which test targets a pull request needs from its changed files.

```bash
git diff --name-only origin/main...HEAD | python3 .github/scripts/detect_changes.py
```

Rules, checked per file:

1. **Ignored** (no tests): Markdown, `docs/`, Dependabot, deploy and release files.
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

## `network_timing.py`

Times real scans over a throttled connection, the way a visitor on weak gallery signal sees them. Not run by CI: it needs the API running with the catalog.

```bash
uv run python .github/scripts/network_timing.py --api http://<mac>.local:8000 --photos 10 --record
```

- A local proxy limits upload and download speed and adds delay. Profiles: **2G / EDGE** 150/100 kbit/s and 500 ms, **3G** 1,000/500 kbit/s and 200 ms, **4G** 10,000/5,000 kbit/s and 60 ms.
- Photos are catalog images prepared like the app prepares a photo: 768 px, JPEG quality 60. `--grain 20` adds dim-gallery sensor grain, which makes the upload bigger.
- Each scan is timed, and so is the small result image the app then loads. A failed scan is counted, not hidden.
- `--record` adds the results to `docs/kpi/network.csv`, which the KPI report shows under "Weak networks". The targets come from the master plan: 2G under 12 s, 3G under 4 s.

Unlike the scripts above, it needs the project's packages (OpenCV and httpx), so run it with `uv run`.

## `compare_apis.py`

Sends the same 70 generated photos to two running APIs, such as the API run directly and its container on one server, and compares the answers and the scan times (#531). Not run by CI: it needs both APIs and the catalogue. The steps are in [docs/own-server.md](../../docs/own-server.md#the-container-later).

It lists every answer that differs, and ends with an error if a match differs or a scan fails. The two APIs take turns going first, and it waits between photos to stay under the scan limit.

## `error_issues.py`

Turns every unresolved GlitchTip error into a GitHub issue with its times and a fix-by time, and marks it resolved when the issue closes. Run every hour by `.github/workflows/error-issues.yml`; rules, limits and setup are in [docs/error-tracking.md](../../docs/error-tracking.md).

Run by hand with `check_fields` set to `app` or `website`, it only checks that the part's newest test error holds nothing but the allowed fields. The list is in `report_fields.py`: change it together with the "Sent" lists in the same document.
