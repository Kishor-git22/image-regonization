# Privacy answers for the app stores

**ArtLens is not published in any app store** (owner's decision, 31 Dec 2026): the app is given out from the website's Downloads page, so no store form has to be filled in. The drafts for the App Store's privacy label and Google Play's Data safety form are kept only in case that changes. The table and the two checklists below apply either way. Check all of it again whenever the app starts sending something new.

A lawyer should check these answers and the texts on the **Help improve ArtLens** page before a public launch (India's data protection rules and GDPR). Photos of artworks still under copyright need their own rule.

## What the app sends

| Data | When | Kept |
|---|---|---|
| Photo of a scan | Every scan | No: used for the answer, then gone |
| Photo the visitor chose to send, and the artwork's name | Only after no match, and only after a yes for that photo (#494) | 90 days, or until deleted with its code. No location or other hidden data, and nothing about who sent it. The files are dated to the day, not the time |
| Artwork photos and details a gallery uploads | Only with a gallery's upload key | Until the gallery's artworks are removed |
| Random install ID, phone model, app version, IP address | With other requests than sending or deleting such a photo | In the activity log, until newer lines push them out (about 20 MB) |
| Error reports: the error and its time, where in the code it happened, phone model and system, app version. On Android also for a crash of the app itself, sent the next time it is opened (#404) | Only in a build with error tracking set up, and only while **Send error reports** is on in the app's Settings (#405). At most 3 a day | 30 days on GlitchTip's free plan ([its pricing page](https://glitchtip.com/pricing), checked 31 Dec 2026), then up to 35 days in its backups ([its privacy policy](https://glitchtip.com/legal/privacy)). GlitchTip is a service that collects them for us. It sees the internet address of the phone: by default it saves it in the report with the end set to zero, and its own server logs can hold it for 90 days. A [public GitHub issue](error-tracking.md#every-error-becomes-a-github-issue-with-a-fix-by-time) shows each error's type, its part (phone app), the number of events and their times, and nothing else from the report; it has no end date. The error's own text is filtered by pattern, so a name in it would not be caught. Details: [error tracking](error-tracking.md) |

Nothing is used for advertising or tracking, and nothing is sold.

## App Store: privacy label

| Question | Answer |
|---|---|
| Data used to track you | None |
| Photos or Videos | Collected. Purposes: App Functionality and Analytics (finding out why a photo was not recognised, testing and training). Not linked to the user |
| Other User Content (the artwork's name typed with a sent photo) | Collected, optional. Purposes: App Functionality and Analytics. Not linked to the user |
| Device ID (the random install ID) | Collected. Purposes: App Functionality and Analytics. Linked to the user, the careful answer: it names one install and is logged with the IP address |
| Other Diagnostic Data (scan times and errors) | Collected. Purposes: App Functionality and Analytics. Linked to the user, for the same reason |
| Crash Data (only for a build with error tracking) | Collected. Purpose: App Functionality. Not linked to the user: a report has no install ID, key or IP address, and GlitchTip by default adds the internet address only with its end set to zero |
| Other Diagnostic Data, for the phone model, system and app version in a report (only for a build with error tracking) | Already declared above. The answers stay the same |

## Google Play: Data safety

| Question | Answer |
|---|---|
| Is data encrypted in transit? | Yes: release builds accept only `https://` |
| Can users ask for deletion? | A sent photo: yes, with its code, in the app's Settings. The activity log has no request form yet: decide this before release |
| Photos | Collected, not shared. Scans are processed for the answer only; a sent photo is stored. Sending one is optional. Purposes: App functionality, Analytics |
| Other user-generated content (the artwork's name typed with a sent photo) | Collected, not shared, optional. Purposes: App functionality, Analytics |
| Device or other IDs | Collected, not shared, required. Purposes: App functionality, Analytics |
| App info and performance: diagnostics | Collected, not shared, required. Purpose: Analytics |
| App info and performance: crash logs (only for a build with error tracking) | Collected, not shared, optional: users can turn it off in Settings. Purposes: App functionality, Analytics. "Not shared" holds because GlitchTip only processes the reports for us, under its [data processing agreement](https://glitchtip.com/legal/data-processing-agreement), which applies automatically |
| Can users ask for deletion of crash logs? | No request form: a report doesn't say whose it is. It is deleted after 30 days, and from GlitchTip's backups within 35 more |

## Before switching the button on

1. Release the app version that has these texts, and deploy the website and the server.
2. Make the owner's review key ([backend README](../backend/README.md#security)).
3. Set `PHOTO_CONTRIBUTIONS_ENABLED=true` on the server and restart the API.
4. Once a month, open the `/team` page: delete photos that show a face, and give the others a reason.

## Before a build that is given out sends error reports

The disclosure and the off switch are in the app (Settings → **Send error reports**). The rest is the owner's (#405), in this order:

1. Read GlitchTip's terms and its [data processing agreement](https://glitchtip.com/legal/data-processing-agreement). The agreement is part of the terms and applies automatically: there is nothing to sign or accept separately.
2. Check that the plan still keeps events for 30 days; if not, change the table above.
3. Do the check with the real DSN: set `EXPO_PUBLIC_GLITCHTIP_DSN` in `mobile/.env` for a **development build** only, send one test error, and follow the [one-time check](error-tracking.md#one-time-check-with-the-real-dsn-owner). Its step 2 compares the fields for you: the run must say **pass**. The report must hold only what [the app is meant to send](error-tracking.md#phone-app-388), including the phone's model, its system's name and version, and the app version, and nothing from the "never sent" list. If it holds anything else, empty the DSN, open an issue and stop here.
4. Look at one stored Kotlin or Java crash and one C++ crash in GlitchTip (#404), as in step 3 of the [check for Android crashes](error-tracking.md#one-time-check-crashes-in-android-code-404-owner). If either holds anything it must not, stop here too.
5. Only then build the app that is given out, with the DSN set: `ARTLENS_PRIVACY_READY=1 make android-apk`. Its last lines must say "Error reports in this build: on".

The field check in step 3 passed on 31 December 2026: the newest test error of the app held only the allowed fields ([run 52964051484](https://github.com/Kishor-git22/image-regonization/actions/runs/52964051484): "Field check, app: pass"). Do it again when a report gets a new field. It covers JavaScript errors; crashes in Android code have their own check, step 4. That one passed on 2 January 2027 (#404). Do it again when a crash report gets a new field.

There is nothing to set in GlitchTip itself: IP scrubbing is on by default, and it has no monthly limit per project ([what that means](error-tracking.md#phone-app-388)).
