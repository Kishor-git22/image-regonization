#!/usr/bin/env bash
# One-time: create the ArtLens Android signing key (#273).
#
#   scripts/android-key.sh
#
# - Key file: ~/.artlens/artlens-release.jks (never in the repo).
# - Password: random, kept in the macOS Keychain (service "artlens-android-release"); never printed.
# - Both are also stored as GitHub Actions secrets (ANDROID_KEYSTORE_BASE64, ANDROID_KEYSTORE_PASSWORD)
#   for a later release workflow, piped straight into `gh secret set`.
# - Run again to re-upload the secrets: an existing key is never replaced.
# - Prints only the certificate's public SHA-256 fingerprint: put it in mobile/release-cert.sha256.
#
# Every update must be signed with this same key. Back up the file and the password.
set -euo pipefail

KEYSTORE="${HOME}/.artlens/artlens-release.jks"
SERVICE="artlens-android-release"
ALIAS="artlens"
export JAVA_HOME="${JAVA_HOME:-$(brew --prefix openjdk@17)/libexec/openjdk.jdk/Contents/Home}"
KEYTOOL="${JAVA_HOME}/bin/keytool"

gh auth status >/dev/null 2>&1 || { echo "Log in to GitHub first (gh auth login): the key is stored as repo secrets." >&2; exit 1; }

if [[ -e "$KEYSTORE" ]]; then
  # Never replace the key (updates need the same one); just (re)upload it to GitHub.
  echo "Key already at $KEYSTORE: keeping it and uploading it to GitHub secrets again." >&2
else
  mkdir -p "$(dirname "$KEYSTORE")"
  chmod 700 "$(dirname "$KEYSTORE")"
  PASSWORD="$(openssl rand -base64 32 | tr -d '/+=\n' | cut -c1-32)"
  # Through stdin, so the password never appears in the process list.
  printf 'add-generic-password -U -a "%s" -s "%s" -w "%s"\n' "$USER" "$SERVICE" "$PASSWORD" | security -i >/dev/null
  unset PASSWORD
  ARTLENS_KS_PASS="$(security find-generic-password -a "$USER" -s "$SERVICE" -w)" "$KEYTOOL" -genkeypair -noprompt \
    -keystore "$KEYSTORE" -storetype PKCS12 -alias "$ALIAS" \
    -keyalg RSA -keysize 4096 -validity 10950 \
    -dname "CN=ArtLens, O=ArtLens" \
    -storepass:env ARTLENS_KS_PASS -keypass:env ARTLENS_KS_PASS >/dev/null
  chmod 600 "$KEYSTORE"
fi

base64 -i "$KEYSTORE" | tr -d '\n' | gh secret set ANDROID_KEYSTORE_BASE64
security find-generic-password -a "$USER" -s "$SERVICE" -w | tr -d '\n' | gh secret set ANDROID_KEYSTORE_PASSWORD

ARTLENS_KS_PASS="$(security find-generic-password -a "$USER" -s "$SERVICE" -w)" \
  "$KEYTOOL" -list -v -keystore "$KEYSTORE" -alias "$ALIAS" -storepass:env ARTLENS_KS_PASS \
  | awk -F': ' '/SHA256:/ {gsub(":", "", $2); print tolower($2); exit}'
