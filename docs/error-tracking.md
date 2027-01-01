# Error tracking (GlitchTip, free)

Errors from the API, the website and the phone app can go to [GlitchTip](https://glitchtip.com) (#328), so a crash is seen without reading logs or waiting for someone to report it. Each part is **off until its DSN is set**, and the DSN is always entered by the owner, never in git or chat.

| Part | Issue | Switch | Where it is set | Limit |
|---|---|---|---|---|
| API (FastAPI) | #386 | `GLITCHTIP_DSN` | `.env` on the box, then restart the API | 30 a day, shared by `API_WORKERS` |
| Website (scanner, dashboard, team pages) | #387 | `GLITCHTIP_DSN_WEBSITE` | Vercel → Project → Environment Variables, then redeploy | 10 a day and 3 per page load, per browser |
| Phone app (Expo) | #388 | `EXPO_PUBLIC_GLITCHTIP_DSN` | `mobile/.env` when the app is built, then a new APK / IPA | 3 a day per phone |

The free plan allows **1,000 events a month** across all projects. Budget: the API at most about 900 a month, leaving about 100 for the website and the app. The limits per browser and per phone do not guarantee that: many visitors with errors at the same time could still use up the 1,000 events. GlitchTip then starts dropping events, the API's too: about 10% at first, and all of them at twice the limit ([its pricing page](https://glitchtip.com/pricing), checked 31 Dec 2026). A monthly limit per project can't be set: in GlitchTip's source code, rate limiting for project keys is "not implemented".

## Before setting any DSN: privacy (#328)

GlitchTip stores these events outside our machines. Read its terms and its [data processing agreement](https://glitchtip.com/legal/data-processing-agreement) (DPA) first. The DPA is part of the terms and applies automatically: no signature or separate acceptance is needed. The "Sent" lists below are everything our reports hold. With a DSN empty, nothing is sent from that part. Self-hosting GlitchTip is the alternative if the DPA is not acceptable.

GlitchTip also sees the internet address each report comes from. IP scrubbing is on by default for new projects, and its settings pages have no switch for it, so there is nothing to turn on. It adds the address to the event with the end set to zero, such as `203.0.113.0` (read in its source code, 31 Dec 2026). Its own server logs can hold addresses for 90 days ([its privacy policy](https://glitchtip.com/legal/privacy)).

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
- **Public DSN:** a browser DSN is public by design; it can only send events. Someone could send fake events and use up the quota, and GlitchTip has no monthly limit per project to stop that.
- **Off:** delete the variable and redeploy.

## Phone app (#388)

The app uses `@sentry/react-native` (8.28, the version Expo SDK 58 supports; checked for known vulnerabilities). It runs in **JS-only mode** (`enableNative: false`): the native SDK's crash events would skip the scrubber and the limits below, so **native crashes (in iOS/Android code, such as the camera module) are not reported**; JS errors are. Turning native reporting on needs a native-side filter first. Tracked in #404. The package still adds a native module, so setting it up needs new Android and iPhone builds.

1. In GlitchTip, create a **React Native** project and copy its DSN.
2. Put it in `mobile/.env` yourself as `EXPO_PUBLIC_GLITCHTIP_DSN=…` (not a secret, but kept out of git and set per build). **Set it only for a development build first**, and send the test error in step 3. A build that is given out has to wait until [the checklist](store-privacy.md#before-a-build-that-is-given-out-sends-error-reports) is done (#405). The build script asks for this: with a DSN set, `make android-apk` refuses to build unless `ARTLENS_PRIVACY_READY=1` is set for the build. Only `https://<key>@app.glitchtip.com/<project>` is accepted; anything else leaves error tracking off. The build script sets `SENTRY_DISABLE_AUTO_UPLOAD=true`, so no source maps or debug files are uploaded and no Sentry token is needed.
3. Send one test error: in a development build, run `throw new Error('ArtLens app test')` from a button or the debugger. Then do the [one-time check](#one-time-check-with-the-real-dsn-owner).

- **Sent:** crashes and unhandled JS errors and rejections. Each JS event holds the error type and redacted message, each stack frame's file name (no folders or query), function, line and column, the phone's model, its system's name and version, the app version, and a `fingerprint` (type, file, function) so repeats group into one issue.
- **Never sent:** the API key, team key, install id, user details, IP addresses in the payload (`sendDefaultPii` off; GlitchTip still sees the phone's connection IP and [adds it shortened](#before-setting-any-dsn-privacy-328)), transactions or logs (their hooks drop them; spans never start with tracing at 0), headers, URL query strings, request bodies or photos, breadcrumbs, screenshots, the view hierarchy, local variables, source lines, tags, the device name, timezone or locale. URL credentials, query strings, email addresses, tokens of 20+ characters, `name=value` pairs and IP addresses in messages are replaced with `[redacted]`. Messages are filtered by pattern, not allowlist: free text such as a name inside an error message is not caught, so never put personal data in error messages.
- **Repeats and limits:** the same error at most once an hour, and at most 3 a day per phone. The counts are kept in the phone's secure store; broken or changed counts start a fresh day. The hook never reports its own failures.
- **No limit for all phones together:** many phones with errors at once could use up the free plan's 1,000 events a month, which the API and the website share. GlitchTip has no monthly limit per project, so it would then start dropping the API's events too. Its API can drop a share of one project's events, or all of them (the project's event throttle rate, 0 to 100; read in its source code on 31 Dec 2026, not tried). That would stop the app's reports without a new build.
- **Known limits:** release builds have no uploaded source maps, so release stack frames point at the bundled file and are hard to read. The daily counts live in the Keychain on iPhone, so they survive a reinstall. The grouping key is type, file and function, so in release builds two errors of one type from unnamed functions can merge into one issue and share the hourly limit.
- **The visitor's switch (#405):** Settings says what a report holds, who gets it and what is never sent, with **Send error reports** to turn it off. It is on until the visitor turns it off, and hidden in a build without a DSN. The choice is read before the reporter starts, so with it off nothing is sent, not even an error during start-up. Turning it off works at once: an error waiting to be sent is dropped. If the choice can't be read, nothing is sent. On Android the choice is not part of the phone's backup, so on a new phone reports are on again.
- **Off for everyone:** empty `EXPO_PUBLIC_GLITCHTIP_DSN` and build the apps again. Apps already installed keep their built-in DSN until updated.

## One-time check with the real DSN (owner)

The automated tests use a stubbed GlitchTip endpoint, so do this once per part with its real DSN. For the phone app, do it in a development build, before any build with a DSN is given out, and again when a report gets a new field.

1. Send the test error (step 3 of its part above). It should appear in the GlitchTip project within a minute. The hourly workflow below marks test errors as resolved, so look among the resolved ones if it is gone.
2. For the phone app and the website, let GitHub compare the fields, right after sending the test error: Actions → Error issues → Run workflow, and choose the part under `check_fields`. Or run `gh workflow run error-issues.yml -R Kishor-git22/image-regonization -f check_fields=app` (or `website`). The run's log and summary say one of these:
   - **pass**: the part's newest test error, resolved or not, holds only the fields listed here.
   - **fail**: it holds something else. The run names the field, never its value, because the log is public.
   - **not checked**: there is no test error, or it could not be read. This is never a pass.

   The run gives GlitchTip's number for the error it checked. Open that error in GlitchTip and check that its time is your test's, because anyone could send a made-up test error to a public DSN. GlitchTip's API doesn't return two things it can store: other threads, and fields it could not read. The run can't see them.
3. For the API, open the event and compare it yourself. These are the rules for every part:
   - It holds only what "Sent" names. For the phone app that includes the phone's model, its system's name and version, and the app version, but not the phone's own name, install ID, timezone or locale.
   - It holds none of the "never sent" items: no keys, no full IP addresses, no query strings, no cookies and no photos.
   - These are expected too: the event's ID, time, level, platform, environment and release, how the error was caught, whether each stack frame is the app's own code (`in_app`), the module of each stack frame, the name and version of the reporter and the names of its parts, and what GlitchTip adds itself: tags and details made from those fields, and the sender's internet address with the end set to zero.
4. Send the same test error again after an hour, from the website after a reload: GlitchTip should show it as **one issue with 2 events**, not two issues.
5. If any of these fails, empty the DSN (that turns it off) and open an issue.

## Every error becomes a GitHub issue with a fix-by time

The **Error issues** workflow (`.github/workflows/error-issues.yml`, script `.github/scripts/error_issues.py`) reads GlitchTip every hour, so no error is only seen there:

| When | What happens |
|---|---|
| A new error | A GitHub issue opens with the labels `glitchtip`, `bug` and `priority: high`, assigned to the owner. It shows the first and last time, the number of events, the time of each of the newest 20 events, and the **fix-by time** |
| It happens again | The issue's count and times are updated |
| The fix-by time passes | The issue gets the label `overdue` and one comment to the owner |
| The issue is closed as completed (merged fix) | The error is marked resolved in GlitchTip |
| The issue is closed as not planned or duplicate | The error is ignored in GlitchTip, and doesn't open an issue again |
| It comes back more than an hour after closing, or a person opens the issue again | The issue is tracked again. The fix-by time stays if it is still ahead; otherwise there is a new one |
| It is resolved or ignored in GlitchTip | The GitHub issue closes |

**Fix-by times**, counted from when the issue opens: server **24 hours**, website and phone app **72 hours** (`PARTS` in the script).

- **Server fixes:** deploy within an hour of merging. A merged fix that isn't deployed doesn't stop the error, so the issue opens again with the same fix-by time.
- **Public repository:** an issue holds only the error's type, its part and times. The message, page and stack trace stay in GlitchTip, behind its login.
- **Limits:** for each part (server, website, app), at most 5 new issues a run and 20 open, because the website's DSN is public and anyone could send made-up errors. They never hold up a server error. The rest wait, oldest first, and the run shows a warning; it fails if a server error has to wait. At most 1,000 errors are read a run.
- **Failures:** an error that can't be handled is tried again in the next run, the others go on, and the run fails so GitHub reports it.
- **Test errors** from the one-time check are marked resolved without an issue. Run by hand with a part under `check_fields`, the workflow only [checks that part's test error](#one-time-check-with-the-real-dsn-owner).
- GitHub can start a scheduled run late, and pauses schedules after 60 days without a commit. Run it by hand: Actions → Error issues → Run workflow.

**Setup (owner, once):** in GlitchTip, open Profile → Auth Tokens and create a token with only `event:read` and `event:write`. Then run this and paste the token when asked, so it is not shown or saved in the shell's history:

```bash
gh secret set GLITCHTIP_TOKEN -R Kishor-git22/image-regonization
```

Without the secret the workflow does nothing but warn. **Off:** delete the secret, or disable the workflow.
