#!/usr/bin/env bash
# Test scripts/build-android-apk.sh (#273), the release gate: it must refuse to publish unless the
# APK is signed by the pinned key. npx, gradlew, zipalign, apksigner and security are stubbed,
# and the script runs in a throwaway copy of the repo layout.
# Also checks the APK that is really published, website/downloads/ArtLens.apk (#490).
# Run: bash infra/tests/test_android_apk.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/../.." && pwd)"
top=$(mktemp -d)
trap 'rm -rf -- "$top"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

PIN="605d1e70684b43a68ae7bb0581c77704d7b2cb989b9843850ed60c3481876098"
OTHER="fac61745dc0903786fb9ede62a962b399f7348f0bb6f899b8332667591033b9c"

setup() { # each case gets its own fresh folder
  work=$(mktemp -d "$top/case.XXXXXX")
  mkdir -p "$work/repo/scripts" "$work/repo/mobile" "$work/repo/website/data" "$work/home/.artlens" \
    "$work/sdk/build-tools/37.0.0" "$work/bin" "$work/java/bin"
  cp "$here/scripts/build-android-apk.sh" "$work/repo/scripts/"
  echo 'EXPO_PUBLIC_API_URL=https://artlens.example.org' > "$work/repo/mobile/.env"
  echo "$PIN" > "$work/repo/mobile/release-cert.sha256"
  echo '{"expo":{"version":"1.2.3"}}' > "$work/repo/mobile/app.json"
  echo key > "$work/home/.artlens/artlens-release.jks"
  echo "$PIN" > "$work/signer"

  # npx expo prebuild: makes android/ with a gradlew that "builds" a small zip-like APK.
  cat > "$work/bin/npx" <<'EOF'
#!/usr/bin/env bash
mkdir -p android
cat > android/gradlew <<'G'
#!/usr/bin/env bash
mkdir -p app/build/outputs/apk/release
printf 'PK\003\004fake-apk' > app/build/outputs/apk/release/app-release.apk
[[ -n "${FAKE_NO_MAP:-}" ]] || { mkdir -p app/build/outputs/mapping/release; echo 'a.b -> c' > app/build/outputs/mapping/release/mapping.txt; }
[[ -z "${FAKE_APK_BYTES:-}" ]] || head -c "$FAKE_APK_BYTES" /dev/zero > app/build/outputs/apk/release/app-release.apk
G
chmod +x android/gradlew
EOF
  cat > "$work/bin/security" <<'EOF'
#!/usr/bin/env bash
echo test-password
EOF
  cat > "$work/sdk/build-tools/37.0.0/zipalign" <<'EOF'
#!/usr/bin/env bash
cp "${@: -2:1}" "${@: -1}"
EOF
  cat > "$work/sdk/build-tools/37.0.0/apksigner" <<EOF
#!/usr/bin/env bash
if [[ "\$1" == sign ]]; then
  [[ "\$ARTLENS_KS_PASS" == test-password ]] || { echo "no password" >&2; exit 1; }
  cp "\${@: -1}" "\${@: -2:1}"  # sign ... --out OUT IN
else
  echo "V2 Signer: certificate DN: CN=ArtLens"
  echo "V2 Signer: certificate SHA-256 digest: \$(cat "$work/signer")"
fi
EOF
  chmod +x "$work/bin/"* "$work/sdk/build-tools/37.0.0/"*
}

build() {
  (cd "$work" && HOME="$work/home" JAVA_HOME="$work/java" ANDROID_HOME="$work/sdk" PATH="$work/bin:$PATH" \
    bash "$work/repo/scripts/build-android-apk.sh") >"$work/out" 2>&1
}

published() { [[ -e "$work/repo/website/downloads/ArtLens.apk" || -e "$work/repo/website/data/android.json" ]]; }

expect_refused() { # name
  if build; then fail "$1: build succeeded"; fi
  if published; then fail "$1: files were written"; fi
}

# 1. Signed by the pinned key: publishes the APK and its details.
setup
if build; then
  apk="$work/repo/website/downloads/ArtLens.apk"
  size=$(wc -c < "$apk" | tr -d ' ')
  sha=$(shasum -a 256 "$apk" | cut -d' ' -f1)
  json=$(cat "$work/repo/website/data/android.json")
  [[ "$json" == "{\"version\":\"1.2.3\",\"size\":$size,\"sha256\":\"$sha\",\"date\":\"$(date -u +%F)\"}" ]] \
    || fail "matching key: android.json is $json"
  grep -q "test-password" "$work/out" && fail "matching key: the password was printed"
  [[ "$(cat "$work/home/.artlens/android-maps/ArtLens-1.2.3-${sha:0:12}.txt")" == 'a.b -> c' ]] || fail "matching key: the name map was not kept (#404)"
else
  fail "matching key: build refused: $(cat "$work/out")"
fi

# Building the same version again keeps the name map of the APK already given out (#404).
FAKE_APK_BYTES=2000 build || fail "same version again: refused: $(tail -n 1 "$work/out")"
maps=("$work/home/.artlens/android-maps/"ArtLens-1.2.3-*.txt)
[[ ${#maps[@]} == 2 ]] || fail "same version again: ${#maps[@]} name map(s) kept, not 2"

# A build without a name map is still published, and says so (#404).
setup
FAKE_NO_MAP=1 build || fail "no name map: refused: $(tail -n 1 "$work/out")"
grep -q "No name map" "$work/out" || fail "no name map: no warning"

# 2. Signed by another key.
setup; echo "$OTHER" > "$work/signer"
expect_refused "other key"
grep -q "not the pinned release key" "$work/out" || fail "other key: no clear message"

# 3. Fingerprint can't be read from apksigner.
setup; : > "$work/signer"
expect_refused "unreadable fingerprint"

# 4. Pinned fingerprint empty, and 5. malformed (and then both sides empty).
setup; : > "$work/repo/mobile/release-cert.sha256"
expect_refused "empty pin"
setup; echo "$PIN" | tr a-f A-F > "$work/repo/mobile/release-cert.sha256"
expect_refused "uppercase pin"
setup; : > "$work/repo/mobile/release-cert.sha256"; : > "$work/signer"
expect_refused "both fingerprints empty"

# 6. No signing key, and 7. a server that isn't https.
setup; rm "$work/home/.artlens/artlens-release.jks"
expect_refused "no key"
setup; echo 'EXPO_PUBLIC_API_URL=http://192.168.1.20:8000' > "$work/repo/mobile/.env"
expect_refused "plain http server"

# Size limit (#490): exactly at the limit is published, one byte more is refused.
setup; FAKE_APK_BYTES=30000000 build || fail "at the size limit: refused: $(tail -n 1 "$work/out")"
setup; FAKE_APK_BYTES=30000001 expect_refused "over the size limit"
grep -q "over the limit of 30000000" "$work/out" || fail "over the size limit: no clear message"

# DSN gate (#405): a DSN in the environment or in any file Expo loads for a release build is refused
# without ARTLENS_PRIVACY_READY=1, allowed with it, and an empty DSN builds as before.
for file in .env .env.local .env.production .env.production.local; do
  setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1' >> "$work/repo/mobile/$file"
  expect_refused "DSN in $file"
  grep -qF "before #405" "$work/out" || fail "DSN in $file: wrong reason"
  grep -qF "mobile/$file, or" "$work/out" || fail "DSN in $file: the message doesn't name the file"
  grep -qF "abcdef0123456789abcd" "$work/out" && fail "DSN in $file: the value was printed"
  ARTLENS_PRIVACY_READY=1 build || fail "DSN in $file with ARTLENS_PRIVACY_READY=1: refused: $(tail -n 1 "$work/out")"
done
# Other ways to write it that Expo accepts too.
setup; echo '  export EXPO_PUBLIC_GLITCHTIP_DSN = "https://abcdef0123456789abcd@app.glitchtip.com/1" # app' > "$work/repo/mobile/.env.local"
expect_refused "DSN with export and spaces"
grep -qF "before #405" "$work/out" || fail "DSN with export and spaces: wrong reason"
for end in '\n' '\r\n'; do
  setup; printf '\xef\xbb\xbfEXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1%b' "$end" > "$work/repo/mobile/.env.local"
  expect_refused "DSN behind a byte order mark"
  grep -qF "before #405" "$work/out" || fail "DSN behind a byte order mark: wrong reason"
done
# The same name twice in one file, once behind a byte order mark: refused, whichever of them Expo takes.
setup; printf '\xef\xbb\xbfEXPO_PUBLIC_GLITCHTIP_DSN=\nEXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1\n' > "$work/repo/mobile/.env.local"
expect_refused "DSN after an empty one behind a byte order mark"
# Files Expo doesn't load for a release build don't count.
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1' > "$work/repo/mobile/.env.development.local"
build || fail "DSN in .env.development.local: refused: $(tail -n 1 "$work/out")"
# A file that can't be read is never taken as "no DSN".
setup; mkdir "$work/repo/mobile/.env.local"
expect_refused "unreadable .env.local"
grep -qF "Could not check" "$work/out" || fail "unreadable .env.local: wrong reason"
setup; EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1 expect_refused "DSN in the environment"
grep -qF "before #405" "$work/out" || fail "DSN in the environment: wrong reason"
grep -qF "abcdef0123456789abcd" "$work/out" && fail "DSN in the environment: the value was printed"
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=""  # off' | tee "$work/repo/mobile/.env.production" >> "$work/repo/mobile/.env"
build || fail "empty DSN: refused: $(tail -n 1 "$work/out")"
grep -qF "Error reports in this build: off" "$work/out" || fail "empty DSN: the build doesn't say that reports are off"

# The other way round (#405): ARTLENS_PRIVACY_READY=1 asks for a build with error reports. One that would
# send none, because the app ignores a missing or wrong DSN without a word, is refused.
GOOD='https://abcdef0123456789abcd@app.glitchtip.com/1'
expect_no_reports() { # name
  ARTLENS_PRIVACY_READY=1 expect_refused "$1"
  grep -qF "would send none" "$work/out" || fail "$1: wrong reason: $(tail -n 1 "$work/out")"
  grep -qF "abcdef0123456789abcd" "$work/out" && fail "$1: the value was printed"
  return 0
}
setup; expect_no_reports "reports asked for, no DSN"
for bad in '' 'http://abcdef0123456789abcd@app.glitchtip.com/1' 'https://abcdef0123456789abcd@glitchtip.example.org/1' \
  'https://abcdef0123456789abcd@app.glitchtip.com/' 'https://abcdef0123456789abcd@app.glitchtip.com/1/x'; do
  setup; echo "EXPO_PUBLIC_GLITCHTIP_DSN=$bad" >> "$work/repo/mobile/.env"
  expect_no_reports "reports asked for, wrong DSN (${bad##*@})"
done
# Expo takes the environment first, even when empty, and then the files in this order.
setup; echo "EXPO_PUBLIC_GLITCHTIP_DSN=$GOOD" >> "$work/repo/mobile/.env"
EXPO_PUBLIC_GLITCHTIP_DSN='' expect_no_reports "reports asked for, emptied in the environment"
setup; echo "EXPO_PUBLIC_GLITCHTIP_DSN=$GOOD" >> "$work/repo/mobile/.env"
echo 'EXPO_PUBLIC_GLITCHTIP_DSN=' > "$work/repo/mobile/.env.local"
expect_no_reports "reports asked for, emptied in .env.local"
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=' >> "$work/repo/mobile/.env"
echo "EXPO_PUBLIC_GLITCHTIP_DSN=$GOOD" > "$work/repo/mobile/.env.production"
ARTLENS_PRIVACY_READY=1 build || fail "DSN in .env.production over an empty one: refused: $(tail -n 1 "$work/out")"
grep -qF "Error reports in this build: on" "$work/out" || fail "good DSN: the build doesn't say that reports are on"
grep -qF "abcdef0123456789abcd" "$work/out" && fail "good DSN: the value was printed"
# With EXPO_NO_DOTENV Expo ignores the files, so the build would say "on" for an app that sends nothing.
setup; echo "EXPO_PUBLIC_GLITCHTIP_DSN=$GOOD" >> "$work/repo/mobile/.env"
EXPO_NO_DOTENV=1 ARTLENS_PRIVACY_READY=1 expect_refused "EXPO_NO_DOTENV"
grep -qF "EXPO_NO_DOTENV is set" "$work/out" || fail "EXPO_NO_DOTENV: wrong reason: $(tail -n 1 "$work/out")"
# The script's rule for a DSN must stay the app's own.
RULE="$(sed -n 's/^export const DSN = \(.*\);$/\1/p' "$here/mobile/src/errors.ts")"
if [[ -z "$RULE" ]] || ! grep -qF -- "$RULE" "$here/scripts/build-android-apk.sh"; then fail "the DSN rule differs from mobile/src/errors.ts"; fi

# The published APK (#490): not over the build script's own limit, and with the native libraries the
# app can't do without. Without OpenCV nothing crashes: the app just uses its slower JavaScript finder.
LIMIT="$(sed -nE 's/^MAX_BYTES=([0-9]+).*/\1/p' "$here/scripts/build-android-apk.sh")"
[[ "$LIMIT" =~ ^[0-9]+$ ]] || { echo "FAIL: no MAX_BYTES in scripts/build-android-apk.sh"; exit 1; }
LIBRARIES=(opencv_java4 ArtLensFrameFinder VisionCamera VisionCameraWorklets worklets NitroModules
  reactnative hermesvm appmodules c++_shared)

apk_problems() { # file: prints one line per problem, nothing if the APK is fine
  local size files library
  size="$(wc -c < "$1" | tr -d ' ')"
  ((size <= LIMIT)) || echo "$size bytes, over the limit of $LIMIT"
  files="$(unzip -Z1 "$1" 2>/dev/null)" || { echo "not a readable APK"; return; }
  for library in "${LIBRARIES[@]}"; do
    grep -qxF "lib/arm64-v8a/lib$library.so" <<< "$files" || echo "lib$library.so is missing"
  done
}

expect_problems() { # name, file, expected output
  local found
  found="$(apk_problems "$2")"
  [[ "$found" == "$3" ]] || fail "$1: expected '$3', got '$found'"
}

expect_problems "published APK" "$here/website/downloads/ArtLens.apk" ""

# The check itself, on small made-up APKs: each missing library, the size limit to the byte, a broken file.
fake="$top/fake"
mkdir -p "$fake/lib/arm64-v8a"
for library in "${LIBRARIES[@]}"; do echo x > "$fake/lib/arm64-v8a/lib$library.so"; done
pack() { (cd "$fake" && rm -f "$top/fake.apk" && zip -qrX0 "$top/fake.apk" . "$@"); }
for library in "${LIBRARIES[@]}"; do
  pack -x "lib/arm64-v8a/lib$library.so"
  expect_problems "without $library" "$top/fake.apk" "lib$library.so is missing"
done
echo > "$fake/padding" && pack
padding=$((LIMIT - $(wc -c < "$top/fake.apk") + 1))
head -c "$padding" /dev/zero > "$fake/padding" && pack
expect_problems "exactly at the limit" "$top/fake.apk" ""
head -c "$((padding + 1))" /dev/zero > "$fake/padding" && pack
expect_problems "one byte over the limit" "$top/fake.apk" "$((LIMIT + 1)) bytes, over the limit of $LIMIT"
echo "not an APK" > "$top/broken.apk"
expect_problems "broken file" "$top/broken.apk" "not a readable APK"

if ((failures)); then
  echo "$failures failure(s)"
  exit 1
fi
echo "test_android_apk: all passed"
