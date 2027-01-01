// Crashes in Android code (#404): rebuilt from an allowlist, sent through the same filter, limits and
// switch as JS errors, and never able to stop the app.
import type * as ErrorsModule from '../errors';
import { crashEvent } from '../nativeCrashes';

type Json = Record<string, unknown>;

const KEY = 'k'.repeat(43);
const DSN = `https://${['abcdef01', '23456789'].join('').repeat(2)}@app.glitchtip.com/42`;
const NOW = 1_800_000_000_000;

let mockOff = false;
let mockBroken = false;
const mockNative = { start: jest.fn((): unknown => []), clear: jest.fn() };
let mockHasNative = true;
let mockCounts: string | null = null;
jest.mock('expo', () => ({ requireOptionalNativeModule: (name: string) => (mockHasNative && name === 'ArtLensNativeCrashes' ? mockNative : null) }));
jest.mock('@sentry/react-native', () => ({ init: jest.fn(), captureEvent: jest.fn() }));
jest.mock('expo-device', () => ({ modelName: 'Pixel 9', osName: 'Android', osVersion: '16' }));
jest.mock('expo-constants', () => ({ __esModule: true, default: { expoConfig: { version: '1.3.0' } } }));
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => mockCounts),
  setItemAsync: jest.fn(async (_key: string, value: string) => void (mockCounts = value)),
}));
jest.mock('expo-file-system', () => ({
  Paths: {
    document: {
      get exists() {
        if (mockBroken) throw new Error('storage is locked');
        return true;
      },
    },
  },
  File: class {
    get exists() {
      return mockOff;
    }
    create() {
      mockOff = true;
    }
    delete() {
      mockOff = false;
    }
  },
}));

// --- Android's crash record, in its own format (protobuf) ---
const varint = (value: number): number[] => (value < 128 ? [value] : [(value % 128) + 128, ...varint(Math.floor(value / 128))]);
const num = (id: number, value: number) => [...varint(id * 8), ...varint(value)];
const part = (id: number, bytes: number[]) => [...varint(id * 8 + 2), ...varint(bytes.length), ...bytes];
const text = (id: number, value: string) => part(id, Array.from(value, (char) => char.charCodeAt(0)));

const APP = '/data/app/~~Zm9vYmFyYmF6cXV4MTIzNA==/io.github.kishorgit22.artlens-c2VjcmV0cGF0aA==';
const frame = (address: number, name: string, file: string) => part(4, [...num(1, address), ...num(2, 0x7f0012345678), ...text(4, name), ...num(5, 16), ...text(6, file), ...text(8, 'build-id')]);
const thread = (id: number, name: string, frames: number[]) =>
  part(16, [...num(1, id), ...part(2, [...num(1, id), ...text(2, name), ...part(3, [...text(1, 'x0'), ...num(2, 4242)]), ...frames, ...part(5, text(3, 'memory-secret'))])]);

function record({ abort = `terminating: ${KEY}`, signal = 'SIGABRT' } = {}): Uint8Array {
  return Uint8Array.from([
    ...num(1, 1),
    ...text(2, 'google/fingerprint-secret'),
    ...num(5, 700),
    ...num(6, 712),
    ...text(9, 'cmdline-secret'),
    ...part(10, [...num(1, 6), ...text(2, signal), ...num(3, 1), ...text(4, 'SI_TKILL'), ...num(9, 0xdeadbeef)]),
    ...(abort ? text(14, abort) : []),
    ...thread(700, 'main-secret', frame(1, 'other_thread', '/system/lib64/libother.so')),
    ...thread(712, 'camera-secret', [
      ...frame(0x10, 'abort', '/apex/com.android.runtime/lib64/bionic/libc.so'),
      ...frame(0x1a2b, '', `${APP}/base.apk!libArtLensFrameFinder.so`),
      ...frame(0x30, 'margelo::nitro::find(int)', `${APP}/lib/arm64/libNitroModules.so`),
    ]),
    ...part(17, text(7, 'mapping-secret')),
    ...part(18, text(1, 'log-secret')),
    ...part(19, text(2, '/data/user/0/fd-secret')),
  ]);
}

const java = (over: Json = {}) =>
  JSON.stringify([
    {
      type: 'java.lang.IllegalStateException',
      value: 'Camera failed\nsecond line secret',
      frames: [
        { module: 'androidx.camera.core.CameraX', function: 'open', filename: 'CameraX.java', lineno: 42, vars: 'vars-secret' },
        { module: 'android.os.Handler', function: 'run', lineno: -1 },
      ],
      thread: 'thread-secret',
      ...over,
    },
    { type: 'java.io.IOException', value: `/storage/emulated/0/My Photos/Asha Rao.jpg: open failed ${KEY}`, frames: [] },
  ]);

type Values = { type: string; value?: string; stacktrace: { frames: Json[] } }[];
const valuesOf = (event: unknown) => (event as { exception: { values: Values } }).exception.values;

describe('crashEvent', () => {
  it('rebuilds a C++ crash from the crashed thread only, without memory, registers, logs or folders', () => {
    const event = crashEvent({ time: NOW, record: record() });
    expect(event).toEqual({
      platform: 'native',
      level: 'fatal',
      timestamp: NOW / 1000,
      exception: {
        values: [
          {
            type: 'SIGABRT',
            value: `SI_TKILL: terminating: ${KEY}`, // the key goes in scrub, tested below
            mechanism: { type: 'tombstone', handled: false },
            // The abort in libc is left out: every abort has it, so all of them would look the same.
            stacktrace: {
              frames: [
                { platform: 'java', filename: 'libNitroModules.so', function: 'margelo.nitro.find int' },
                { platform: 'java', filename: 'libArtLensFrameFinder.so', function: '0x1a2b' },
              ],
            },
          },
        ],
      },
    });
    expect(JSON.stringify(event)).not.toMatch(/secret|Zm9v|4242|other_thread/);
  });

  it('keeps the system frames when there is nothing else', () => {
    const only = Uint8Array.from([...num(6, 1), ...part(10, text(2, 'SIGSEGV')), ...thread(1, 'x', frame(1, 'abort', '/x/libc.so'))]);
    const [value] = valuesOf(crashEvent({ time: NOW, record: only }));
    expect(value.stacktrace.frames).toEqual([{ platform: 'java', filename: 'libc.so', function: 'abort' }]);
    expect(value.value).toBe('');
  });

  it('rebuilds a Java crash: the cause first, the crashed function last, no paths', () => {
    const values = valuesOf(crashEvent({ time: NOW, java: java() }));
    expect(values.map(({ type, value }) => [type, value])).toEqual([
      ['java.io.IOException', '[redacted]'],
      ['java.lang.IllegalStateException', 'Camera failed'],
    ]);
    expect(values[1].stacktrace.frames).toEqual([
      { platform: 'java', module: 'android.os.Handler', function: 'run' },
      { platform: 'java', module: 'androidx.camera.core.CameraX', function: 'open', filename: 'CameraX.java', lineno: 42 },
    ]);
    expect(JSON.stringify(values)).not.toContain('secret');
  });

  it.each([
    ['open failed [/storage/emulated/0/My Photos/Asha Rao.jpg]', 'open failed [[redacted]'],
    ['/storage/emulated/0/DCIM/Screenshot (Asha Rao).jpg: open failed', '[redacted]'],
    ['bad file </sdcard/Asha.jpg>', 'bad file <[redacted]'],
    ["/x/Asha's wedding.jpg", '[redacted]'],
    ['file:///sdcard/Asha: the wedding.jpg', 'file:[redacted]'],
    ['content://media/external/Asha Rao is gone', 'content:[redacted]'],
    ['path=/sdcard/a\rAsha.jpg', 'path=[redacted]'],
    ['open failed: DCIM/Camera/Asha Rao.jpg', 'open failed: [redacted]'],
    ['open failed: Asha Rao (1).jpg: ENOENT', 'open failed: [redacted]'],
    ['/Asha (old)/x and DCIM/Asha.jpg', '[redacted]'],
    ['open My (Asha)/x.jpg', '[redacted]'], // "(Asha)/" is no start of a path
    ['no answer from https://host/Asha Rao', 'no answer from https:[redacted]'],
    ['no camera and/or light, 1/2 tries', 'no camera and/or light, 1/2 tries'],
    ['SIGSEGV / SEGV_MAPERR', 'SIGSEGV / SEGV_MAPERR'],
  ])('takes everything from a path or photo name on out of %p', (value, expected) => {
    expect(valuesOf(crashEvent({ time: NOW, java: java({ value }) }))[1].value).toBe(expected);
    expect(valuesOf(crashEvent({ time: NOW, record: record({ abort: value }) }))[0].value).toBe(`SI_TKILL: ${expected}`);
  });

  it('copes with a crash without a message', () => {
    expect(valuesOf(crashEvent({ time: NOW, java: java({ value: null }) }))[1].value).toBeUndefined();
  });

  it('shortens the long numbers a build adds to names, which look like keys', () => {
    const frames = [{ module: 'lv2', function: 'run', filename: `r8-map-id-${'9231e6f9'.repeat(8)}`, lineno: 66 }];
    expect(valuesOf(crashEvent({ time: NOW, java: java({ frames }) }))[1].stacktrace.frames[0].filename).toBe('r8-map-id-9231e6f9');
    const only = Uint8Array.from([...num(6, 1), ...part(10, text(2, 'SIGSEGV')), ...thread(1, 'x', frame(1, `read.__uniq.${'1657'.repeat(9)}`, '/x/libart2.so'))]);
    expect(valuesOf(crashEvent({ time: NOW, record: only }))[0].stacktrace.frames[0].function).toBe('read');
  });

  it("keeps its file names in the SDK's own step that renames frames to the JavaScript bundle", () => {
    // Found on an emulator: every frame came out as "index.android.bundle".
    jest.doMock('@sentry/core', () => ({ GLOBAL_OBJ: globalThis, rewriteFramesIntegration: (options: unknown) => options })); // only hands the rule over
    const { createReactNativeRewriteFrames } = jest.requireActual('@sentry/react-native/dist/js/integrations/rewriteframes') as {
      createReactNativeRewriteFrames: () => { iteratee: (frame: Json) => Json };
    };
    const rename = createReactNativeRewriteFrames().iteratee;
    expect(rename({ filename: 'index.ts' }).filename).not.toBe('index.ts');
    for (const crash of [{ record: record() }, { java: java() }]) {
      for (const { stacktrace } of valuesOf(crashEvent({ time: NOW, ...crash }))) {
        for (const item of stacktrace.frames) expect(rename({ ...item })).toEqual(item);
      }
    }
  });

  it('drops anything it cannot read for certain', () => {
    const whole = record();
    for (let size = 0; size < whole.length; size += 7) expect(() => crashEvent({ time: NOW, record: whole.slice(0, size) })).not.toThrow();
    expect(crashEvent({ time: NOW, record: Uint8Array.from([0xff, 0xff]) })).toBeNull();
    expect(crashEvent({ time: NOW, record: new Uint8Array() })).toBeNull();
    expect(crashEvent({ time: NOW, record: Uint8Array.from([...num(6, 1), ...part(10, text(2, 'SIGSEGV'))]) })).toBeNull(); // no stack
    expect(crashEvent({ time: NaN, java: java() })).toBeNull();
    for (const bad of ['', '{', '[]', 'null', '{}', '[null]', '[{"frames":5}]']) expect(crashEvent({ time: NOW, java: bad })).toBeNull();
  });
});

describe('sending native crashes', () => {
  const before = process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
  let errors: typeof ErrorsModule;
  let sentry: { init: jest.Mock; captureEvent: jest.Mock };

  /** A new app start; returns what leaves the phone. */
  async function start(crashes: unknown = []): Promise<Json[]> {
    jest.resetModules();
    mockNative.start.mockReset().mockReturnValue(crashes);
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- a fresh copy for each start
    sentry = require('@sentry/react-native') as typeof sentry;
    sentry.init.mockClear();
    sentry.captureEvent.mockClear();
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    errors = require('../errors') as typeof ErrorsModule;
    errors.initErrorTracking();
    return sent();
  }

  async function sent(): Promise<Json[]> {
    const hook = sentry.init.mock.calls[0]?.[0].beforeSend as ((event: Json) => Promise<Json | null>) | undefined;
    const results = await Promise.all(sentry.captureEvent.mock.calls.map(([event]) => hook?.(event as Json)));
    return results.filter((event): event is Json => !!event);
  }

  beforeEach(() => {
    process.env.EXPO_PUBLIC_GLITCHTIP_DSN = DSN;
    mockOff = false;
    mockBroken = false;
    mockHasNative = true;
    mockCounts = null;
    mockNative.clear.mockReset();
  });
  afterAll(() => {
    if (before === undefined) delete process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
    else process.env.EXPO_PUBLIC_GLITCHTIP_DSN = before;
  });

  it('sends only the allowlist, with the names kept and the secrets gone', async () => {
    const [cpp, kotlin] = await start([
      { time: NOW, record: record() },
      { time: NOW, java: java() },
    ]);
    const contexts = { device: { model: 'Pixel 9' }, os: { name: 'Android', version: '16' }, app: { app_version: '1.3.0' } };
    expect(cpp).toEqual({
      platform: 'native',
      level: 'fatal',
      timestamp: NOW / 1000,
      contexts,
      exception: {
        values: [
          {
            type: 'SIGABRT',
            value: 'SI_TKILL: terminating: [redacted]',
            mechanism: { type: 'tombstone', handled: false },
            stacktrace: {
              frames: [
                { platform: 'java', filename: 'libNitroModules.so', function: 'margelo.nitro.find int' },
                { platform: 'java', filename: 'libArtLensFrameFinder.so', function: '0x1a2b' },
              ],
            },
          },
        ],
      },
      fingerprint: ['SIGABRT|libArtLensFrameFinder.so|0x1a2b'],
    });
    expect(kotlin.contexts).toEqual(contexts);
    expect(valuesOf(kotlin)[1].type).toBe('java.lang.IllegalStateException'); // long, but a class name and not a key
    expect(JSON.stringify([cpp, kotlin])).not.toMatch(new RegExp(`secret|Photos|Asha|${KEY}`));
  });

  it('sends no relative path and no photo name from a Java or C++ message', async () => {
    const value = 'open failed: DCIM/Camera/Asha Rao.jpg';
    const events = await start([
      { time: NOW, java: java({ value }) },
      { time: NOW, record: record({ abort: value }) },
    ]);
    expect(events.map((event) => valuesOf(event).at(-1)?.value)).toEqual(['open failed: [redacted]', 'SI_TKILL: open failed: [redacted]']);
    expect(JSON.stringify(events)).not.toMatch(/DCIM|Asha|Rao/);
  });

  it("groups by the class too in Android code, and leaves a JS error's group as it was", async () => {
    const at = (module: string) => ({ time: NOW, java: JSON.stringify([{ type: 'java.lang.IllegalStateException', frames: [{ module, function: 'a', filename: 'r8-map-id-1' }] }]) });
    const events = await start([at('b.c'), at('d.e')]);
    expect(events.map((event) => event.fingerprint)).toEqual([['java.lang.IllegalStateException|r8-map-id-1|b.c.a'], ['java.lang.IllegalStateException|r8-map-id-1|d.e.a']]);
    const js = { platform: 'javascript', exception: { values: [{ type: 'TypeError', stacktrace: { frames: [{ module: 'm', function: 'scan', filename: 'app:///index.android.bundle' }] } }] } };
    expect(errors.scrub(js).fingerprint).toEqual(['TypeError|/index.android.bundle|scan']);
  });

  it('shares the hourly and daily limits with JS errors', async () => {
    const crash = { time: NOW, java: java() };
    expect(await start([crash, crash])).toHaveLength(1);
    expect(await start([crash])).toHaveLength(0); // the next start, within the hour
    const others = ['A', 'B', 'C'].map((type) => ({ time: NOW, java: java({ type }) }));
    expect(await start(others)).toHaveLength(2); // 3 a day in all
    const hook = sentry.init.mock.calls[0][0].beforeSend as (event: Json) => Promise<Json | null>;
    expect(await hook({ platform: 'javascript', exception: { values: [{ type: 'TypeError' }] } })).toBeNull();
  });

  it.each(['off', 'unreadable'])('with the choice %s: starts and reads nothing, and deletes what was saved', async (choice) => {
    if (choice === 'off') mockOff = true;
    else mockBroken = true;
    expect(await start([{ time: NOW, java: java() }])).toEqual([]);
    expect(mockNative.start).not.toHaveBeenCalled();
    expect(mockNative.clear).toHaveBeenCalledTimes(1);
  });

  it('without a DSN nothing native runs', async () => {
    process.env.EXPO_PUBLIC_GLITCHTIP_DSN = '';
    await start([{ time: NOW, java: java() }]);
    expect(mockNative.start).not.toHaveBeenCalled();
    expect(sentry.captureEvent).not.toHaveBeenCalled();
  });

  it('turning it off deletes at once and drops a crash on its way; on again clears first', async () => {
    await start([{ time: NOW, java: java() }]);
    mockCounts = null;
    errors.setErrorReports(false);
    expect(mockNative.clear).toHaveBeenCalledTimes(1);
    expect(await sent()).toEqual([]);
    mockNative.start.mockClear().mockReturnValue([]);
    errors.setErrorReports(true);
    expect(mockNative.clear).toHaveBeenCalledTimes(2);
    expect(mockNative.start).toHaveBeenCalledTimes(1);
    expect(mockNative.clear.mock.invocationCallOrder[1]).toBeLessThan(mockNative.start.mock.invocationCallOrder[0]);
  });

  it('when saved crashes cannot be deleted: off still works, on is refused', async () => {
    await start();
    mockNative.clear.mockImplementation(() => {
      throw new Error('storage');
    });
    errors.setErrorReports(false);
    expect(errors.errorReportsOn()).toBe(false);
    expect(mockOff).toBe(true);
    expect(() => errors.setErrorReports(true)).toThrow('storage');
    expect(errors.errorReportsOn()).toBe(false);
    await expect(start()).resolves.toEqual([]); // the next start copes too
  });

  it('JS errors are still reported when the native part fails or is not there', async () => {
    mockNative.start.mockReset();
    await start(null); // not a list
    expect(errors.errorReportsOn()).toBe(true);
    mockNative.start.mockImplementation(() => {
      throw new Error('no folder');
    });
    errors.setErrorReports(true);
    expect(errors.errorReportsOn()).toBe(true);
    mockHasNative = false; // iPhone
    expect(await start()).toEqual([]);
    expect(errors.errorReportsOn()).toBe(true);
    errors.setErrorReports(false);
    expect(errors.errorReportsOn()).toBe(false);
  });
});
