#!/usr/bin/env bash
# Build the unsigned ArtLens iPhone app (.ipa) for the website's "iPhone (advanced)" download (#288).
# Runs on macOS with Xcode and CocoaPods.
#
#   make ios-ipa
#
# The .ipa is NOT signed: no Apple account is used. Each user signs it with their own Apple ID
# through AltStore or SideStore when they install it.
# Needs mobile/.env with EXPO_PUBLIC_API_URL (the server built into the app, https only).
#
# Writes website/downloads/ArtLens.ipa and website/data/ios.json (version, size, SHA-256, minimum iOS).
# Refuses to publish if the build has no app, or the app has no executable.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MOBILE="$ROOT/mobile"
OUT_IPA="$ROOT/website/downloads/ArtLens.ipa"
OUT_JSON="$ROOT/website/data/ios.json"

# The value the app is built with: one already in the environment wins, else the last line in .env
# (as Expo reads it). Exported, so the build uses exactly the value checked here.
FROM_FILE="$(grep '^EXPO_PUBLIC_API_URL=' "$MOBILE/.env" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\"'" || true)"
export EXPO_PUBLIC_API_URL="${EXPO_PUBLIC_API_URL:-$FROM_FILE}"
# The Sentry SDK (#388) must never upload source maps or debug files from a build: no token is used.
export SENTRY_DISABLE_AUTO_UPLOAD=true SENTRY_DISABLE_NATIVE_DEBUG_UPLOAD=true
# Error reporting (#388) may not ship until the privacy labels and in-app opt-out (#405) are done:
# a DSN (environment first, else the last line in .env, as Expo reads it) needs ARTLENS_PRIVACY_READY=1.
DSN_FROM_FILE="$(grep '^EXPO_PUBLIC_GLITCHTIP_DSN=' "$MOBILE/.env" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\"' " || true)"
if [[ -n "${EXPO_PUBLIC_GLITCHTIP_DSN:-$DSN_FROM_FILE}" && "${ARTLENS_PRIVACY_READY:-}" != 1 ]]; then
  echo "EXPO_PUBLIC_GLITCHTIP_DSN is set, but error reporting can't ship before #405 (privacy labels, opt-out)." >&2
  echo "Empty it in mobile/.env, or set ARTLENS_PRIVACY_READY=1 once #405 is done." >&2
  exit 1
fi
if [[ "$EXPO_PUBLIC_API_URL" != https://?* ]]; then
  echo "The app needs EXPO_PUBLIC_API_URL=https://… (the server built into it; set in mobile/.env)." >&2
  exit 1
fi

cd "$MOBILE"
# Regenerated every time, so app.json changes (version, icons, permissions) always reach the app.
npx expo prebuild --platform ios --clean --no-install
(cd ios && pod install)

WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT
xcodebuild -workspace ios/ArtLens.xcworkspace -scheme ArtLens -configuration Release \
  -sdk iphoneos -destination 'generic/platform=iOS' -derivedDataPath "$WORK/build" \
  CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" -quiet build

APP="$WORK/build/Build/Products/Release-iphoneos/ArtLens.app"
if [[ ! -d "$APP" || ! -x "$APP/ArtLens" ]]; then
  echo "The build made no ArtLens.app with an executable; not publishing." >&2
  exit 1
fi
MIN_IOS="$(python3 -I -c 'import plistlib, sys; print(plistlib.load(open(sys.argv[1], "rb")).get("MinimumOSVersion", ""))' "$APP/Info.plist" || true)"
if [[ ! "$MIN_IOS" =~ ^[0-9]+(\.[0-9]+)*$ ]]; then
  echo "Could not read the minimum iOS version ('$MIN_IOS'); not publishing." >&2
  exit 1
fi
# Plain-http connections must stay blocked (App Transport Security), whatever a dependency adds.
ATS="$(python3 -I -c 'import plistlib, sys; print(plistlib.load(open(sys.argv[1], "rb")).get("NSAppTransportSecurity", {}).get("NSAllowsArbitraryLoads", False))' "$APP/Info.plist" || echo unreadable)"
if [[ "$ATS" != False ]]; then
  echo "The app allows plain-http connections (NSAllowsArbitraryLoads: $ATS); not publishing." >&2
  exit 1
fi

mkdir -p "$WORK/ipa/Payload"
cp -R "$APP" "$WORK/ipa/Payload/"
(cd "$WORK/ipa" && zip -qry "$WORK/ArtLens.ipa" Payload)

VERSION="$(node -p "require('./app.json').expo.version")"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "app.json expo.version is '$VERSION', not x.y.z; not publishing." >&2
  exit 1
fi
SIZE="$(wc -c < "$WORK/ArtLens.ipa" | tr -d ' ')"
SHA="$(shasum -a 256 "$WORK/ArtLens.ipa" | cut -d' ' -f1)"
printf '{"version":"%s","size":%s,"sha256":"%s","min_ios":"%s","date":"%s"}\n' \
  "$VERSION" "$SIZE" "$SHA" "$MIN_IOS" "$(date -u +%F)" > "$WORK/ios.json"

# Everything is checked: only now replace the published pair, so the file and its checksum always match.
mkdir -p "$(dirname "$OUT_IPA")" "$(dirname "$OUT_JSON")"
cp "$WORK/ArtLens.ipa" "$OUT_IPA.new"
cp "$WORK/ios.json" "$OUT_JSON.new"
mv -f "$OUT_IPA.new" "$OUT_IPA"
mv -f "$OUT_JSON.new" "$OUT_JSON"
echo "ArtLens $VERSION: $OUT_IPA ($SIZE bytes, iOS $MIN_IOS+), sha256 $SHA"
