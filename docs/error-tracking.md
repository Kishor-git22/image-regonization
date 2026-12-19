# Error tracking (GlitchTip, free)

Errors from the API, the website and, later, the phone app can go to [GlitchTip](https://glitchtip.com) (#328), so a crash is seen without reading logs or waiting for someone to report it. Each part is **off until its DSN is set**, and the DSN is always entered by the owner, never in git or chat.

| Part | Issue | Switch | Where it is set | Limit |
|---|---|---|---|---|
| API (FastAPI) | #386 | `GLITCHTIP_DSN` | `.env` on the box, then restart the API | 30 a day, shared by `API_WORKERS` |
| Website (scanner, dashboard, team pages) | #387 | `GLITCHTIP_DSN_WEBSITE` | Vercel → Project → Environment Variables, then redeploy | 10 a day and 3 per page load, per browser |
| Phone app (Expo) | #388 | not built yet | — | — |

The free plan allows **1,000 events a month** across all projects. These limits keep the total well under it: about 900 a month from the API at most, and the website's limits apply per browser.

## Before setting any DSN: privacy (#328)

GlitchTip stores these events outside our machines. Read and accept GlitchTip's terms and its data processing agreement (DPA) for the hosted service first; the "never sent" lists below are everything it can receive. Until that decision is made, leave every DSN empty: nothing is sent. Self-hosting GlitchTip is the alternative if the DPA is not acceptable.

## API (#386)

1. In GlitchTip, create a **Python** project and copy its DSN.
2. On the box, add `GLITCHTIP_DSN=…` to `.env` yourself. If uvicorn runs more than one worker, also set `API_WORKERS`. Restart the API. Only `https://` DSNs are accepted; a wrong one stops the API at start-up, and the message never shows the value.
3. Send one test error: `uv run python -m artlens_api.errors --test`.

- **Sent:** unhandled exceptions only (not logged errors, not expected 5xx answers such as a 503 while Valkey is down). Each event holds the error type and redacted message, the stack trace's file, function and line (no source lines), the request's method and path, and the `Content-Type`, `Content-Length`, `Accept` and `User-Agent` headers.
- **Never sent:** API, team or health keys, any other header, cookies, query strings, request bodies or photos, IP addresses, user details, local variables, tags, breadcrumbs, traces or sessions.
- **Repeats:** the same error (type, file, function) goes out at most once an hour; the next one carries `repeats_dropped`. Repeats don't count toward the 30 a day.
- **Off:** empty `GLITCHTIP_DSN` and restart.

Details: [backend/README.md](../backend/README.md#error-tracking-glitchtip-free).

## Website (#387)

The website uses a small built-in reporter, `website/errors.js`, not `@sentry/browser`. The owner chose this on 19 Dec 2026: no third-party script, `script-src` stays `'self'`, and there is no new package to check for vulnerabilities. It sends standard Sentry-format events, which GlitchTip accepts.

1. In GlitchTip, create a **JavaScript** project and copy its DSN.
2. In Vercel, add `GLITCHTIP_DSN_WEBSITE` yourself, then redeploy. The build (`website/scripts/glitchtip-config.mjs`) writes it to `/glitchtip.json`. Only `https://<key>@app.glitchtip.com/<project>` is accepted; a wrong value fails the build without printing it.
3. Send one test error: open the site, then in the browser console run `setTimeout(() => { throw new Error('ArtLens website test') })`.

- **Sent:** uncaught errors and unhandled promise rejections. Each event holds the error type, the redacted message, each stack frame's file, function, line and column, the page path, and a `fingerprint` (type, file, function) so GlitchTip groups repeats into one issue.
- **Never sent:** the query string or `#` part of the URL, headers, cookies, `localStorage` (the team key), user details or IP addresses. URL credentials, query strings, email addresses, tokens of 20+ characters (keys, JWTs) and IP addresses in messages are replaced with `[redacted]`.
- **Repeats and limits:** the same error at most once an hour, at most 3 per page load, and at most 10 a day per browser. Several tabs open at once can together go slightly over. The reporter never reports its own failures.
- **CSP:** `https://app.glitchtip.com` is allowed in `connect-src` only.
- **Public DSN:** a browser DSN is public by design; it can only send events. Someone could send fake events and use up the quota; GlitchTip's own per-project rate limit applies.
- **Off:** delete the variable and redeploy.

## Phone app (#388)

Not built yet. This page will cover it when #388 is done.

## One-time check with the real DSN (owner)

The automated tests use a stubbed GlitchTip endpoint, so do this once per part after setting its DSN:

1. Send the test error (step 3 above). It should appear in the GlitchTip project within a minute.
2. Open the event and confirm it holds none of the "never sent" items: no keys, no IPs, no query strings, and no cookies.
3. Send the same test error again after an hour, from the website after a reload: GlitchTip should show it as **one issue with 2 events**, not two issues.
4. If any of these fails, empty the DSN (that turns it off) and open an issue.
