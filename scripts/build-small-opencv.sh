#!/usr/bin/env bash
# Build OpenCV with only the parts the Android frame finder uses: core and imgproc (#490).
#
#   git clone --depth 1 --branch 4.11.0 https://github.com/opencv/opencv.git /tmp/opencv
#   scripts/build-small-opencv.sh /tmp/opencv /tmp/opencv-build
#
# Runs on macOS, needs Java 17 and the Android SDK as build-android-apk.sh does, and takes a few
# minutes. Settings follow the official 4.11.0 Android package (its getBuildInformation): same CPU
# features, Arm speed-ups (carotene, KleidiCV), TBB threads and 16 KB pages. For 64-bit ARM only, like
# the APK; without the library (an x86 emulator) the app uses its own finder.
#
# Writes into mobile/modules/frame-finder/android, to be committed: the library, the matching Java
# classes from the official package, and opencv.sha256 (checked by infra/tests/test_small_opencv.sh).
set -euo pipefail

SOURCE="$(cd "$1" && pwd)"
mkdir -p "$2"
BUILD="$(cd "$2" && pwd)"
MODULE="$(cd "$(dirname "$0")/../mobile/modules/frame-finder/android" && pwd)"
AAR_SHA256=c21ae9c7bb88795e7abefac74b83c458022298248b4ee72fbf62df7f085dbda7 # org.opencv:opencv:4.11.0 on Maven Central
COMMIT=31b0eeea0b44b370fd0712312df4214d4ae1b158 # tag 4.11.0
[[ "$(git -C "$SOURCE" rev-parse HEAD)" == "$COMMIT" ]] || { echo "SOURCE is not OpenCV 4.11.0 ($COMMIT)." >&2; exit 1; }
[[ -z "$(git -C "$SOURCE" status --porcelain --untracked-files=no)" ]] || { echo "SOURCE has changed files; use a fresh clone." >&2; exit 1; }
# The source's own date instead of today's, so building again gives the same library.
SOURCE_DATE_EPOCH="$(git -C "$SOURCE" log -1 --format=%ct)"
export SOURCE_DATE_EPOCH

export JAVA_HOME="${JAVA_HOME:-$(brew --prefix openjdk@17)/libexec/openjdk.jdk/Contents/Home}"
export PATH="$JAVA_HOME/bin:$PATH"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
NDK="$ANDROID_HOME/ndk/27.1.12297006"
TOOLS="$ANDROID_HOME/cmake/3.22.1/bin"
# Arm's speed-ups, which CMake's own downloader can fail to fetch; the hash is the one OpenCV pins.
KLEIDI_MD5=51a77b0185c2bac2a968a2163869b1ed
KLEIDI_SHA256=7ac74f74b4e7cd9cd6b4d9c77ec2aa6fcabd3271e61051efd8ac95c1a5a5fabb
KLEIDI="$SOURCE/.cache/kleidicv/$KLEIDI_MD5-kleidicv-0.3.0.tar.gz"
if [[ "$(md5 -q "$KLEIDI" 2>/dev/null)" != "$KLEIDI_MD5" ]]; then
  mkdir -p "$(dirname "$KLEIDI")"
  curl -fsSL -o "$KLEIDI" https://gitlab.arm.com/kleidi/kleidicv/-/archive/0.3.0/kleidicv-0.3.0.tar.gz
  [[ "$(md5 -q "$KLEIDI")" == "$KLEIDI_MD5" ]] || { echo "The KleidiCV download is not the expected file." >&2; exit 1; }
fi
echo "$KLEIDI_SHA256  $KLEIDI" | shasum -a 256 -c - >/dev/null
# The library is public: leave this computer's folder names out (macOS shows /private/tmp as /tmp too).
CLEAN=""
for folder in "$BUILD" "${BUILD#/private}" "$SOURCE" "${SOURCE#/private}"; do CLEAN+=" -ffile-prefix-map=$folder=opencv"; done
PAGES="-Wl,-z,max-page-size=16384"

"$TOOLS/cmake" -S "$SOURCE" -B "$BUILD" -G Ninja \
  -DCMAKE_MAKE_PROGRAM="$TOOLS/ninja" \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-24 -DANDROID_STL=c++_shared \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_SHARED_LINKER_FLAGS="$PAGES" -DCMAKE_C_FLAGS="$CLEAN" -DCMAKE_CXX_FLAGS="$CLEAN" \
  -DBUILD_LIST=core,imgproc,java,java_bindings_generator -DBUILD_SHARED_LIBS=OFF -DBUILD_FAT_JAVA_LIB=ON \
  -DBUILD_ANDROID_PROJECTS=OFF -DANDROID_PROJECTS_BUILD_TYPE=GRADLE -DBUILD_ANDROID_EXAMPLES=OFF -DBUILD_KOTLIN_EXTENSIONS=OFF \
  -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF -DBUILD_DOCS=OFF -DBUILD_opencv_apps=OFF \
  -DWITH_TBB=ON -DBUILD_TBB=ON -DWITH_OPENCL=OFF -DWITH_IPP=OFF -DWITH_PROTOBUF=OFF
if ! grep -q kleidicv "$BUILD/build.ninja"; then
  echo "KleidiCV is missing, so the library would be slower than the official one." >&2
  exit 1
fi

# OpenCV also keeps its build settings as text: leave out this computer's system, Python and folders.
find "$BUILD" -name version_string.inc -exec sed -i '' -e '/Python (for build)/d' -e 's#\(Host: *\)Darwin [^\\]*#\1macOS#' {} +
for folder in "$BUILD" "${BUILD#/private}" "$SOURCE" "${SOURCE#/private}" "$HOME"; do
  find "$BUILD" \( -name version_string.inc -o -name opencv_data_config.hpp \) -exec sed -i '' "s#$folder#...#g" {} +
done

# Low priority and four jobs: a full build otherwise takes over the whole Mac.
nice -n 15 "$TOOLS/ninja" -C "$BUILD" -j 4 opencv_java
LIBRARY="$MODULE/src/main/jniLibs/arm64-v8a/libopencv_java4.so"
mkdir -p "$(dirname "$LIBRARY")" "$MODULE/libs"
"$NDK"/toolchains/llvm/prebuilt/*/bin/llvm-strip --strip-unneeded -o "$LIBRARY" "$BUILD/jni/arm64-v8a/libopencv_java4.so"

# The Java side is the official one, without the camera views and the parts left out above.
curl -fsSL -o "$BUILD/opencv.aar" https://repo1.maven.org/maven2/org/opencv/opencv/4.11.0/opencv-4.11.0.aar
echo "$AAR_SHA256  $BUILD/opencv.aar" | shasum -a 256 -c - >/dev/null
rm -rf "${BUILD:?}/classes"
mkdir -p "$BUILD/classes"
unzip -qo "$BUILD/opencv.aar" classes.jar -d "$BUILD"
unzip -qo "$BUILD/classes.jar" 'org/opencv/core/*' 'org/opencv/imgproc/*' 'org/opencv/utils/*' \
  'org/opencv/android/OpenCVLoader.class' 'org/opencv/android/StaticHelper.class' -d "$BUILD/classes"
JAR="$MODULE/libs/opencv-4.11.0-core-imgproc.jar"
rm -f "$JAR"
# Fixed dates and order, so the same input always gives the same file.
(cd "$BUILD/classes" && find . -type f -exec touch -t 202501090000 {} + && find org -type f | LC_ALL=C sort | TZ=UTC zip -qX "$JAR" -@)
(cd "$MODULE" && shasum -a 256 src/main/jniLibs/arm64-v8a/libopencv_java4.so libs/opencv-4.11.0-core-imgproc.jar | tee opencv.sha256)
