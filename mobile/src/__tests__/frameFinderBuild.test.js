/* global describe, it, expect, __dirname */
const fs = require('fs');
const path = require('path');

const gradle = fs.readFileSync(path.join(__dirname, '../../modules/frame-finder/android/build.gradle'), 'utf8');

describe("the Android frame finder's OpenCV", () => {
  it('is pinned to 4.11.0: safe on CPUs without SVE and 16 KB page-aligned (re-test on an SVE-less device before changing)', () => {
    // 4.14.0 crashed the app on load (SIGILL, SVE instruction rdvl) on an emulator without SVE;
    // 4.10.0 is safe but 4 KB aligned, which Google Play rejects for Android 15+.
    const versions = [...gradle.matchAll(/org\.opencv:opencv:([\d.]+)/g)].map((m) => m[1]);
    expect(versions).toEqual(['4.11.0']);
  });

  it('is the only extra native library: no telemetry or analytics dependency', () => {
    const extra = [...gradle.matchAll(/implementation\s+"([^"]+)"/g)].map((m) => m[1]).filter((dep) => !dep.startsWith('com.facebook.react'));
    expect(extra).toEqual(['org.opencv:opencv:4.11.0']);
  });
});
