#!/usr/bin/env bash
# Test scripts/build-ios-ipa.sh (#288): it must publish only a real app, and never with a plain-http
# server built in. npx, pod and xcodebuild are stubbed, and the script runs in a throwaway copy of
# the repo layout. Run: bash infra/tests/test_ios_ipa.sh
set -euo pipefail

here="$(cd "$(dirname "$0")/../.." && pwd)"
top=$(mktemp -d)
trap 'rm -rf -- "$top"' EXIT
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

setup() { # each case gets its own fresh folder; $1 is what the stub build makes
  work=$(mktemp -d "$top/case.XXXXXX")
  mkdir -p "$work/repo/scripts" "$work/repo/mobile" "$work/repo/website/data" "$work/bin"
  cp "$here/scripts/build-ios-ipa.sh" "$work/repo/scripts/"
  echo 'EXPO_PUBLIC_API_URL=https://artlens.example.org' > "$work/repo/mobile/.env"
  echo '{"expo":{"version":"1.2.3"}}' > "$work/repo/mobile/app.json"
  echo "${1:-app}" > "$work/makes"
  echo "${2:-16.4}" > "$work/min_ios"
  echo "${3:-false}" > "$work/ats"

  # npx expo prebuild: records the server it was given, as the build would build it in.
  cat > "$work/bin/npx" <<EOF
#!/usr/bin/env bash
mkdir -p ios
echo "\$EXPO_PUBLIC_API_URL" > "$work/built_url"
EOF
  cat > "$work/bin/pod" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  # xcodebuild: makes the app in -derivedDataPath, as asked by $work/makes.
  cat > "$work/bin/xcodebuild" <<EOF
#!/usr/bin/env bash
for arg in "\$@"; do [[ "\$arg" == CODE_SIGNING_ALLOWED=NO ]] && unsigned=1; done
[[ -n "\${unsigned:-}" ]] || { echo "asked to sign" >&2; exit 1; }
while [[ \$# -gt 0 ]]; do [[ "\$1" == -derivedDataPath ]] && data="\$2"; shift; done
makes=\$(cat "$work/makes")
[[ "\$makes" == fail ]] && { echo "build failed" >&2; exit 65; }
[[ "\$makes" == nothing ]] && exit 0
app="\$data/Build/Products/Release-iphoneos/ArtLens.app"
mkdir -p "\$app"
printf 'binary' > "\$app/ArtLens"
[[ "\$makes" == app ]] && chmod +x "\$app/ArtLens"
python3 -c 'import plistlib, sys; v = sys.argv[2]; plistlib.dump({"CFBundleExecutable": "ArtLens", "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": sys.argv[3] == "true"}, **({"MinimumOSVersion": v} if v != "none" else {})}, open(sys.argv[1], "wb"))' \
  "\$app/Info.plist" "\$(cat "$work/min_ios")" "\$(cat "$work/ats")"
EOF
  chmod +x "$work/bin/"*
}

build() {
  (cd "$work" && PATH="$work/bin:$PATH" bash "$work/repo/scripts/build-ios-ipa.sh") >"$work/out" 2>&1
}

published() { [[ -e "$work/repo/website/downloads/ArtLens.ipa" || -e "$work/repo/website/data/ios.json" ]]; }

expect_refused() { # name, the reason it must give
  if build; then fail "$1: build succeeded"; fi
  if published; then fail "$1: files were written"; fi
  grep -qF "$2" "$work/out" || fail "$1: not refused for the right reason: $(tail -n 1 "$work/out")"
}

# 1. A real app: publishes the .ipa (Payload/ArtLens.app) and its details.
setup
if build; then
  ipa="$work/repo/website/downloads/ArtLens.ipa"
  size=$(wc -c < "$ipa" | tr -d ' ')
  sha=$(shasum -a 256 "$ipa" | cut -d' ' -f1)
  json=$(cat "$work/repo/website/data/ios.json")
  [[ "$json" == "{\"version\":\"1.2.3\",\"size\":$size,\"sha256\":\"$sha\",\"min_ios\":\"16.4\",\"date\":\"$(date -u +%F)\"}" ]] \
    || fail "real app: ios.json is $json"
  [[ "$(cat "$work/built_url")" == https://artlens.example.org ]] || fail "real app: built with $(cat "$work/built_url")"
  unzip -l "$ipa" | grep -q " Payload/ArtLens.app/ArtLens$" || fail "real app: no Payload/ArtLens.app/ArtLens in the .ipa"
else
  fail "real app: build refused: $(cat "$work/out")"
fi

# 2. The build fails, 3. makes no app, 4. makes an app without an executable.
setup fail; expect_refused "build failed" "build failed"
setup nothing; expect_refused "no app" "no ArtLens.app with an executable"
setup not-executable; expect_refused "no executable" "no ArtLens.app with an executable"

# 5. No minimum iOS version, and 6. a malformed one.
setup app none; expect_refused "no minimum iOS" "Could not read the minimum iOS"
setup app 'x; rm' ; expect_refused "malformed minimum iOS" "Could not read the minimum iOS"
setup app 16.4 true; expect_refused "plain http allowed in the app" "allows plain-http connections"

# 9. A version that is not x.y.z, and 10. a broken app.json: an earlier published pair is left as it was.
for case in bad-version broken-json; do
  setup
  mkdir -p "$work/repo/website/downloads"
  echo old-ipa > "$work/repo/website/downloads/ArtLens.ipa"
  echo '{"old":true}' > "$work/repo/website/data/ios.json"
  if [[ $case == bad-version ]]; then echo '{"expo":{"version":"1.2"}}' > "$work/repo/mobile/app.json"; else echo '{' > "$work/repo/mobile/app.json"; fi
  if build; then fail "$case: build succeeded"; fi
  if [[ $case == bad-version ]]; then grep -q "not x.y.z" "$work/out" || fail "$case: not refused for the version"; fi
  [[ "$(cat "$work/repo/website/downloads/ArtLens.ipa")" == old-ipa ]] || fail "$case: the published .ipa was replaced"
  [[ "$(cat "$work/repo/website/data/ios.json")" == '{"old":true}' ]] || fail "$case: ios.json was replaced"
done

# 7. A server that isn't https, and 8. no server at all.
setup; echo 'EXPO_PUBLIC_API_URL=http://192.168.1.20:8000' > "$work/repo/mobile/.env"
expect_refused "plain http server" "needs EXPO_PUBLIC_API_URL=https"
setup; : > "$work/repo/mobile/.env"
expect_refused "no server" "needs EXPO_PUBLIC_API_URL=https"
# 12. An https line followed by an http one (Expo uses the last), and 13. http set in the environment.
setup; printf 'EXPO_PUBLIC_API_URL=https://artlens.example.org\nEXPO_PUBLIC_API_URL=http://192.168.1.20:8000\n' > "$work/repo/mobile/.env"
expect_refused "http after https in .env" "needs EXPO_PUBLIC_API_URL=https"
setup; EXPO_PUBLIC_API_URL=http://192.168.1.20:8000 expect_refused "http in the environment" "needs EXPO_PUBLIC_API_URL=https"
# 14. https in the environment wins over the file, and is what the app is built with.
setup; echo 'EXPO_PUBLIC_API_URL=https://file.example.org' > "$work/repo/mobile/.env"
if EXPO_PUBLIC_API_URL=https://env.example.org build; then
  [[ "$(cat "$work/built_url")" == https://env.example.org ]] || fail "environment server: built with $(cat "$work/built_url")"
else
  fail "environment server: refused: $(tail -n 1 "$work/out")"
fi

# DSN gate (#405): a DSN in .env or the environment is refused without ARTLENS_PRIVACY_READY=1,
# allowed with it, and an empty DSN builds as before.
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1' >> "$work/repo/mobile/.env"
expect_refused "DSN in .env" "before #405"
setup; EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1 expect_refused "DSN in the environment" "before #405"
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=https://abcdef0123456789abcd@app.glitchtip.com/1' >> "$work/repo/mobile/.env"
ARTLENS_PRIVACY_READY=1 build || fail "DSN with ARTLENS_PRIVACY_READY=1: refused: $(tail -n 1 "$work/out")"
setup; echo 'EXPO_PUBLIC_GLITCHTIP_DSN=' >> "$work/repo/mobile/.env"
build || fail "empty DSN: refused: $(tail -n 1 "$work/out")"

if ((failures)); then
  echo "$failures failure(s)"
  exit 1
fi
echo "test_ios_ipa: all passed"
