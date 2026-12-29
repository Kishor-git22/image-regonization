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
4. On first launch, enter the API address and an API key issued for this phone: on the Mac, run `uv run python -m artlens_ai.api_keys create --label "My iPhone"` and paste the key it prints (shown once). Use the Mac's **`.local` name**, for example `http://your-mac.local:8000` (find it with `scutil --get LocalHostName`). iOS allows plain HTTP only to local-network names, not to raw IP addresses, and the name keeps working when the Mac's IP changes. This is for development builds only: a **release build accepts only an `https://` address**, and ignores a stored `http://` one.
5. If the app's launcher can't find the development server, choose **Enter URL manually** and type `http://your-mac.local:8081`.

> **Home network only.** Traffic on your Wi-Fi is plain HTTP, so anyone on the same network could read it. The API key and rate limit still apply. Only the API listens on the Wi-Fi address; Qdrant, Postgres and Valkey stay on `127.0.0.1`. Use HTTPS before running it anywhere else.

## Android download on the website

The website's "Download for Android" button serves a signed APK from `website/downloads/` (#273).

1. Once: `make android-key`. It creates the release key in `~/.artlens/artlens-release.jks`, keeps its password in the macOS Keychain (`artlens-android-release`), stores both as GitHub Actions secrets (`ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`) and prints the certificate fingerprint, pinned in `mobile/release-cert.sha256`.
2. For each release: raise `expo.version` and `expo.android.versionCode` in `app.json` (versionCode must go up every time), run `npx expo prebuild --platform android` so the generated `android/` folder picks them up, then `make android-apk` and commit `website/downloads/ArtLens.apk` and `website/data/android.json`.
3. Before committing, run `make android-scan`. It scans the APK with [VirusTotal](https://www.virustotal.com) and saves the result in `android.json`, which the Downloads page shows with a link to the report. It fails if any scanner flags the file or fewer than 40 answer, and CI refuses an APK without a clean result. Once, before the first scan: create a free VirusTotal account and store its API key with `security add-generic-password -U -a "$USER" -s artlens-virustotal -w`, which asks for the key. The free API isn't allowed in commercial products or services, and VirusTotal shares what is uploaded, so scan only the public APK.

The build needs Java 17 (`brew install openjdk@17`), the Android SDK and `mobile/.env` with `EXPO_PUBLIC_API_URL=https://…`. It refuses to publish an APK not signed with the pinned key.

**Size (#490).** The build refuses an APK over 30 MB and lists its largest files. `plugins/smallerApk.js` compresses the native libraries and leaves out unused resources. Android unpacks the libraries when it installs the app, so the download is smaller but the installed app takes more space. Turn `expo.useLegacyPackaging` off for a Google Play build, because Play compresses downloads itself. Import icons as `@expo/vector-icons/Ionicons`: the package's main entry adds all 19 icon fonts.

**Back up the key file and its password** (e.g. in a password manager). Android installs an update only if it is signed with the same key; without it, everyone must uninstall ArtLens before installing a new version. Never commit or share either.

## Built for old phones and weak signal

From [the plan](../docs/MASTER_PLAN.md#hard-conditions-old-cameras-and-weak-networks):

- Each photo is shrunk to 1024 px on its longest side and compressed to JPEG (about 100–200 KB) before upload. A small photo from an old camera is never enlarged.
- Each attempt waits up to 45 s. A dropped connection, a timeout or a server error is retried twice, after 1.5 s and then 3 s. A refused request (wrong key, bad photo, too many scans) is not retried, and the user is told why.
- A **Light** button switches on the torch for dark rooms.
- **Portrait**, **Landscape**, **Auto** and **Hands-free** (top bar) choose the frame. Only what's inside the frame is sent. Auto fits the frame and waits for your tap; Hands-free also takes the photo by itself.
- **Auto** finds the artwork in the live camera view about 5 times a second, with our own edge-and-rectangle finder (no model), and fits the frame to it. When the artwork is steady and fully inside, the frame turns green and says *"The frame is perfect, please scan"*. Live frames are analysed on the phone and never stored or sent.
- **Hands-free:** like Auto, but once the frame has been perfect for 1 second, a green ring sweeps around the shutter and the photo is taken by itself. Moving the phone cancels it; it captures once per artwork; tapping the shutter still works.
- **Wait for signal:** if a scan still fails for lack of signal, the photo is kept in the app's private folder and sent when the phone is back online or the app is reopened. A banner shows how many are waiting, and each finished scan can be opened. At most 5 photos are kept, each for at most 24 hours, and each is deleted once scanned. A refused key, a bad photo or too many scans are never kept.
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

Two switches are the other way round, off unless set to `true`. With `EXPO_PUBLIC_STICKY_LENS` off, a match opens the artwork's detail page. On, the app stays on the camera with a label that follows the artwork, and the label's **Details** button opens the page.

With `EXPO_PUBLIC_PHONE_SCAN` on, an iPhone recognises the artwork itself (#271). When it is sure, it shows the match right away and the photo is not sent. Without signal this works too, but the artwork's picture stays empty: it comes from the server. When it is not sure, the server answers as before; with no signal, the photo waits and the closest artwork is named as "may not be the same". It needs three files in the app's private folder, listed in `src/phoneScan.ts`; without them every scan goes to the server. The app does not download them yet. The phone knows only the museums' artworks, not the galleries' uploads, so check how it handles look-alike uploads before switching it on for everyone. The iPhone code is in `modules/artwork-finder`, and `ai/tests/test_phone_finder.py` checks it on a Mac against the Python the model was trained with. After changing its `.nitro.ts` file, run `npx nitrogen .` in that folder.

The API has its own switch for the small images, `SMALL_IMAGES_ENABLED` in the root `.env`. The code for each feature lives in its own files: `src/queue.ts`, `src/useScanQueue.ts`, `src/screens/QueueBanner.tsx`, `src/images.ts` and `src/features.ts`.

## Security

- The API address and key are kept in the iOS Keychain or Android Keystore (`expo-secure-store`), readable only on this device while it is unlocked. They are never in the code or the app bundle.
- The key is sent in the `X-API-Key` header, never in a URL.
- Everything the API returns is checked before use. Images are loaded only from this API's `/v1/artworks/<id>/image` paths, so the key is never sent anywhere else. Museum links open only if they are `https://`.
- Photos are not stored by the app, and the API does not store them either.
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
| `src/queue.ts`, `src/useScanQueue.ts`, `src/screens/QueueBanner.tsx` | Wait-for-signal queue |
| `src/images.ts` | Small result images |
| `src/frameModes.ts`, `src/screens/FrameModePicker.tsx` | Portrait, Landscape and Auto frame choice |
| `src/autoFrame/detect.ts` | Our own artwork finder: edges and the strongest rectangle, no model |
| `src/autoFrame/judge.ts` | Steadiness, "perfect" and placing the frame on screen |
| `src/autoFrame/useAutoFrame.ts` | Runs the finder on live camera frames (about 10 a second) |
| `src/autoFrame/useAutoCapture.ts`, `src/screens/CaptureRing.tsx` | Auto-capture and its countdown ring |
| `src/screens/` | Settings, camera, result |
