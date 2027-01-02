#!/usr/bin/env bash
# Build the signed ArtLens Android APK for the website's download button (#273).
# Runs on macOS (the key password is read from the Keychain with `security`).
#
#   make android-apk
#
# Needs: Java 17 (brew install openjdk@17), the Android SDK (~/Library/Android/sdk),
# mobile/.env with EXPO_PUBLIC_API_URL (the server built into the app), and the signing key
# from scripts/android-key.sh (file in ~/.artlens, password in the macOS Keychain).
#
# Writes website/downloads/ArtLens.apk and website/data/android.json (version, size, SHA-256), and keeps
# the build's name map in ~/.artlens/android-maps, which makes a crash report readable (#404).
# Refuses to finish if the APK isn't signed with the key pinned in mobile/release-cert.sha256,
# or is larger than MAX_BYTES (#490).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MOBILE="$ROOT/mobile"
KEYSTORE="${HOME}/.artlens/artlens-release.jks"
SERVICE="artlens-android-release"
export JAVA_HOME="${JAVA_HOME:-$(brew --prefix openjdk@17)/libexec/openjdk.jdk/Contents/Home}"
export PATH="$JAVA_HOME/bin:$PATH"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
# The Sentry SDK (#388) must never upload source maps or debug files from a build: no token is used.
export SENTRY_DISABLE_AUTO_UPLOAD=true SENTRY_DISABLE_NATIVE_DEBUG_UPLOAD=true
# Error reporting (#388) may not ship before the checklist in docs/store-privacy.md is done (#405):
# a DSN needs ARTLENS_PRIVACY_READY=1, whether it is in the environment or in any file Expo loads for a
# release build (@expo/env, mode "production"). Read with the same parser as Expo; only places are printed.
# And the other way round: with ARTLENS_PRIVACY_READY=1 the DSN that Expo will use must be one the app accepts
# (DSN in mobile/src/errors.ts), because the app turns reports off without a word for any other.
# With EXPO_NO_DOTENV Expo reads no .env file, so neither check below would see what ends up in the app.
if [[ -n "${EXPO_NO_DOTENV:-}" ]]; then
  echo "EXPO_NO_DOTENV is set, so the app would get nothing from mobile/.env. Unset it and build again." >&2
  exit 1
fi
DSN_CHECK="$(node -e '
  const { existsSync, readFileSync } = require("node:fs");
  const DSN = /^https:\/\/[A-Za-z0-9]{16,64}@app\.glitchtip\.com\/[0-9]{1,10}$/;
  // Expo trims the names too, so one behind a byte order mark ("UTF-8 with BOM") counts.
  const dsnsIn = (env) => Object.entries(env).filter(([name]) => name.trim() === "EXPO_PUBLIC_GLITCHTIP_DSN").map(([, value]) => value);
  // In the order Expo takes them: the first place that names it wins, even with an empty value.
  const files = [".env.production.local", ".env.local", ".env.production", ".env"].filter((name) => existsSync(process.argv[1] + "/" + name));
  const read = (name) => require("node:util").parseEnv(readFileSync(process.argv[1] + "/" + name, "utf8"));
  const places = [["the environment", dsnsIn(process.env)], ...files.map((name) => ["mobile/" + name, dsnsIn(read(name))])];
  const used = places.find(([, values]) => values.length)?.[1].at(-1) ?? "";
  console.log(DSN.test(used.trim()) ? "on" : "off");
  console.log(places.filter(([, values]) => values.some((value) => value.trim())).map(([place]) => place).join(", "));
' "$MOBILE")" || { echo "Could not check the .env files in mobile/ for EXPO_PUBLIC_GLITCHTIP_DSN; not building." >&2; exit 1; }
REPORTS="${DSN_CHECK%%$'\n'*}"
DSN_IN="${DSN_CHECK#"$REPORTS"}"
DSN_IN="${DSN_IN#$'\n'}"
if [[ "${ARTLENS_PRIVACY_READY:-}" != 1 && -n "$DSN_IN" ]]; then
  echo "EXPO_PUBLIC_GLITCHTIP_DSN is set, but error reporting can't ship before #405's checklist in docs/store-privacy.md is done." >&2
  echo "Empty it in $DSN_IN, or set ARTLENS_PRIVACY_READY=1 once it is." >&2
  exit 1
fi
if [[ "${ARTLENS_PRIVACY_READY:-}" == 1 && "$REPORTS" != on ]]; then
  echo "ARTLENS_PRIVACY_READY=1 asks for an app that sends error reports, but this one would send none:" >&2
  if [[ -z "$DSN_IN" ]]; then
    echo "EXPO_PUBLIC_GLITCHTIP_DSN is not set. Set it in mobile/.env, or build without ARTLENS_PRIVACY_READY." >&2
  else
    echo "EXPO_PUBLIC_GLITCHTIP_DSN is wrong, or emptied in a place that counts before $DSN_IN. Correct it there, or build without ARTLENS_PRIVACY_READY." >&2
  fi
  exit 1
fi
BUILD_TOOLS="$(find "$ANDROID_HOME/build-tools" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -1)"
OUT_APK="$ROOT/website/downloads/ArtLens.apk"
OUT_JSON="$ROOT/website/data/android.json"
MAX_BYTES=30000000 # visitors often download on mobile data

[[ -f "$KEYSTORE" ]] || { echo "No signing key at $KEYSTORE: run scripts/android-key.sh once." >&2; exit 1; }
grep -q '^EXPO_PUBLIC_API_URL=https://' "$MOBILE/.env" \
  || { echo "mobile/.env needs EXPO_PUBLIC_API_URL=https://… (the server built into the app)." >&2; exit 1; }

cd "$MOBILE"
# Regenerated every time, so app.json changes (version, icons, permissions) always reach the APK.
npx expo prebuild --platform android --clean --no-install
# Low priority and four workers: a full build otherwise takes over the whole Mac.
(cd android && ./gradlew --quiet --priority low --max-workers 4 assembleRelease -PreactNativeArchitectures=arm64-v8a)

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
"$BUILD_TOOLS/zipalign" -f -p 4 android/app/build/outputs/apk/release/app-release.apk "$WORK/aligned.apk"
ARTLENS_KS_PASS="$(security find-generic-password -a "$USER" -s "$SERVICE" -w)" \
  "$BUILD_TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-key-alias artlens \
  --ks-pass env:ARTLENS_KS_PASS --out "$WORK/ArtLens.apk" "$WORK/aligned.apk"

SIGNED_BY="$("$BUILD_TOOLS/apksigner" verify --print-certs "$WORK/ArtLens.apk" \
  | awk -F': ' '/certificate SHA-256 digest/ {print $NF; exit}')"
PINNED="$(tr -d '[:space:]' < "$MOBILE/release-cert.sha256")"
if [[ ! "$PINNED" =~ ^[0-9a-f]{64}$ || ! "$SIGNED_BY" =~ ^[0-9a-f]{64}$ ]]; then
  echo "Could not read the signing fingerprint (pinned: '$PINNED', APK: '$SIGNED_BY'); not publishing." >&2
  exit 1
fi
if [[ "$SIGNED_BY" != "$PINNED" ]]; then
  echo "The APK is signed by $SIGNED_BY, not the pinned release key; not publishing." >&2
  exit 1
fi

SIZE="$(wc -c < "$WORK/ArtLens.apk" | tr -d ' ')"
echo "Largest files in the APK (bytes in the download):"
unzip -v "$WORK/ArtLens.apk" 2>/dev/null | awk '$3 ~ /^[0-9]+$/ && NF >= 8 {print $3, $8}' | sort -rn | awk 'NR <= 10' || true
if ((SIZE > MAX_BYTES)); then
  echo "The APK is $SIZE bytes, over the limit of $MAX_BYTES; not publishing. See mobile/README.md." >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT_APK")"
cp "$WORK/ArtLens.apk" "$OUT_APK"
VERSION="$(node -p "require('./app.json').expo.version")"
SHA="$(shasum -a 256 "$OUT_APK" | cut -d' ' -f1)"
printf '{"version":"%s","size":%s,"sha256":"%s","date":"%s"}\n' "$VERSION" "$SIZE" "$SHA" "$(date -u +%F)" > "$OUT_JSON"
# Release builds shorten class names; without this file a crash in Kotlin code can't be read.
MAP="$MOBILE/android/app/build/outputs/mapping/release/mapping.txt"
if [[ -f "$MAP" ]]; then
  mkdir -p "$HOME/.artlens/android-maps"
  # Named after this APK as well, so building a version again keeps the map of the one already given out.
  cp "$MAP" "$HOME/.artlens/android-maps/ArtLens-$VERSION-${SHA:0:12}.txt"
else
  echo "No name map in this build: crash reports from Kotlin code will be hard to read." >&2
fi
echo "ArtLens $VERSION: $OUT_APK ($SIZE bytes), sha256 $SHA"
echo "Error reports in this build: $REPORTS"
echo "Before publishing, scan it: make android-scan"
