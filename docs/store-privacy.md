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
| Crash reports | Only in a build with error tracking set up (#405) | See [error tracking](error-tracking.md) |

Nothing is used for advertising or tracking, and nothing is sold.

## App Store: privacy label

| Question | Answer |
|---|---|
| Data used to track you | None |
| Photos or Videos | Collected. Purposes: App Functionality and Analytics (finding out why a photo was not recognised, testing and training). Not linked to the user |
| Other User Content (the artwork's name typed with a sent photo) | Collected, optional. Purposes: App Functionality and Analytics. Not linked to the user |
| Device ID (the random install ID) | Collected. Purposes: App Functionality and Analytics. Linked to the user, the careful answer: it names one install and is logged with the IP address |
| Other Diagnostic Data (scan times and errors) | Collected. Purposes: App Functionality and Analytics. Linked to the user, for the same reason |
| Crash Data | Declare it only once a build with error tracking is released (#405) |

## Google Play: Data safety

| Question | Answer |
|---|---|
| Is data encrypted in transit? | Yes: release builds accept only `https://` |
| Can users ask for deletion? | A sent photo: yes, with its code, in the app's Settings. The activity log has no request form yet: decide this before release |
| Photos | Collected, not shared. Scans are processed for the answer only; a sent photo is stored. Sending one is optional. Purposes: App functionality, Analytics |
| Other user-generated content (the artwork's name typed with a sent photo) | Collected, not shared, optional. Purposes: App functionality, Analytics |
| Device or other IDs | Collected, not shared, required. Purposes: App functionality, Analytics |
| App info and performance (diagnostics) | Collected, not shared, required. Purpose: Analytics |

## Before switching the button on

1. Release the app version that has these texts, and deploy the website and the server.
2. Make the owner's review key ([backend README](../backend/README.md#security)).
3. Set `PHOTO_CONTRIBUTIONS_ENABLED=true` on the server and restart the API.
4. Once a month, open the `/team` page: delete photos that show a face, and give the others a reason.
