// Error tracking to GlitchTip (#388): off without a valid DSN; every event rebuilt from an allowlist
// with secrets redacted; repeats once an hour; a daily cap; the hook never throws.
import * as Sentry from '@sentry/react-native';
import * as SecureStore from 'expo-secure-store';

import {
  DAILY_LIMIT,
  DROPPED_INTEGRATIONS,
  REPEAT_MS,
  allow,
  beforeSend,
  dsnFrom,
  fingerprint,
  freshLimits,
  initErrorTracking,
  redact,
  scrub,
  validLimits,
} from '../errors';

jest.mock('@sentry/react-native', () => ({ init: jest.fn() }));
let mockOsName: string | null = 'Android';
jest.mock('expo-device', () => ({
  modelName: 'Pixel 9',
  osVersion: '16',
  deviceName: "Kishor's phone",
  get osName() {
    return mockOsName;
  },
}));
jest.mock('expo-constants', () => ({ __esModule: true, default: { expoConfig: { version: '1.3.0' } } }));
let mockOff = false;
let mockBroken: 'read' | 'write' | null = null;
jest.mock('expo-file-system', () => ({
  Paths: {
    document: {
      get exists() {
        if (mockBroken === 'read') throw new Error('storage is locked');
        return true;
      },
    },
  },
  File: class {
    get exists() {
      return mockOff;
    }
    create() {
      if (mockBroken !== 'write') mockOff = true;
    }
    delete() {
      if (mockBroken !== 'write') mockOff = false;
    }
  },
}));
jest.mock('expo-secure-store', () => ({
  AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY: 'afterFirstUnlockThisDeviceOnly',
  getItemAsync: jest.fn(async () => null),
  setItemAsync: jest.fn(async () => undefined),
}));

const SAMPLE = ['abcdef01', '23456789'].join('').repeat(2);
const DSN = `https://${SAMPLE}@app.glitchtip.com/42`;
const API_KEY = ['k', 'x'.repeat(42)].join('');
const INSTALL = ['install', '0123456789abcdef0123'].join('-');
const IP = ['203', '0', '113', '9'].join('.');

function rawEvent(): Record<string, unknown> {
  return {
    event_id: 'e1',
    level: 'error',
    platform: 'javascript',
    user: { id: INSTALL, ip_address: IP },
    breadcrumbs: [{ message: `GET /v1/scan X-Api-Key ${API_KEY}` }],
    tags: { install: INSTALL },
    extra: { apiKey: API_KEY },
    request: { url: `https://api.example/v1/scan?key=${API_KEY}`, headers: { 'X-Api-Key': API_KEY, 'X-Team-Key': API_KEY, Authorization: `Bearer ${API_KEY}`, Cookie: 's=1' }, data: 'photo-bytes' },
    contexts: {
      device: { model: 'iPhone16,1', family: 'iOS', name: "Kishor's iPhone", id: INSTALL },
      os: { name: 'iOS', version: '19.2' },
      app: { app_version: '1.0.0', app_build: '7', device_app_hash: INSTALL },
      culture: { timezone: 'Asia/Kolkata' },
    },
    exception: {
      values: [
        {
          type: 'TypeError',
          value: `fetch https://u:pw@api.example/v1/scan?key=${API_KEY} from ${IP} for a.b@example.com failed (${INSTALL})`,
          stacktrace: {
            frames: [
              { filename: 'app:///index.android.bundle?platform=android&key=x', function: 'scan', lineno: 10, colno: 5, in_app: true, vars: { apiKey: API_KEY }, context_line: `const key = '${API_KEY}'` },
            ],
          },
        },
      ],
    },
  };
}

describe('scrub', () => {
  it('keeps only the allowlist and redacts every secret', () => {
    const clean = scrub(rawEvent());
    const text = JSON.stringify(clean);
    for (const secret of [API_KEY, INSTALL, IP, 'pw', 'a.b@example.com', 'photo', "Kishor's", 'Asia/Kolkata', 'Bearer', 'Cookie']) {
      expect(text).not.toContain(secret);
    }
    expect(Object.keys(clean).sort()).toEqual(['contexts', 'event_id', 'exception', 'fingerprint', 'level', 'platform']);
    expect(clean.contexts).toEqual({ device: { model: 'iPhone16,1', family: 'iOS' }, os: { name: 'iOS', version: '19.2' }, app: { app_version: '1.0.0', app_build: '7' } });
    const frame = (clean.exception as { values: { stacktrace: { frames: Record<string, unknown>[] } }[] }).values[0].stacktrace.frames[0];
    expect(frame).toEqual({ filename: '/index.android.bundle', function: 'scan', lineno: 10, colno: 5, in_app: true });
  });

  it('copes with events that have no exception, contexts or frames', () => {
    expect(scrub({ message: `from ${IP}` })).toEqual({ message: 'from [redacted]', fingerprint: ['from [redacted]'] });
    expect(scrub({ exception: { values: [{}] } })).toEqual({
      exception: { values: [{ type: 'Error', value: undefined, stacktrace: { frames: [] } }] },
      fingerprint: ['Error||'],
    });
  });

  it('keeps plain error text, optional chaining and question marks', () => {
    expect(redact('Cannot read property "x" of undefined at line 12:30')).toBe('Cannot read property "x" of undefined at line 12:30');
    expect(redact('a?.b is undefined? yes')).toBe('a?.b is undefined? yes');
    expect(redact(42)).toBeUndefined();
  });

  it('redacts before cutting, so a key cut at 500 characters never leaks', () => {
    const out = redact(`${'x '.repeat(245)}${API_KEY}`) as string;
    expect(out.length).toBeLessThanOrEqual(500);
    expect(out).not.toContain(API_KEY.slice(0, 5));
  });

  it('takes file paths and photo names out of JavaScript errors, and keeps web addresses', () => {
    const exception = { values: [{ type: 'Error', value: 'Could not copy file: My Photos/Asha Rao.jpg' }] };
    const clean = scrub({ platform: 'javascript', message: 'copy /storage/emulated/0/Asha Rao', exception });
    expect(clean.message).toBe('copy [redacted]');
    expect((clean.exception as { values: { value: string }[] }).values[0].value).toBe('Could not copy file: [redacted]');
    // The long class name goes as a possible key, but what went wrong stays.
    expect(redact('java.util.zip.ZipException: invalid stored block lengths')).toBe('[redacted]: invalid stored block lengths');
    expect(redact('GET https://api.test/v1?key=abc failed')).toBe('GET https://api.test/v1[redacted] failed');
  });

  it('redacts query pairs outside URLs', () => {
    expect(redact('bad request key=abc&team=7')).toBe('bad request [redacted]&[redacted]');
    expect(redact('expected x === y')).toBe('expected x === y');
  });

  it('stays fast on a crafted long string (no catastrophic backtracking)', () => {
    const start = Date.now();
    redact(`a@${'b'.repeat(1990)}`);
    redact(`${'a:'.repeat(1000)}`);
    expect(Date.now() - start).toBeLessThan(200);
  });

  it('cleans the exception type and keeps only the mechanism type and handled flag', () => {
    const clean = scrub({ exception: { values: [{ type: `Err ${API_KEY}!{}`, mechanism: { type: 'onerror', handled: false, data: { key: API_KEY } } }] } });
    const value = (clean.exception as { values: Record<string, unknown>[] }).values[0];
    expect(value.mechanism).toEqual({ type: 'onerror', handled: false });
    expect(value.type).toMatch(/^[\w$.<>@ -]+$/);
    expect(value.type).not.toContain(API_KEY);
  });

  it('keeps only name, version and build of the OS and runtime, and keeps the SDK settings', () => {
    const clean = scrub({
      sdk: { name: 'sentry.javascript.react-native', settings: { infer_ip: 'never' } },
      contexts: { os: { name: 'Android', version: '16', build: 'X', rooted: true, kernel_version: 'k' }, runtime: { name: 'hermes', version: '1', extra: 'x' } },
    });
    expect(clean.contexts).toEqual({ os: { name: 'Android', version: '16', build: 'X' }, runtime: { name: 'hermes', version: '1' } });
    expect((clean.sdk as { settings: unknown }).settings).toEqual({ infer_ip: 'never' });
  });

  it('keeps dotted code names in frames instead of redacting them', () => {
    const clean = scrub({ exception: { values: [{ type: 'E', stacktrace: { frames: [{ module: 'com.facebook.react.bridge.JavaMethodWrapper', function: 'invoke' }] } }] } });
    const frame = (clean.exception as { values: { stacktrace: { frames: Record<string, unknown>[] } }[] }).values[0].stacktrace.frames[0];
    expect(frame.module).toBe('com.facebook.react.bridge.JavaMethodWrapper');
  });
});

describe('fingerprint', () => {
  it('is the same for repeats of one error and differs between errors', () => {
    const a = scrub(rawEvent());
    const b = scrub(rawEvent());
    const other = rawEvent();
    ((other.exception as { values: { type: string }[] }).values[0]).type = 'RangeError';
    expect(a.fingerprint).toEqual(b.fingerprint);
    expect(scrub(other).fingerprint).not.toEqual(a.fingerprint);
    expect(fingerprint(a)).toBe('TypeError|/index.android.bundle|scan');
  });
});

describe('limits', () => {
  it('lets one error through once an hour and caps the day', () => {
    const limits = freshLimits(0);
    expect(allow(limits, 'a', 0)).toBe(true);
    expect(allow(limits, 'a', REPEAT_MS - 1)).toBe(false);
    expect(allow(limits, 'a', REPEAT_MS)).toBe(true);
    for (let n = 0; n < 20; n += 1) allow(limits, `e${n}`, REPEAT_MS);
    expect(limits.sent).toBe(DAILY_LIMIT);
    expect(allow(limits, 'new', REPEAT_MS)).toBe(false);
  });

  it.each([
    ['null', null],
    ['no last', { day: 0, sent: 0 }],
    ['sent as text', { day: 0, sent: 'x', last: {} }],
    ['an old day', { day: -2 * 24 * 60 * 60 * 1000, sent: 10, last: {} }],
    ['last as a list', { day: 0, sent: 0, last: [] }],
  ])('saved counts with %s start a fresh day', (_name, state) => {
    expect(validLimits(state, 0)).toEqual(freshLimits(0));
  });

  it('a clock moved back keeps the counts, so the cap holds', () => {
    expect(validLimits({ day: 10, sent: DAILY_LIMIT, last: {} }, 0)).toEqual({ day: 0, sent: DAILY_LIMIT, last: {} });
  });

  it('keeps valid saved counts', () => {
    const state = { day: 0, sent: 3, last: { a: 0 } };
    expect(validLimits(state, 1000)).toBe(state);
  });
});

describe('beforeSend', () => {
  it('scrubs, drops repeats and saves the counts', async () => {
    const saved: string[] = [];
    const hook = beforeSend({ get: async () => null, set: async (value) => void saved.push(value) }, () => 1000);
    const first = await hook(rawEvent());
    expect(JSON.stringify(first)).not.toContain(API_KEY);
    expect(await hook(rawEvent())).toBeNull();
    expect(JSON.parse(saved[0]).sent).toBe(1);
  });

  it('a burst of events shares one read of the counts, so repeats and the cap hold', async () => {
    let reads = 0;
    const hook = beforeSend({ get: async () => (reads++, null), set: async () => undefined }, () => 1000);
    const results = await Promise.all([hook(rawEvent()), hook(rawEvent()), hook(rawEvent())]);
    expect(reads).toBe(1);
    expect(results.filter(Boolean)).toHaveLength(1);
  });

  it('message-only events are limited too', async () => {
    const hook = beforeSend({ get: async () => JSON.stringify({ day: 0, sent: DAILY_LIMIT, last: {} }), set: async () => undefined }, () => 1000);
    expect(await hook({ message: 'x' })).toBeNull();
  });

  it('reads counts saved on an earlier run', async () => {
    const hook = beforeSend({ get: async () => JSON.stringify({ day: 0, sent: DAILY_LIMIT, last: {} }), set: async () => undefined }, () => 1000);
    expect(await hook(rawEvent())).toBeNull();
  });

  it('treats unreadable saved counts as a fresh day', async () => {
    const hook = beforeSend({ get: async () => '{oops', set: async () => undefined }, () => 1000);
    expect(await hook(rawEvent())).not.toBeNull();
  });

  it('still sends when saving the counts fails', async () => {
    const hook = beforeSend({ get: async () => null, set: async () => Promise.reject(new Error('locked')) }, () => 1000);
    expect(await hook(rawEvent())).not.toBeNull();
  });

  it('drops the event, never throws, when something inside fails', async () => {
    const hook = beforeSend({ get: async () => null, set: async () => undefined }, () => {
      throw new Error('clock');
    });
    await expect(hook(rawEvent())).resolves.toBeNull();
  });

  it('uses the phone secure store by default', async () => {
    const hook = beforeSend(undefined, () => 1000);
    expect(await hook(rawEvent())).not.toBeNull();
    const options = { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY };
    expect(SecureStore.getItemAsync).toHaveBeenCalledWith('artlens.errorReports', options);
    expect(SecureStore.setItemAsync).toHaveBeenCalledWith('artlens.errorReports', expect.any(String), options);
  });
});

describe('initErrorTracking', () => {
  beforeEach(() => (Sentry.init as jest.Mock).mockClear());

  it.each([undefined, '', '   ', 'not a dsn', `http://${SAMPLE}@app.glitchtip.com/42`, `https://${SAMPLE}@evil.example/42`, `https://${SAMPLE}@app.glitchtip.com.evil.example/42`, `https://short@app.glitchtip.com/42`, `https://${SAMPLE}:pw@app.glitchtip.com/42`])(
    'stays off for %p',
    (value) => {
      expect(dsnFrom(value)).toBeNull();
      expect(initErrorTracking(value)).toBe(false);
      expect(Sentry.init).not.toHaveBeenCalled();
    },
  );

  it('reads EXPO_PUBLIC_GLITCHTIP_DSN by default', () => {
    const before = process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
    process.env.EXPO_PUBLIC_GLITCHTIP_DSN = '';
    try {
      expect(initErrorTracking()).toBe(false);
    } finally {
      if (before === undefined) delete process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
      else process.env.EXPO_PUBLIC_GLITCHTIP_DSN = before;
    }
  });

  it('turned off: the reporter never starts, so an error during start-up goes nowhere', () => {
    mockOff = true;
    expect(initErrorTracking(DSN)).toBe(false);
    mockOff = false;
    mockBroken = 'read'; // not sure: off
    expect(initErrorTracking(DSN)).toBe(false);
    mockBroken = null;
    expect(Sentry.init).not.toHaveBeenCalled();
  });

  it('starts errors-only, with no personal data, tracing, sessions, breadcrumbs or screenshots', () => {
    expect(initErrorTracking(` ${DSN} `)).toBe(true);
    const options = (Sentry.init as jest.Mock).mock.calls[0][0];
    expect(options.dsn).toBe(DSN);
    expect(options).toMatchObject({
      sendDefaultPii: false,
      maxBreadcrumbs: 0,
      sendClientReports: false,
      tracesSampleRate: 0,
      enableAutoSessionTracking: false,
      enableAppHangTracking: false,
      enableWatchdogTerminationTracking: false,
      attachThreads: false,
      enableAutoPerformanceTracing: false,
      enableCaptureFailedRequests: false,
      enableAutoBreadcrumbTracking: false,
      attachScreenshot: false,
      attachViewHierarchy: false,
      enableNative: false,
      enableNativeCrashHandling: false,
    });
    expect(options.beforeBreadcrumb({ message: `X-Api-Key ${API_KEY}` })).toBeNull();
    expect(options.beforeSendTransaction({ transaction: 'x' })).toBeNull();
    expect(options.beforeSendLog({ message: API_KEY })).toBeNull();
    expect(typeof options.beforeSend).toBe('function');
    // Any number, even 0, would install profiling or replay, so these must be absent.
    for (const key of ['profilesSampleRate', 'replaysSessionSampleRate', 'replaysOnErrorSampleRate']) expect(options).not.toHaveProperty(key);
    const kept = options.integrations([{ name: 'MobileReplay' }, { name: 'HttpClient' }, { name: 'ConsoleLogs' }, { name: 'ReactNativeErrorHandlers' }]);
    expect(kept).toEqual([{ name: 'ReactNativeErrorHandlers' }]);
    expect(DROPPED_INTEGRATIONS.has('HermesProfiling')).toBe(true);
  });
});

describe('turning error reports off and on', () => {
  const before = process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
  type Errors = typeof import('../errors');
  let errors: Errors;
  let init: jest.Mock;
  /** A new app start: the module's own state is fresh, the phone's storage is not. */
  function start(system: 'ios' | 'android' = 'android'): (event: Record<string, unknown>) => Promise<unknown> {
    jest.resetModules();
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- the copy the fresh modules get
    (require('react-native') as typeof import('react-native')).Platform.OS = system;
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- a fresh copy for each start
    init = (require('@sentry/react-native') as { init: jest.Mock }).init;
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    errors = require('../errors') as Errors;
    init.mockClear();
    errors.initErrorTracking();
    return (event) => init.mock.calls[0][0].beforeSend(event);
  }

  beforeEach(() => {
    process.env.EXPO_PUBLIC_GLITCHTIP_DSN = DSN;
    mockOff = false;
    mockBroken = null;
    mockOsName = 'Android';
  });
  afterAll(() => {
    if (before === undefined) delete process.env.EXPO_PUBLIC_GLITCHTIP_DSN;
    else process.env.EXPO_PUBLIC_GLITCHTIP_DSN = before;
  });

  it('is on until the visitor turns it off', async () => {
    expect(await start()(rawEvent())).not.toBeNull();
  });

  it('adds the phone model, its system and the app version, which the SDK leaves out here, and not the phone name', async () => {
    const sent = (await start()({ exception: { values: [{ type: 'TypeError', value: 'x' }] } })) as Record<string, unknown>;
    expect(sent.contexts).toEqual({ device: { model: 'Pixel 9' }, os: { name: 'Android', version: '16' }, app: { app_version: '1.3.0' } });
    expect(JSON.stringify(sent)).not.toContain('Kishor');
  });

  it.each([
    ['android', 'POCO/vayu_eea/vayu:11/RKQ1.200826.002/V12.5.4.0.RJUEUXM:user/release-keys', 'Android'],
    ['ios', 'iPadOS', 'iPadOS'],
  ] as const)('on %s it names only the system, also when the phone gives its build ID', async (system, given, sent) => {
    mockOsName = given;
    const event = (await start(system)({ exception: { values: [{ type: 'Error', value: 'x' }] } })) as { contexts: unknown };
    expect(event.contexts).toMatchObject({ os: { name: sent, version: '16' } });
  });

  it('leaves the system name out when the phone does not give one', async () => {
    mockOsName = null;
    const event = (await start('ios')({ exception: { values: [{ type: 'Error', value: 'x' }] } })) as { contexts: { os: unknown } };
    expect(event.contexts.os).toEqual({ version: '16' });
  });

  it('off stops the running reporter at once and holds after a restart', async () => {
    const send = start();
    expect(errors.errorReportsOn()).toBe(true);
    errors.setErrorReports(false);
    expect(errors.errorReportsOn()).toBe(false);
    expect(await send(rawEvent())).toBeNull();
    start();
    expect(init).not.toHaveBeenCalled();
  });

  it('an error already on its way when it is turned off is dropped', async () => {
    const waiting = start()(rawEvent());
    errors.setErrorReports(false);
    expect(await waiting).toBeNull();
  });

  it('on again starts the reporter once and sends', async () => {
    mockOff = true;
    const send = start();
    expect(init).not.toHaveBeenCalled();
    errors.setErrorReports(true);
    errors.setErrorReports(false);
    errors.setErrorReports(true);
    expect(init).toHaveBeenCalledTimes(1);
    expect(await send(rawEvent())).not.toBeNull();
  });

  it.each([true, false])('sends nothing when the phone cannot save the choice (%p)', async (choice) => {
    const send = start();
    if (choice) errors.setErrorReports(false);
    mockBroken = 'write';
    expect(() => errors.setErrorReports(choice)).toThrow();
    expect(errors.errorReportsOn()).toBe(false);
    expect(await send(rawEvent())).toBeNull();
  });

  it('without a DSN in the build, turning it on starts nothing', () => {
    process.env.EXPO_PUBLIC_GLITCHTIP_DSN = '';
    start();
    errors.setErrorReports(true);
    expect(errors.errorReportsBuiltIn()).toBe(false);
    expect(init).not.toHaveBeenCalled();
  });
});
