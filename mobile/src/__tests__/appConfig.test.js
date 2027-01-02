/* global describe, beforeAll, it, expect, __dirname */
// Plain JavaScript: it runs Expo's own config tool in Node, and the app's TypeScript setup has no Node types.
const { execFileSync } = require('child_process');
const { readdirSync, readFileSync } = require('fs');
const { join } = require('path');

const SRC = join(__dirname, '..');

/**
 * The Android project files (manifest, Gradle settings) the app is built with, as Expo's config plugins produce it.
 * Regression for #133: the photo picker's `cameraPermission: false` added a rule that
 * removed the app's own camera permission, so Android phones could never open the camera.
 */
function androidConfig() {
  const out = execFileSync('npx', ['expo', 'config', '--type', 'introspect', '--json'], {
    cwd: join(__dirname, '..', '..'),
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  return JSON.parse(out)._internal.modResults.android;
}

describe('the Android build', () => {
  let permissions;
  let application;
  let gradle;
  beforeAll(() => {
    const android = androidConfig();
    const manifest = android.manifest.manifest;
    gradle = android.gradleProperties;
    permissions = manifest['uses-permission'] ?? [];
    application = manifest.application?.[0];
  }, 120_000);

  const rule = (name) => permissions.find((p) => p.$['android:name'] === name);

  it('keeps the camera permission, so the camera can open', () => {
    expect(rule('android.permission.CAMERA')).toBeDefined();
    expect(rule('android.permission.CAMERA').$['tools:node']).not.toBe('remove');
  });

  it('allows no plain-HTTP traffic in the release manifest (only debug builds may)', () => {
    // A guard for #162: plain HTTP must stay limited to the debug manifests.
    expect(application).toBeDefined();
    expect(application.$['android:usesCleartextTraffic'] ?? 'false').toBe('false');
  });

  it.each([
    ['expo.useLegacyPackaging', 'true'],
    ['android.enableShrinkResourcesInReleaseBuilds', 'true'],
    ['expo.gif.enabled', 'false'],
  ])('keeps the download small with %s=%s (#490)', (key, value) => {
    // Expo starts from an android/ folder left by an earlier build, so check the plugin is listed too.
    expect(require('../../app.json').expo.plugins).toContain('./plugins/smallerApk');
    expect(gradle.filter((item) => item.key === key).map((item) => item.value)).toEqual([value]);
  });

  it('ships only the icon font it uses (#490)', () => {
    // Importing from the package's index bundles all 19 icon fonts, about 2 MB.
    const files = ['../App.tsx', ...readdirSync(SRC, { recursive: true }).filter((name) => /\.tsx?$/.test(name))];
    const wide = files.filter((name) => /from '@expo\/vector-icons'/.test(readFileSync(join(SRC, name), 'utf8')));
    expect(files.length).toBeGreaterThan(20);
    expect(wide).toEqual([]);
  });

  it('starts with the ArtLens easel on the colour of the app', () => {
    const { plugins, icon, android, web } = require('../../app.json').expo;
    const [, start] = plugins.find((plugin) => plugin[0] === 'expo-splash-screen');
    expect(start).toMatchObject({ image: './assets/splash-icon.png', backgroundColor: require('../theme').colors.wall });
    const { foregroundImage, backgroundImage, monochromeImage } = android.adaptiveIcon;
    for (const picture of [icon, web.favicon, start.image, foregroundImage, backgroundImage, monochromeImage]) {
      const png = readFileSync(join(SRC, '..', picture));
      expect(png.subarray(1, 4).toString()).toBe('PNG');
      expect(png.readUInt32BE(16)).toBe(png.readUInt32BE(20)); // square
    }
  });

  it('still asks for no microphone', () => {
    const microphone = rule('android.permission.RECORD_AUDIO');
    expect(microphone === undefined || microphone.$['tools:node'] === 'remove').toBe(true);
  });
});
