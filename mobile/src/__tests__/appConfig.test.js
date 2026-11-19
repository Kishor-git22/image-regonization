/* global describe, beforeAll, it, expect, __dirname */
// Plain JavaScript: it runs Expo's own config tool in Node, and the app's TypeScript setup has no Node types.
const { execFileSync } = require('child_process');
const { join } = require('path');

/**
 * The Android manifest the app is built with, as Expo's config plugins produce it.
 * Regression for #133: the photo picker's `cameraPermission: false` added a rule that
 * removed the app's own camera permission, so Android phones could never open the camera.
 */
function androidPermissions() {
  const out = execFileSync('npx', ['expo', 'config', '--type', 'introspect', '--json'], {
    cwd: join(__dirname, '..', '..'),
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  const manifest = JSON.parse(out)._internal.modResults.android.manifest.manifest;
  return manifest['uses-permission'] ?? [];
}

describe('the Android build', () => {
  let permissions;
  beforeAll(() => {
    permissions = androidPermissions();
  }, 120_000);

  const rule = (name) => permissions.find((p) => p.$['android:name'] === name);

  it('keeps the camera permission, so the camera can open', () => {
    expect(rule('android.permission.CAMERA')).toBeDefined();
    expect(rule('android.permission.CAMERA').$['tools:node']).not.toBe('remove');
  });

  it('still asks for no microphone', () => {
    const microphone = rule('android.permission.RECORD_AUDIO');
    expect(microphone === undefined || microphone.$['tools:node'] === 'remove').toBe(true);
  });
});
