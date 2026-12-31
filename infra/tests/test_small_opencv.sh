#!/usr/bin/env bash
# Check the committed OpenCV files of the Android frame finder (#490): exactly the ones
# scripts/build-small-opencv.sh made, small, and with every class the frame finder uses.
# Run: bash infra/tests/test_small_opencv.sh
set -euo pipefail

cd "$(dirname "$0")/../../mobile/modules/frame-finder/android"
failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }
LIBRARY=src/main/jniLibs/arm64-v8a/libopencv_java4.so
JAR=libs/opencv-4.11.0-core-imgproc.jar

shasum -a 256 -c opencv.sha256 >/dev/null || fail "a file differs from opencv.sha256; build both again"
[[ "$(wc -l < opencv.sha256 | tr -d ' ')" == 2 ]] || fail "opencv.sha256 must list both files"
(($(wc -c < "$LIBRARY") < 9000000)) || fail "the library is over 9 MB: is an unused OpenCV part back?"
# Android's own /data/local/tmp is fine; /tmp, /Users and /home come from the computer that built it.
# (Counted, not grep -q: that stops early, and pipefail would then hide what it found.)
leaked="$(LC_ALL=C tr '\0' '\n' < "$LIBRARY" | LC_ALL=C grep -acE '/Users/|/home/|/Documents/|\.venv|(^|[^l])/tmp/' || true)"
[[ "$leaked" == 0 ]] || fail "the library holds $leaked folder names of the computer that built it"
# Android phones with 16 KB memory pages (and Google Play) need every loaded part aligned to that.
python3 - "$LIBRARY" <<'PY' || fail "the library is not aligned to 16 KB pages"
import struct, sys
data = open(sys.argv[1], "rb").read()
start, = struct.unpack_from("<Q", data, 32)
size, count = struct.unpack_from("<HH", data, 54)
parts = [struct.unpack_from("<IIQQQQQQ", data, start + i * size) for i in range(count)]
loaded = [part[7] for part in parts if part[0] == 1]
sys.exit(not loaded or min(loaded) < 0x4000)
PY
! grep -q 'org.opencv:opencv' build.gradle || fail "the full OpenCV package is back in build.gradle"

classes="$(unzip -Z1 "$JAR")"
used="$(grep -ohE '^import org\.opencv\.[A-Za-z0-9_.]+' -r src/main/java | sed 's/import //; s#\.#/#g' | sort -u)"
[[ -n "$used" ]] || fail "found no OpenCV imports to check"
for class in $used; do
  grep -qx "$class.class" <<< "$classes" || fail "$class is used but is not in $JAR"
done

# The licences ask for their text to travel with the library; files in assets/ go into the APK.
LICENCES=src/main/assets/licenses/opencv.txt
for text in "SoftFloat" "Sun Microsystems" "Makoto Matsumoto" "Mario Klingemann" "Edward Rosten" "Apache License" "Carotene" "ITT Notify" "Neither the name of the Intel Corporation"; do
  grep -q "$text" "$LICENCES" || fail "$LICENCES lacks: $text"
done

((failures == 0)) && echo "all small OpenCV checks passed" || exit 1
