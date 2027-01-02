# Error tracking (GlitchTip, free)

Errors from the API, the website and the phone app can go to [GlitchTip](https://glitchtip.com) (#328), so a crash is seen without reading logs or waiting for someone to report it. Each part is **off until its DSN is set**, and the DSN is always entered by the owner, never in git or chat.

| Part | Issue | Switch | Where it is set | Limit |
|---|---|---|---|---|
| API (FastAPI) | #386 | `GLITCHTIP_DSN` | `.env` on the box, then restart the API | 30 a day, shared by `API_WORKERS` |
| Website (home, dashboard, models, team pages) | #387 | `GLITCHTIP_DSN_WEBSITE` | Vercel → Project → Environment Variables, then redeploy | 10 a day and 3 per page load, per browser |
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

The app uses `@sentry/react-native` (8.28, the version Expo SDK 58 supports; checked for known vulnerabilities). The SDK runs in **JS-only mode** (`enableNative: false`). Its native side stays off, because it can't keep the promises below (#404, [why](#why-the-sdks-native-side-stays-off)). Crashes in Android code are reported by [our own small module](#crashes-in-android-code-404) instead. The package still adds a native module, so setting it up needs new Android and iPhone builds.

1. In GlitchTip, create a **React Native** project and copy its DSN.
2. Put it in `mobile/.env` yourself as `EXPO_PUBLIC_GLITCHTIP_DSN=…` (not a secret, but kept out of git and set per build). **Set it only for a development build first**, and send the test error in step 3. A build that is given out has to wait until [the checklist](store-privacy.md#before-a-build-that-is-given-out-sends-error-reports) is done (#405). The build script asks for this: with a DSN set, `make android-apk` refuses to build unless `ARTLENS_PRIVACY_READY=1` is set for the build. Only `https://<key>@app.glitchtip.com/<project>` is accepted; anything else leaves error tracking off. The build script sets `SENTRY_DISABLE_AUTO_UPLOAD=true`, so no source maps or debug files are uploaded and no Sentry token is needed.
3. Send one test error: in a development build, run `throw new Error('ArtLens app test')` from a button or the debugger. Then do the [one-time check](#one-time-check-with-the-real-dsn-owner).

- **Sent:** unhandled JS errors and rejections, and [crashes in Android code](#crashes-in-android-code-404). Each event holds the error type and redacted message, each stack frame's file name (no folders or query), function, line and column, the phone's model, its system's name and version, the app version, and a `fingerprint` (type, file, function) so repeats group into one issue.
- **Never sent:** the API key, team key, install id, user details, a crashed app's memory, registers, logs or other threads, file paths and photo names (how they are found is below), IP addresses in the payload (`sendDefaultPii` off; GlitchTip still sees the phone's connection IP and [adds it shortened](#before-setting-any-dsn-privacy-328)), transactions or logs (their hooks drop them; spans never start with tracing at 0), headers, URL query strings, request bodies or photos, breadcrumbs, screenshots, the view hierarchy, local variables, source lines, tags, the device name, timezone or locale. URL credentials, query strings, email addresses, tokens of 20+ characters, `name=value` pairs and IP addresses in messages are replaced with `[redacted]`. Messages are filtered by pattern, not allowlist: free text such as a name inside an error message is not caught, so never put personal data in error messages.
- **File paths and photo names** in messages, from JS errors and Android crashes alike (`mobile/src/filePaths.ts`): from the first one on, the rest of the message is replaced with `[redacted]`, because a file's name can hold spaces and almost any mark.
  - **What counts:** a path from the root (`/sdcard/…`), a folder and a name (`DCIM/Camera/Asha Rao.jpg`, `My Photos/Asha`), also with the `/` written as `%2F` or `%252F`, and a name without a folder that ends like a photo, video, sound or document (such as `.jpg`, `.heic`, `.raw`, `.mp4`, `.pdf`; the full list is `USER_FILE` in the code).
  - **Where the cut starts:** a path from the root is cut at its first `/`. For the others the start of the name is not certain, so the cut starts after the last `:`, `"`, `<`, `>`, `|` or line break before it, or at the start of the message: `open failed: My Photos/Asha Rao.jpg` becomes `open failed: [redacted]`.
  - **What stays:** only these. The rules above, such as the one for tokens of 20+ characters, still apply to them.
    - A short list of words with a `/`, such as `a/b`, `1/2`, `and/or`, `km/h` and `image/jpeg` (`HARMLESS` in the code).
    - Java class names with dots, such as `java.util.zip.ZipException`, when they start with a known first part (`java`, `android`, `com`, `org` and a few more), the packages are in lowercase, the class has a capital and doesn't look like a file's ending.
    - Java class names with `/`, such as `java/lang/String`, only from `java`, `javax`, `kotlin`, `kotlinx`, `android`, `androidx`, `dalvik`, `okhttp3`, `org/json`, `com/facebook`, `com/google`, `com/margelo`, `com/mrousavy`, `expo/modules` and `io/github/kishorgit22`.
    - In JS errors, web addresses (`http://`, `https://`) without a file's ending in them. `GET https://api.test/logo.png failed` becomes `GET https:[redacted]`, because the last part can be a photo's name.
    - Words without a `/` and without one of those endings, such as `libc.so`.
  - **Not caught:** a name without a folder and with another ending or none, a folder that looks like a word that stays (`1/2`), and the part of a folder's name before a `:`.
- **Repeats and limits:** the same error at most once an hour, and at most 3 a day per phone. The counts are kept in the phone's secure store; broken or changed counts start a fresh day. The hook never reports its own failures.
- **No limit for all phones together:** many phones with errors at once could use up the free plan's 1,000 events a month, which the API and the website share. GlitchTip has no monthly limit per project, so it would then start dropping the API's events too. Its API can drop a share of one project's events, or all of them (the project's event throttle rate, 0 to 100; read in its source code on 31 Dec 2026, not tried). That would stop the app's reports without a new build.
- **Known limits:** release builds have no uploaded source maps, so release stack frames point at the bundled file and are hard to read. The daily counts live in the Keychain on iPhone, so they survive a reinstall. The grouping key is type, file and function, so in release builds two errors of one type from unnamed functions can merge into one issue and share the hourly limit.
- **The visitor's switch (#405):** Settings says what a report holds, who gets it, what anyone can see on GitHub and what is never added, with **Send error reports** to turn it off. It is on until the visitor turns it off, and hidden in a build without a DSN. The choice is read before the reporter starts, so with it off nothing is sent, not even an error during start-up. Turning it off works at once: an error waiting to be sent is dropped. If the choice can't be read, nothing is sent. On Android the choice is not part of the phone's backup, so on a new phone reports are on again.
- **Off for everyone:** empty `EXPO_PUBLIC_GLITCHTIP_DSN` and build the apps again. Apps already installed keep their built-in DSN until updated.

### Crashes in Android code (#404)

A crash in Kotlin, Java or C++ code (the camera, the frame finder) closes the app before a report can be sent. So the report goes out **at the next start**, as a normal error: same filter, same limits (shared with JS errors) and same switch. The code is `mobile/modules/native-crashes` and `mobile/src/nativeCrashes.ts`.

| Crash | Where it comes from | What the report holds |
|---|---|---|
| Kotlin or Java | The module saves the crash in the app's private folder, outside the phone's backup | Error type, first line of the message, and each stack frame's class, function, file name and line. The same for up to 4 causes |
| C++ (Android 12 and newer) | Android's own crash record, read at the next start. Nothing of ours runs at the crash | Signal name (such as `SIGSEGV`), its code and Android's abort message, and the crashed thread's functions and library names |

- The message goes through the same `[redacted]` rules as a JS error's, [file paths and photo names](#phone-app-388) included. Any address (`file://`, `content://`, `https://`) is taken out too, with the rest of the message after it. Until the next start, the saved Kotlin or Java crash holds the first 2,000 characters of the message as it was, on the phone only.
- Android's record also holds memory, registers, logs and all threads. The app reads the record into memory, takes the fields above and drops the rest. It never saves the record.
- **With the switch off**, or when the choice can't be read, nothing is watched, saved or read, and a crash saved earlier is deleted. Turning it on again never sends a crash from before.
- **A crash that can't be read for certain is dropped.** Each is tried once, so without internet at that start it is lost.
- **Not reported:** crashes in iPhone code; C++ crashes on Android 11 and older; a Kotlin or Java crash before the app's JavaScript has started; any crash that happens at every start before a report can go out; a crash from before an app update (the version would be wrong); an app that hangs ("not responding") or is closed by Android to free memory.
- **iPhone: out of scope**, by the owner's decision (31 Dec 2026). Crash reports there need a real iPhone to test, and the iPhone app is not given out. JS errors on iPhone are still reported.
- **Reading a Kotlin or Java crash:** release builds shorten names. `make android-apk` keeps the name map of each APK it builds in `~/.artlens/android-maps`, named after the version and the start of the APK's SHA-256 (the full one is in `website/data/android.json`); Android's `retrace` tool turns the names back. A C++ frame without a name shows its address in the library, such as `0x1a2b`.
- **Try it** with the [check below](#one-time-check-crashes-in-android-code-404-owner).

#### Why the SDK's native side stays off

Read in the source of `sentry-android` 8.57.0 and `sentry-cocoa` 9.29.3, which `@sentry/react-native` 8.28 uses:

- `beforeSend` does see each crash event, but for C++ and iPhone crashes only at the next start. Until then the uncleaned crash data is on the phone.
- Reports waiting for internet are saved and sent later without asking `beforeSend` again, so one saved before the visitor turned reports off could still go out.
- Attachments and other parts of a saved C++ report are passed on without `beforeSend`.
- It creates its own install ID file and has its own limits, not ours.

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

### One-time check: crashes in Android code (#404, owner)

Do this after the check above, with a test build of the Android app that has the real DSN. An emulator is enough, no real phone is needed: Android 12 or newer, without Google Play (its image name has `google_apis`, not `google_apis_playstore`), because `adb root` in step 2 doesn't work with Google Play. It needs internet. It passed on 2 January 2027 (#404). Do it again when a crash report gets a new field.

Each phone sends at most 3 reports a day and the same one at most once an hour, and a report over a limit is dropped without a word. So both parts start with cleared app data, which sets these counts to zero. Otherwise a report could be missing because of a limit, and not because of what the step checks. Clearing also signs the app up again and asks for the camera again. Without a sign-up the check still works, because reports don't need one.

In GlitchTip, compare the **number of events** and the time of the last one, not the number of issues: the same crash again is added to the issue that is already there, which can be among the resolved ones. Wait two minutes before you decide that nothing arrived.

**Part A: both kinds of crash arrive, with nothing that is never sent**

1. **Kotlin or Java:** run `adb shell pm clear io.github.kishorgit22.artlens`. Open the app, wait for its first page, and run `adb shell am crash io.github.kishorgit22.artlens`. Open the app again: the report is sent at this start. One `CrashedByAdbException` event arrives.
2. **C++:** run `adb root`. With the app open, run `adb shell 'kill -SEGV $(pidof io.github.kishorgit22.artlens)'`. Open the app again. One `SIGSEGV` event arrives. This is the second of the 3 reports, so the limit can't hold it back.
3. Open both events in GlitchTip. The workflow's `check_fields` reads only the JavaScript test error, so compare these yourself with the [table for Android crashes](#crashes-in-android-code-404) and the "Never sent" list:
   - They hold only the error's type, its first message line, the crashed thread's frames, the phone's model, the system's and the app's version, and what GlitchTip adds itself.
   - They hold no memory, registers, logs, other threads, file paths, keys, install ID or full IP address.

**Part B: the switch stops them, and only the switch**

4. Run `adb shell pm clear io.github.kishorgit22.artlens` again. Open the app, go to Settings and turn **Send error reports** off. Write down the number of events of both crashes.
5. Crash the app as in step 1, without clearing, and open it again. Then crash it as in step 2, and open it again. **Nothing arrives.** No limit can be the reason, because nothing was sent since the data was cleared.
6. Turn **Send error reports** on, close the app and open it again. Still nothing arrives: crashes from while it was off are never sent.
7. With the switch on, crash the app as in step 1, without clearing, and open it again. **Exactly one** `CrashedByAdbException` event arrives, and no `SIGSEGV`. This proves that reports could arrive all along, so step 5 was the switch. If nothing arrives here, steps 5 and 6 prove nothing: the check has failed.

**Afterwards**

8. Write the result of each step on #404. If anything fails, empty the DSN and open an issue.
9. The hourly workflow below can open GitHub issues for these crashes, because it knows only the JavaScript test errors. Close them as **completed**, not as "not planned": that would ignore the same crash in GlitchTip from then on.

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

```mermaid
stateDiagram-v2
    state "Issue open, with a fix-by time" as Open
    state "Overdue: label and one comment" as Overdue
    state "Issue closed" as Closed
    [*] --> Open: new error in GlitchTip
    Open --> Overdue: the fix-by time passes
    Open --> Closed: closed, or resolved or ignored in GlitchTip
    Overdue --> Closed: closed, or resolved or ignored in GlitchTip
    Closed --> Open: fixed, but back more than an hour later
    Closed --> Open: a person opens it again
```

**Fix-by times**, counted from when the issue opens: server **24 hours**, website and phone app **72 hours** (`PARTS` in the script).

- **Server fixes:** deploy within an hour of merging. A merged fix that isn't deployed doesn't stop the error, so the issue opens again with the same fix-by time.
- **Public repository:** an issue holds only the error's type, its part, the number of events and their times. The message, page and stack trace stay in GlitchTip, behind its login.
- **Limits:** for each part (server, website, app), at most 5 new issues a run and 20 open, because the website's DSN is public and anyone could send made-up errors. They never hold up a server error. The rest wait, oldest first, and the run shows a warning; it fails if a server error has to wait. At most 1,000 errors are read a run.
- **Failures:** an error that can't be handled is tried again in the next run, the others go on, and the run fails so GitHub reports it.
- **Test errors** from the one-time check are marked resolved without an issue. Run by hand with a part under `check_fields`, the workflow only [checks that part's test error](#one-time-check-with-the-real-dsn-owner).
- GitHub can start a scheduled run late, and pauses schedules after 60 days without a commit. Run it by hand: Actions → Error issues → Run workflow.

**Setup (owner, once):** in GlitchTip, open Profile → Auth Tokens and create a token with only `event:read` and `event:write`. Then run this and paste the token when asked, so it is not shown or saved in the shell's history:

```bash
gh secret set GLITCHTIP_TOKEN -R Kishor-git22/image-regonization
```

Without the secret the workflow does nothing but warn. **Off:** delete the secret, or disable the workflow.
