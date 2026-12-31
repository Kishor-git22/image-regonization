/* global describe, it, expect, __dirname */
const fs = require('fs');
const path = require('path');

const android = path.join(__dirname, '../../modules/frame-finder/android');
const gradle = fs.readFileSync(path.join(android, 'build.gradle'), 'utf8');

describe("the Android frame finder's OpenCV", () => {
  it('is pinned to 4.11.0: safe on CPUs without SVE and 16 KB page-aligned (re-test on an SVE-less device before changing)', () => {
    // 4.14.0 crashed the app on load (SIGILL, SVE instruction rdvl) on an emulator without SVE;
    // 4.10.0 is safe but 4 KB aligned, which Google Play rejects for Android 15+.
    // Our own small build (#490); infra/tests/test_small_opencv.sh checks its files and alignment.
    const library = fs.readFileSync(path.join(android, 'src/main/jniLibs/arm64-v8a/libopencv_java4.so'), 'latin1');
    const versions = [...library.matchAll(/General configuration for OpenCV ([\d.]+)/g)].map((m) => m[1]);
    expect(versions).toEqual(['4.11.0']);
  });

  it('is the only extra native library: no telemetry or analytics dependency', () => {
    const declared = [...gradle.matchAll(/^\s*(?:implementation|api|runtimeOnly)\b\s*(.+)$/gm)].map((m) => m[1]);
    const extra = declared.filter((dep) => !dep.startsWith('"com.facebook.react') && !dep.startsWith('project('));
    expect(extra).toEqual(['files("libs/opencv-4.11.0-core-imgproc.jar")']);
  });
});
