/**
 * Error tracking to GlitchTip (#388): crashes and unhandled errors only, with nothing personal.
 *
 * Off unless EXPO_PUBLIC_GLITCHTIP_DSN is set in mobile/.env when the app is built (the owner enters
 * it; it is public by design and can only send events). Only an https DSN on app.glitchtip.com is
 * accepted. No tracing, sessions, breadcrumbs, screenshots, view hierarchy, replay or user details.
 * Every JS event is rebuilt from an allowlist by `scrub`: the error's type, its redacted message,
 * each stack frame's file, function, line and column, the phone's model and system, the app version,
 * and a grouping fingerprint. Never sent: the API key, team key, install id, IP addresses, headers,
 * URL query strings, request bodies, photos, or file paths and photo names in messages (filePaths.ts).
 * The same error goes at most once an hour, and at most DAILY_LIMIT a day per phone (free plan).
 * The SDK's native side is off (`enableNative: false`): it stores uncleaned crash data and can send
 * reports past `scrub`, the limits and the visitor's choice. Crashes in Android code come from our own
 * small module at the next start (#404, nativeCrashes.ts) and go through `beforeSend` like the rest;
 * crashes in iOS code are not reported.
 * The visitor can turn reports off in Settings (#405, errorReports.ts). That is read before the
 * reporter starts, and checked again for every event.
 */
import * as Sentry from '@sentry/react-native';
import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

import { reportsAllowed, saveReportsAllowed } from './errorReports';
import { withoutPaths } from './filePaths';
import { clearNativeCrashes, startNativeCrashes } from './nativeCrashes';

export const DSN = /^https:\/\/[A-Za-z0-9]{16,64}@app\.glitchtip\.com\/[0-9]{1,10}$/;
export const DAILY_LIMIT = 3;
export const REPEAT_MS = 60 * 60 * 1000;
const DAY_MS = 24 * 60 * 60 * 1000;
const STORE_KEY = 'artlens.errorReports';
const MAX_FRAMES = 30;
const REDACTED = '[redacted]';
const SECRET_PARTS = [
  '[a-z][a-z0-9+.-]*://[^\\s/@]+@', // scheme://user:pass@
  '(?<=://\\S*)[?#]\\S*', // a URL's query string or #fragment
  '[\\w.-]+=[^\\s&"\']+', // name=value pairs anywhere
  '[^\\s@/]+@[^\\s@/.]+(?:\\.[^\\s@/.]+)+', // email addresses
  '(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_=.-]{20,}', // keys, tokens, JWTs, install ids
  '\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b', // IPv4
  '(?<![\\w:])(?=[0-9a-f:]*[0-9a-f])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\\w:])', // IPv6
];
let secretText: RegExp | null = null;
/** Built on first use, so a JS engine without lookbehind can never break app start. */
function secretPattern(): RegExp {
  secretText ??= new RegExp(SECRET_PARTS.join('|'), 'gi');
  return secretText;
}
const KEPT_FIELDS = ['event_id', 'timestamp', 'level', 'platform', 'environment', 'release', 'dist', 'sdk'] as const;
const KEPT_CONTEXTS = ['os', 'device', 'app', 'runtime'] as const;
const KEPT_DEVICE = ['family', 'model', 'model_id', 'arch', 'simulator', 'manufacturer', 'brand'] as const;
const KEPT_FRAME = ['filename', 'module', 'function', 'lineno', 'colno', 'in_app', 'platform'] as const;

/** Never installed, whatever the SDK's defaults: they record screens, profiles, requests or logs. */
export const DROPPED_INTEGRATIONS = new Set(['MobileReplay', 'HermesProfiling', 'Spotlight', 'HttpClient', 'ConsoleLogs', 'Breadcrumbs']);

type Json = Record<string, unknown>;
export type Limits = { day: number; sent: number; last: Record<string, number> };

/** Text with file paths and secrets replaced; redacted first, then cut, so a cut can't leave part of a key. */
export function redact(text: unknown): string | undefined {
  if (typeof text !== 'string') return undefined;
  try {
    return withoutPaths(text.slice(0, 2000)).replace(secretPattern(), REDACTED).slice(0, 500);
  } catch {
    return REDACTED;
  }
}

/** A code name (function, module, type): only identifier characters, never run through the token rule. */
function codeName(text: unknown, max: number): string | undefined {
  return typeof text === 'string' ? text.replace(/[^\w$.<>@ -]/g, '').slice(0, max) : undefined;
}

function pick(source: unknown, keys: readonly string[]): Json {
  const out: Json = {};
  if (source && typeof source === 'object') {
    for (const key of keys) if (key in source) out[key] = (source as Json)[key];
  }
  return out;
}

/** A file path without the app's install location or any query: "app:///index.bundle" → "/index.bundle". */
function cleanFile(file: unknown): string | undefined {
  if (typeof file !== 'string') return undefined;
  const path = file.split(/[?#]/)[0];
  const bundle = path.lastIndexOf('/');
  // An app file name, not user data: kept, but only safe characters and no folders or query.
  return (bundle >= 0 ? path.slice(bundle) : path).replace(/[^A-Za-z0-9._/-]/g, '').slice(0, 200);
}

function cleanFrame(frame: unknown): Json {
  const kept = pick(frame, KEPT_FRAME);
  if ('filename' in kept) kept.filename = cleanFile(kept.filename);
  if ('module' in kept) kept.module = codeName(kept.module, 200);
  if ('function' in kept) kept.function = codeName(kept.function, 200);
  return kept;
}

function cleanException(value: unknown, native: boolean): Json {
  const source = value as Json | undefined;
  // A native crash's type is a class or signal name; the token rule would take out long ones.
  const kept: Json = { type: codeName(native ? source?.type : redact(source?.type), 100) || 'Error' };
  const mechanism = pick(source?.mechanism, ['type', 'handled']);
  if (Object.keys(mechanism).length) kept.mechanism = mechanism;
  kept.value = redact((value as Json | undefined)?.value);
  const frames = ((value as { stacktrace?: { frames?: unknown[] } } | undefined)?.stacktrace?.frames ?? []).slice(-MAX_FRAMES);
  kept.stacktrace = { frames: frames.map(cleanFrame) };
  return kept;
}

/** The error's identity, for grouping and repeats: each exception's type and the file and function it was thrown in.
 * For Android code the class too: release builds shorten names, so many functions are just "a". */
export function fingerprint(event: Json): string {
  const values = ((event.exception as { values?: Json[] } | undefined)?.values ?? []) as Json[];
  const parts = values.map((value) => {
    const frames = ((value.stacktrace as { frames?: Json[] } | undefined)?.frames ?? []) as Json[];
    const top = frames[frames.length - 1] ?? {};
    const name = event.platform === 'java' && top.module ? `${String(top.module)}.${String(top.function)}` : top.function;
    return [value.type, top.filename, name].join('|');
  });
  return parts.join(' / ') || (redact(event.message) ?? '');
}

/** A new event holding only allowlisted fields, with secrets redacted from all text. */
export function scrub(event: Json): Json {
  const clean: Json = pick(event, KEPT_FIELDS);
  const values = (event.exception as { values?: unknown[] } | undefined)?.values;
  if (Array.isArray(values)) {
    const native = event.platform === 'java' || event.platform === 'native'; // only from nativeCrashes.ts
    clean.exception = { values: values.map((value) => cleanException(value, native)) };
  }
  if (typeof event.message === 'string') clean.message = redact(event.message);
  const contexts = pick(event.contexts, KEPT_CONTEXTS);
  if (contexts.device) contexts.device = pick(contexts.device, KEPT_DEVICE);
  if (contexts.os) contexts.os = pick(contexts.os, ['name', 'version', 'build']);
  if (contexts.runtime) contexts.runtime = pick(contexts.runtime, ['name', 'version']);
  if (contexts.app) contexts.app = pick(contexts.app, ['app_version', 'app_build', 'build_type']);
  if (Object.keys(contexts).length) clean.contexts = contexts;
  clean.fingerprint = [fingerprint(clean)];
  return clean;
}

export function freshLimits(now: number): Limits {
  return { day: now, sent: 0, last: {} };
}

/** Saved counts are checked strictly; anything missing, changed or out of date starts a fresh day. */
export function validLimits(state: unknown, now: number): Limits {
  const value = state as Limits | null;
  const ok =
    !!value &&
    typeof value === 'object' &&
    Number.isFinite(value.day) &&
    now - value.day < DAY_MS &&
    Number.isInteger(value.sent) &&
    value.sent >= 0 &&
    !!value.last &&
    typeof value.last === 'object' &&
    !Array.isArray(value.last);
  if (!ok) return freshLimits(now);
  // A clock moved back keeps today's counts (resetting would let a changed clock lift the cap).
  if (value.day > now) value.day = now;
  return value;
}

/** Whether this error may be sent now; updates `limits` when it may. */
export function allow(limits: Limits, key: string, now: number): boolean {
  const last = Number(limits.last[key]);
  if ((Number.isFinite(last) && last <= now && now - last < REPEAT_MS) || limits.sent >= DAILY_LIMIT) return false;
  limits.sent += 1;
  limits.last[key] = now;
  return true;
}

/** The DSN if it is a valid GlitchTip one, else null (error tracking stays off). */
export function dsnFrom(value: string | undefined): string | null {
  const dsn = (value ?? '').trim();
  return DSN.test(dsn) ? dsn : null;
}

type Store = { get: () => Promise<string | null>; set: (value: string) => Promise<void> };

// Readable after the first unlock, so a crash while the phone is locked still finds the counts.
const STORE_OPTIONS = { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY };
const secureStore: Store = {
  get: () => SecureStore.getItemAsync(STORE_KEY, STORE_OPTIONS),
  set: (value) => SecureStore.setItemAsync(STORE_KEY, value, STORE_OPTIONS),
};

/** The `beforeSend` hook: scrub, then drop repeats and anything over the daily limit. Never throws. */
export function beforeSend(store: Store = secureStore, clock: () => number = Date.now) {
  let limits: Limits | null = null;
  // One read of the saved counts, shared by every event (a burst at start-up can't each load its own),
  // started now so the first crash doesn't wait on the Keychain.
  const loaded: Promise<unknown> = store
    .get()
    .then((text) => JSON.parse(text ?? 'null') as unknown)
    .catch(() => null);
  return async (event: Json): Promise<Json | null> => {
    try {
      const saved = await loaded;
      const now = clock();
      // First event: the saved counts; later ones: roll over to a new day when one has passed.
      limits = validLimits(limits ?? saved, now);
      const clean = scrub(event);
      if (!allow(limits, String((clean.fingerprint as string[])[0]), now)) return null;
      await store.set(JSON.stringify(limits)).catch(() => undefined);
      return clean;
    } catch {
      return null; // a failure in here drops the event; it is never reported itself
    }
  };
}

/** The phone's model and system, and the app's version. The SDK reads these natively, which is off here. */
function phoneContexts(): Json {
  // Some Android phones give the system's full build ID as its name.
  const system = Platform.OS === 'android' ? 'Android' : (Device.osName ?? undefined);
  return {
    device: { model: Device.modelName ?? undefined },
    os: { name: system, version: Device.osVersion ?? undefined },
    app: { app_version: Constants.expoConfig?.version },
  };
}

let started = false;
let sending = false;

/** Whether this build can send error reports at all. */
export function errorReportsBuiltIn(): boolean {
  return dsnFrom(process.env.EXPO_PUBLIC_GLITCHTIP_DSN) !== null;
}

/** Whether reports are being sent now. Can differ from the saved choice when the phone could not save it. */
export function errorReportsOn(): boolean {
  return started && sending;
}

/**
 * The visitor turned error reports on or off. Off works at once, even if it can't be saved; on only
 * after it is saved. Throws when the phone could not keep the choice.
 */
export function setErrorReports(on: boolean): void {
  sending = false;
  try {
    clearNativeCrashes();
  } catch (error) {
    // On: a crash from while reports were off could be sent, so stay off. Off: tried again at the next start.
    if (on) throw error;
  }
  saveReportsAllowed(on);
  if (on) initErrorTracking();
}

/** Start error tracking if EXPO_PUBLIC_GLITCHTIP_DSN holds a valid DSN and the visitor hasn't turned it off; true if it is on. */
export function initErrorTracking(value: string | undefined = process.env.EXPO_PUBLIC_GLITCHTIP_DSN): boolean {
  const dsn = dsnFrom(value);
  sending = dsn !== null && reportsAllowed();
  if (!dsn) return false;
  if (!sending) {
    try {
      clearNativeCrashes(); // one saved before reports were turned off
    } catch {
      // Not deleted, but never read either while reports are off.
    }
    return false;
  }
  if (!started) startReporter(dsn);
  started = true;
  for (const crash of startNativeCrashes()) Sentry.captureEvent(crash as Parameters<typeof Sentry.captureEvent>[0]);
  return true;
}

function startReporter(dsn: string): void {
  const hook = beforeSend();
  Sentry.init({
    dsn,
    environment: __DEV__ ? 'development' : 'production',
    sendDefaultPii: false,
    // Checked again after the hook, which waits for the phone's storage: turned off meanwhile, nothing goes.
    beforeSend: (async (event: Json) => {
      if (!sending) return null;
      const clean = await hook({ ...event, contexts: { ...(event.contexts as Json | undefined), ...phoneContexts() } });
      return sending ? clean : null;
    }) as unknown as NonNullable<Sentry.ReactNativeOptions['beforeSend']>,
    beforeBreadcrumb: () => null,
    beforeSendTransaction: () => null,
    beforeSendLog: () => null,
    // These count dropped errors, also ones from while reports were off, and send the counts later.
    sendClientReports: false,
    maxBreadcrumbs: 0,
    // Errors and crashes only: no tracing, profiling, sessions, replay, screenshots or logs.
    // Profiling and replay rates are left out on purpose: any number, even 0, installs their integrations.
    tracesSampleRate: 0,
    enableAutoSessionTracking: false,
    enableAutoPerformanceTracing: false,
    enableUserInteractionTracing: false,
    enableNativeFramesTracking: false,
    enableStallTracking: false,
    enableAppStartTracking: false,
    enableAppHangTracking: false,
    enableWatchdogTerminationTracking: false,
    enableAutoBreadcrumbTracking: false,
    enableCaptureFailedRequests: false,
    attachScreenshot: false,
    attachViewHierarchy: false,
    attachThreads: false,
    enableNative: false,
    enableNativeCrashHandling: false,
    integrations: (defaults) => defaults.filter((integration) => !DROPPED_INTEGRATIONS.has(integration.name)),
  });
}
