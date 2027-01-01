#!/usr/bin/env bash
# Test scripts/build-android-apk.sh (#273), the release gate: it must refuse to publish unless the
# APK is signed by the pinned key. npx, gradlew, zipalign, apksigner and security are stubbed,
# and the script runs in a throwaway copy of the repo layout.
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

if ((failures)); then
  echo "$failures failure(s)"
  exit 1
fi
echo "test_android_apk: all passed"
