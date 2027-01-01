/* global describe, it, expect, __dirname */
// The Android module behind nativeCrashes.ts (#404): it is built into the Android app only, and it can
// only save and read what it should. Its Kotlin code has no tests of its own in CI, which builds no app.
const { execFileSync } = require('child_process');
const { readFileSync } = require('fs');
const { join } = require('path');

const mobile = join(__dirname, '..', '..');
const kotlin = readFileSync(join(mobile, 'modules/native-crashes/android/src/main/java/io/github/kishorgit22/artlens/crashes/NativeCrashesModule.kt'), 'utf8');

const linked = (platform) => execFileSync('npx', ['expo-modules-autolinking', 'search', '--platform', platform, '--json'], { cwd: mobile, encoding: 'utf8' });

describe('the native crash module', () => {
  it('is linked on Android and not on iPhone', () => {
    const android = JSON.parse(linked('android'))['native-crashes'];
    expect(android.config.android.modules).toEqual(['io.github.kishorgit22.artlens.crashes.NativeCrashesModule']);
    expect(Object.keys(JSON.parse(linked('apple')))).not.toContain('native-crashes');
  }, 120_000);

  it('saves only the error type, message and stack frames of a crash', () => {
    const saved = [...kotlin.matchAll(/\.put\("(\w+)"/g)].map((match) => match[1]);
    expect(saved).toEqual(['module', 'function', 'filename', 'lineno', 'type', 'value', 'frames']);
  });

  it('skips JavaScript errors, which are reported already, and always lets Android close the app', () => {
    expect(kotlin).toContain('if (chain.any { it is JavascriptException }) return');
    expect(kotlin).toMatch(/catch \(_: Throwable\) \{[^}]*\}\s*next\?\.uncaughtException\(thread, error\)/);
  });

  it('watches before it reads, and one bad crash neither stops the others nor is deleted unsent', () => {
    const start = kotlin.slice(kotlin.indexOf('fun start('), kotlin.indexOf('private fun watch('));
    expect(start.indexOf('watch(folder)')).toBeGreaterThan(0);
    expect(start.indexOf('watch(folder)')).toBeLessThan(start.indexOf('readText'));
    expect(start).toContain('runCatching { file.readText() }.getOrNull() ?: continue');
    expect(start).toContain('runCatching { systemRecords(');
    expect(kotlin).toContain('runCatching { info.traceInputStream?.use(::readLimited) }');
  });

  it('keeps its files out of the backup, and reads only C++ crash records from Android', () => {
    expect(kotlin).toContain('File(context.noBackupFilesDir, "native-crashes")');
    expect(kotlin.match(/ApplicationExitInfo\.REASON_\w+/g)).toEqual(['ApplicationExitInfo.REASON_CRASH_NATIVE']);
  });
});
