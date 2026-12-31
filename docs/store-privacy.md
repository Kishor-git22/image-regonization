# Privacy answers for the app stores

Drafts for the App Store's privacy label and Google Play's Data safety form. The owner enters them in each store's console before a public release. Check them again whenever the app starts sending something new.

A lawyer should check these answers and the texts on the **Help improve ArtLens** page before a public launch (India's data protection rules and GDPR). Photos of artworks still under copyright need their own rule.

## What the app sends

| Data | When | Kept |
|---|---|---|
| Photo of a scan | Every scan | No: used for the answer, then gone |
| Photo the visitor chose to send, and the artwork's name | Only after no match, and only after a yes for that photo (#494) | 90 days, or until deleted with its code. No location or other hidden data, and nothing about who sent it. The files are dated to the day, not the time |
| Artwork photos and details a gallery uploads | Only with a gallery's upload key | Until the gallery's artworks are removed |
| Random install ID, phone model, app version, IP address | With other requests than sending or deleting such a photo | In the activity log, until newer lines push them out (about 20 MB) |
| Error reports: the error and its time, where in the code it happened, phone model and system, app version | Only in a build with error tracking set up, and only while **Send error reports** is on in the app's Settings (#405). At most 3 a day | 30 days on GlitchTip's free plan ([its pricing page](https://glitchtip.com/pricing), checked 31 Dec 2026), then up to 35 days in its backups ([its privacy policy](https://glitchtip.com/legal/privacy)). GlitchTip is a service that collects them for us. It sees the internet address of the phone; turn on its IP scrubbing. Details: [error tracking](error-tracking.md) |

Nothing is used for advertising or tracking, and nothing is sold.

## App Store: privacy label

| Question | Answer |
|---|---|
| Data used to track you | None |
| Photos or Videos | Collected. Purposes: App Functionality and Analytics (finding out why a photo was not recognised, testing and training). Not linked to the user |
| Other User Content (the artwork's name typed with a sent photo) | Collected, optional. Purposes: App Functionality and Analytics. Not linked to the user |
| Device ID (the random install ID) | Collected. Purposes: App Functionality and Analytics. Linked to the user, the careful answer: it names one install and is logged with the IP address |
| Other Diagnostic Data (scan times and errors) | Collected. Purposes: App Functionality and Analytics. Linked to the user, for the same reason |
| Crash Data (only for a build with error tracking) | Collected. Purpose: App Functionality. Not linked to the user: a report has no install ID, key or IP address, as long as GlitchTip's IP scrubbing is on |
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
| App info and performance: crash logs (only for a build with error tracking) | Collected, not shared, optional: users can turn it off in Settings. Purposes: App functionality, Analytics. "Not shared" holds because GlitchTip only processes the reports for us, so its data processing agreement must be accepted first (#328) |
| Can users ask for deletion of crash logs? | No request form: a report doesn't say whose it is. It is deleted after 30 days, and from GlitchTip's backups within 35 more |

## Before switching the button on

1. Release the app version that has these texts, and deploy the website and the server.
2. Make the owner's review key ([backend README](../backend/README.md#security)).
3. Set `PHOTO_CONTRIBUTIONS_ENABLED=true` on the server and restart the API.
4. Once a month, open the `/team` page: delete photos that show a face, and give the others a reason.

## Before a store build sends error reports

The disclosure and the off switch are in the app (Settings → **Send error reports**). The rest is the owner's (#405):

1. Accept GlitchTip's terms and data processing agreement (#328).
2. In GlitchTip's app project, turn on IP scrubbing and set the limit of 50 events a month ([error tracking](error-tracking.md#phone-app-388)).
3. Check that the plan still keeps events for 30 days; if not, change the table above and the forms.
4. Enter the crash data answers above in App Store Connect and in the Play Console.
5. Only then set `EXPO_PUBLIC_GLITCHTIP_DSN` in `mobile/.env` and build with `ARTLENS_PRIVACY_READY=1`.
