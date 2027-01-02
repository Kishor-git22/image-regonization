# ArtLens phone app (`mobile/`)

Expo (SDK 58, TypeScript). Point the camera at an artwork and tap **Scan**: the app sends a small photo to the ArtLens API and shows the original, the artist and the museum credit. When it isn't sure, it lists candidates. When there's no match, it says so.

## Run it on your phone

The app uses its own camera code (live frame analysis for the Auto frame), so it runs as a **development build** installed from Xcode, not inside Expo Go.

**One-time setup (macOS):** Xcode from the App Store, then `sudo xcode-select -s /Applications/Xcode.app/Contents/Developer`; CocoaPods (`brew install cocoapods`); your Apple ID in Xcode → Settings → Apple Accounts; on the iPhone, **Developer Mode** on (Settings → Privacy & Security).

1. Start the API so the phone can reach it. `127.0.0.1` is reachable only from the Mac, so use the Mac's Wi-Fi address:

   ```bash
   make up
   uv run uvicorn artlens_api.main:app --host "$(ipconfig getifaddr en0)" --port 8000
   ```

2. Connect the iPhone by cable, unlock it, and build and install the app:

   ```bash
   cd mobile
   npm install
   npx expo run:ios --device
   ```

   The first build takes several minutes. Pick your iPhone when asked. With a free Apple account the app stops opening after 7 days; run the command again to reinstall it.
3. Later, to work on the code without rebuilding, run `npx expo start` and open **ArtLens** on the phone; it loads the latest code over Wi-Fi.
4. On first launch, enter the API address and an API key issued for this phone: on the Mac, run `uv run python -m artlens_ai.api_keys create --label "My iPhone"` and paste the key it prints (shown once). Later, both are in the app under Settings → **Advanced**. Use the Mac's **`.local` name**, for example `http://your-mac.local:8000` (find it with `scutil --get LocalHostName`). iOS allows plain HTTP only to local-network names, not to raw IP addresses, and the name keeps working when the Mac's IP changes. This is for development builds only: a **release build accepts only an `https://` address**, and ignores a stored `http://` one.
5. If the app's launcher can't find the development server, choose **Enter URL manually** and type `http://your-mac.local:8081`.

> **Home network only.** Traffic on your Wi-Fi is plain HTTP, so anyone on the same network could read it. The API key and rate limit still apply. Only the API listens on the Wi-Fi address; Qdrant, Postgres and Valkey stay on `127.0.0.1`. Use HTTPS before running it anywhere else.

## Android download on the website

The website's "Download for Android" button serves a signed APK from `website/downloads/` (#273).

1. Once: `make android-key`. It creates the release key in `~/.artlens/artlens-release.jks`, keeps its password in the macOS Keychain (`artlens-android-release`), stores both as GitHub Actions secrets (`ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`) and prints the certificate fingerprint, pinned in `mobile/release-cert.sha256`.
2. For each release: raise `expo.version` and `expo.android.versionCode` in `app.json` (versionCode must go up every time), run `npm ci` in `mobile/`, then `make android-apk` and commit `website/downloads/ArtLens.apk` and `website/data/android.json`.
3. Before committing, run `make android-scan`. It scans the APK with [VirusTotal](https://www.virustotal.com) and saves the result in `android.json`, which the Downloads page shows with a link to the report. It fails if any scanner flags the file or fewer than 40 answer, and CI refuses an APK without a clean result. Once, before the first scan: create a free VirusTotal account and store its API key with `security add-generic-password -U -a "$USER" -s artlens-virustotal -w`, which asks for the key. The free API isn't allowed in commercial products or services, and VirusTotal shares what is uploaded, so scan only the public APK.

**With or without error reports (#405).** Without `EXPO_PUBLIC_GLITCHTIP_DSN` the app sends no error reports and its Settings don't mention them. To build one that does, finish [the checklist](../docs/store-privacy.md#before-a-build-that-is-given-out-sends-error-reports), put the DSN in `mobile/.env` and run `ARTLENS_PRIVACY_READY=1 make android-apk`. The build refuses a DSN without `ARTLENS_PRIVACY_READY=1`, and `ARTLENS_PRIVACY_READY=1` without a DSN the app accepts. Its last lines say "Error reports in this build: on" or "off".

The build needs Java 17 (`brew install openjdk@17`), the Android SDK and `mobile/.env` with `EXPO_PUBLIC_API_URL=https://…`. It refuses to publish an APK not signed with the pinned key. It also keeps each APK's name map in `~/.artlens/android-maps`: without it, a [crash report](../docs/error-tracking.md#crashes-in-android-code-404) from Kotlin code can't be read.

**Size (#490).** The build refuses an APK over 30 MB and lists its largest files. CI checks the committed APK against the same limit, and that it holds the native libraries the app needs, OpenCV above all (`infra/tests/test_android_apk.sh`). `plugins/smallerApk.js` compresses the native libraries and leaves out unused resources and GIF animation (a GIF picked for upload shows as a still picture). Android unpacks the libraries when it installs the app, so the download is smaller but the installed app takes more space. Turn `expo.useLegacyPackaging` off for a Google Play build, because Play compresses downloads itself. Import icons as `@expo/vector-icons/Ionicons`: the package's main entry adds all 19 icon fonts.

**OpenCV (#490).** The live frame finder uses a small build of OpenCV 4.11.0: only core and image processing, for 64-bit ARM. The library, its Java classes and their checksums are committed in `modules/frame-finder/android`, with the licences in its `src/main/assets/licenses/opencv.txt`, which ships in the app. To use another OpenCV version or part, run `scripts/build-small-opencv.sh` (its first lines say how) and commit what it writes; `infra/tests/test_small_opencv.sh` checks it. Try the Auto frame on a real Android phone before releasing.

**Back up the key file and its password** (e.g. in a password manager). Android installs an update only if it is signed with the same key; without it, everyone must uninstall ArtLens before installing a new version. Never commit or share either.

**Icon and start screen.** The pictures are in `assets/`; `app.json` says which is used where. They show Hokusai's "The Great Wave" on an easel (a free picture, CC0, from [The Met](https://www.metmuseum.org/art/collection/search/39799)). The website uses the same icon in `website/icon.png` and `website/icon-small.png`.

## Built for old phones and weak signal

From [the plan](../docs/MASTER_PLAN.md#hard-conditions-old-cameras-and-weak-networks):

- Each photo is shrunk to 768 px on its longest side and compressed to JPEG (about 60 KB) before upload. A small photo from an old camera is never enlarged.
- Each attempt waits up to 45 s. A dropped connection, a timeout or a server error is retried twice, after 1.5 s and then 3 s. A refused request (wrong key, bad photo, too many scans) is not retried, and the user is told why.
- A **Light** button switches on the torch for dark rooms.
- **Portrait**, **Landscape**, **Auto** and **Hands-free** (top bar) choose the frame. Only what's inside the frame is sent. Auto fits the frame and waits for your tap; Hands-free also takes the photo by itself.
- **Auto** finds the artwork in the live camera view about 5 times a second, with our own edge-and-rectangle finder (no model), and fits the frame to it. When the artwork is steady and fully inside, the frame turns green and says *"The frame is perfect, please scan"*. Live frames are analysed on the phone and never stored or sent.
- **Hands-free:** like Auto, but once the frame has been perfect for 1 second, a green ring sweeps around the shutter and the photo is taken by itself. Moving the phone cancels it; it captures once per artwork; tapping the shutter still works.
- **Wait for signal:** if a scan still fails for lack of signal, the photo is kept in the app's private folder and sent when the phone is back online or the app is reopened. A banner shows how many are waiting, and each finished scan can be opened. At most 5 photos are kept, each for at most 24 hours, and each is deleted once scanned. Its answer, without the photo, stays on the phone until it is opened or dismissed. Answers older than 7 days are deleted the next time the app is opened or comes back online, and an answer shows only while the app uses the server it came from. If a saved scan gets no answer (too old, refused, or pushed out by a sixth one), the banner says so until it is tapped; if the list of waiting scans was damaged, it says so a day later. A refused key, a bad photo or too many scans are never kept.
- **Small result images:** the result shows a 600 px copy first (about 60 KB). **View full size** loads the original.
- Still to come: capture help for old cameras (#47).

## Feature switches

Each of these features can be turned off without a code change. Copy `.env.example` to `mobile/.env`, set a switch to `false`, and restart `npx expo start`:

| Switch | Off means |
|---|---|
| `EXPO_PUBLIC_OFFLINE_QUEUE` | A scan that fails for lack of signal just shows the error |
| `EXPO_PUBLIC_SMALL_IMAGES` | Results load the full original straight away |
| `EXPO_PUBLIC_FRAME_MODES` | One fixed frame, with no Portrait / Landscape buttons |
| `EXPO_PUBLIC_AUTO_FRAME` | No Auto button; the frame never fits itself to the artwork |
| `EXPO_PUBLIC_AUTO_CAPTURE` | No Hands-free option; the visitor always taps |
| `EXPO_PUBLIC_GALLERIES` | No Gallery button: no map of galleries and their events |
| `EXPO_PUBLIC_GALLERY_UPLOADS` | No Add artworks button: galleries can be browsed but not changed |

One switch is the other way round, off unless set to `true`: with `EXPO_PUBLIC_STICKY_LENS` off, a match opens the artwork's detail page. On, the app stays on the camera with a label that follows the artwork, and the label's **Details** button opens the page.

The API has its own switch for the small images, `SMALL_IMAGES_ENABLED` in the root `.env`. The code for each feature lives in its own files: `src/queue.ts`, `src/useScanQueue.ts`, `src/screens/QueueBanner.tsx`, `src/images.ts` and `src/features.ts`.

## Security

- The API address and key are kept in the iOS Keychain or Android Keystore (`expo-secure-store`), readable only on this device while it is unlocked. They are never in the code or the app bundle.
- The key is sent in the `X-API-Key` header, never in a URL.
- Everything the API returns is checked before use. Images are loaded only from this API's `/v1/artworks/<id>/image` paths, so the key is never sent anywhere else. Museum links open only if they are `https://`.
- Photos are not stored by the app, and the API does not store them either, unless the visitor chooses to send one.
- **Help improve ArtLens** (#494): after no match, the visitor can send that one photo. It is offered only while the server takes photos (`PHOTO_CONTRIBUTIONS_ENABLED`, off by default). The page says what is kept, why and for how long, and nothing is sent before the visitor agrees, every time. These requests carry the key, but not the phone's model or install ID. The visitor gets a code that deletes the photo, at once or later in Settings; the app does not keep it, so the page can't be left while the photo is being sent. A scan that waited for signal can't be sent: its photo is already deleted.
- **Error reports** (#405): a build with a GlitchTip DSN reports errors. Nothing personal is added to them, and the error's own text is filtered by pattern ([what is sent](../docs/error-tracking.md#phone-app-388)). Settings explains this, and that the error's type, part, number of events and times are public on GitHub, and has a switch that turns them off at once. The choice is a file in the app's private folder, read before the reporter starts; if it can't be read, nothing is sent. A build without a DSN sends nothing and hides the switch. On Android, a crash in Kotlin or C++ code is reported at the next start, through the same filter, limits and switch ([details](../docs/error-tracking.md#crashes-in-android-code-404)).
- For the API's [activity log](../backend/README.md#activity-log), each request carries the phone model, the app version and a random ID made once per install. The phone's own name is never sent.

## Checks

```bash
npm run lint        # ESLint (Expo config)
npm run typecheck   # TypeScript, strict
npm test            # Jest + React Native Testing Library, with coverage (90% lines)
```

`make mobile` from the repository root runs all of them plus a dependency audit, the same as the CI job. `make ci` includes it.

## Code

| File | Role |
|---|---|
| `App.tsx` | Moves between the screens; runs a scan |
| `src/api.ts` | Calls `/v1/scan`, retries, checks the response, turns errors into messages |
| `src/photo.ts` | Shrinks and compresses a photo for upload |
| `src/settings.ts` | Checks, saves and loads the API address and key |
| `src/config.ts` | Upload size, timeouts and retry limits |
| `src/device.ts` | Phone model, app version and install ID for the API log |
| `src/features.ts` | Feature switches |
| `src/errors.ts`, `src/errorReports.ts`, `src/screens/ErrorReports.tsx` | Error reports to GlitchTip, the visitor's choice, and its place in Settings |
| `src/nativeCrashes.ts`, `modules/native-crashes` | Crashes in Android code, for the error reports |
| `src/queue.ts`, `src/useScanQueue.ts`, `src/screens/QueueBanner.tsx` | Wait-for-signal queue |
| `src/images.ts` | Small result images |
| `src/frameModes.ts`, `src/screens/FrameModePicker.tsx` | Portrait, Landscape and Auto frame choice |
| `src/autoFrame/detect.ts` | Our own artwork finder: edges and the strongest rectangle, no model |
| `src/autoFrame/judge.ts` | Steadiness, "perfect" and placing the frame on screen |
| `src/autoFrame/useAutoFrame.ts` | Runs the finder on live camera frames (about 10 a second) |
| `src/autoFrame/useAutoCapture.ts`, `src/screens/CaptureRing.tsx` | Auto-capture and its countdown ring |
| `src/screens/` | Settings, camera, result |
