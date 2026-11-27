/* global describe, beforeAll, it, expect, __dirname */
// Plain JavaScript: it runs Expo's own config tool in Node, and the app's TypeScript setup has no Node types.
const { execFileSync } = require('child_process');
const { join } = require('path');

/**
 * The Android manifest the app is built with, as Expo's config plugins produce it.
 * Regression for #133: the photo picker's `cameraPermission: false` added a rule that
 * removed the app's own camera permission, so Android phones could never open the camera.
 */
function androidManifest() {
  const out = execFileSync('npx', ['expo', 'config', '--type', 'introspect', '--json'], {
    cwd: join(__dirname, '..', '..'),
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  return JSON.parse(out)._internal.modResults.android.manifest.manifest;
}

describe('the Android build', () => {
  let permissions;
  let application;
  beforeAll(() => {
    const manifest = androidManifest();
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

  it('still asks for no microphone', () => {
    const microphone = rule('android.permission.RECORD_AUDIO');
    expect(microphone === undefined || microphone.$['tools:node'] === 'remove').toBe(true);
  });
});
