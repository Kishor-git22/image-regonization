# ArtLens phone app (`mobile/`)

Expo (SDK 58, TypeScript). Point the camera at an artwork and tap **Scan**: the app sends a small photo to the ArtLens API and shows the original, the artist and the museum credit. When it isn't sure, it lists candidates. When there's no match, it says so.

## Run it on your phone

You need the free **Expo Go** app on the phone, and the phone on the same Wi-Fi as the Mac.

1. Start the API so the phones can reach it. `127.0.0.1` is reachable only from the Mac, so use the Mac's Wi-Fi address:

   ```bash
   make up
   uv run uvicorn artlens_api.main:app --host "$(ipconfig getifaddr en0)" --port 8000
   ```

2. Start the app:

   ```bash
   cd mobile
   npm install
   npx expo start
   ```

3. Scan the QR code: with the Camera app on iPhone, or from inside Expo Go on Android.
4. On first launch, enter the API address (for example `http://192.168.1.20:8000`) and the `API_KEY` from `.env`.

> **Home network only.** Traffic on your Wi-Fi is plain HTTP, so anyone on the same network could read it. The API key and rate limit still apply. Only the API listens on the Wi-Fi address; Qdrant, Postgres and Valkey stay on `127.0.0.1`. Use HTTPS before running it anywhere else.

## Built for old phones and weak signal

From [the plan](../docs/MASTER_PLAN.md#hard-conditions-old-cameras-and-weak-networks):

- Each photo is shrunk to 1024 px on its longest side and compressed to JPEG (about 100–200 KB) before upload. A small photo from an old camera is never enlarged.
- Each attempt waits up to 45 s. A dropped connection, a timeout or a server error is retried twice, after 1.5 s and then 3 s. A refused request (wrong key, bad photo, too many scans) is not retried, and the user is told why.
- A **Light** button switches on the torch for dark rooms.
- **Portrait** and **Landscape** buttons (top right) change the frame to fit a tall or a wide artwork. Only what's inside the frame is sent. **Auto**, a frame that fits itself to the artwork, needs a development build (#51).
- **Wait for signal:** if a scan still fails for lack of signal, the photo is kept in the app's private folder and sent when the phone is back online or the app is reopened. A banner shows how many are waiting, and each finished scan can be opened. At most 5 photos are kept, each for at most 24 hours, and each is deleted once scanned. A refused key, a bad photo or too many scans are never kept.
- **Small result images:** the result shows a 600 px copy first (about 60 KB). **View full size** loads the original.
- Still to come: capture help for old cameras (#47).

## Feature switches

Each weak-network feature can be turned off without a code change. Copy `.env.example` to `mobile/.env`, set a switch to `false`, and restart `npx expo start`:

| Switch | Off means |
|---|---|
| `EXPO_PUBLIC_OFFLINE_QUEUE` | A scan that fails for lack of signal just shows the error |
| `EXPO_PUBLIC_SMALL_IMAGES` | Results load the full original straight away |
| `EXPO_PUBLIC_FRAME_MODES` | One fixed frame, with no Portrait / Landscape buttons |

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
| `src/frameModes.ts`, `src/screens/FrameModePicker.tsx` | Portrait and Landscape frames |
| `src/screens/` | Settings, camera, result |
