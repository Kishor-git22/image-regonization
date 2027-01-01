/**
 * Crashes in the app's Android code (#404): Kotlin, Java and C++, such as the camera and the frame finder.
 *
 * The Sentry SDK's own native side stays off: it writes uncleaned crash data to the phone, and sends saved
 * reports without asking `beforeSend` again. Instead modules/native-crashes hands over the crashes since the
 * last start, and this rebuilds each as an event holding only the error's type, its message, the crashed
 * thread's stack frames and the time. errors.ts sends it like a JS error: same filter, limits and switch.
 * Android's record of a C++ crash also holds memory, registers and logs; those are skipped, never copied.
 * On iPhone the module is not there, so native crashes are not reported.
 */
import { requireOptionalNativeModule } from 'expo';

import { withoutPaths } from './filePaths';

type Json = Record<string, unknown>;
type Crash = { time: number; java?: string; record?: Uint8Array };
type NativeCrashes = { start: () => Crash[]; clear: () => void };

const MAX_FRAMES = 30;
const MAX_EXCEPTIONS = 5;
const MAX_TEXT = 2000;
/** From an address (file://, content://, https://) to the end: Android code's addresses can name a file, so none is kept. */
const ADDRESS = /:\/\/[^]*/;
/** Parts of the system every abort and many crashes end in; the frame that called them says more. */
const SYSTEM = /^(?:libc|libc\+\+(?:_shared)?|libart|libbase|liblog)\.so$/;

/** The SDK gives every other frame the JavaScript bundle's file name. For C++ too: it knows no closer word. */
const NOT_JS = { platform: 'java' };

const nativeCrashes = () => requireOptionalNativeModule<NativeCrashes>('ArtLensNativeCrashes');

/** The first line only, without file paths and addresses. `scrub` in errors.ts takes the other secrets out. */
function message(text: unknown): string | undefined {
  return typeof text === 'string' ? withoutPaths(text.split('\n')[0].slice(0, MAX_TEXT).replace(ADDRESS, ':[redacted]')) : undefined;
}

function javaExceptions(text: string): Json[] {
  const saved = JSON.parse(text) as { type?: unknown; value?: unknown; frames?: Json[] }[];
  return saved
    .slice(0, MAX_EXCEPTIONS)
    .map((item) => ({
      type: item.type, // in full: release builds shorten it, and the name map needs all of it
      value: message(item.value),
      mechanism: { type: 'UncaughtExceptionHandler', handled: false },
      stacktrace: {
        // Java lists the crashed function first; events list it last.
        frames: (item.frames ?? [])
          .slice(0, MAX_FRAMES)
          .map(({ module, function: name, filename, lineno }) => ({
            ...NOT_JS,
            module,
            function: name,
            // Release builds put the name map's long ID here; its start is enough to find the map.
            ...(typeof filename === 'string' ? { filename: filename.replace(/^(r8-map-id-[0-9a-f]{8})[0-9a-f]+$/, '$1') } : {}),
            ...(typeof lineno === 'number' && lineno > 0 ? { lineno } : {}),
          }))
          .reverse(),
      },
    }))
    .reverse(); // the cause comes first
}

type Field = { id: number; value: number; bytes: Uint8Array | null };

/** The fields of one protobuf message. Throws when it is cut off or damaged. */
function* fields(data: Uint8Array): Generator<Field> {
  let at = 0;
  const varint = () => {
    let value = 0;
    for (let shift = 0; shift < 70; shift += 7) {
      if (at >= data.length) break;
      const byte = data[at++];
      value += (byte & 127) * 2 ** shift;
      if (byte < 128) return value;
    }
    throw new Error('Damaged crash record');
  };
  while (at < data.length) {
    const tag = varint();
    const id = Math.floor(tag / 8);
    const kind = tag % 8;
    if (kind === 0) {
      yield { id, value: varint(), bytes: null };
      continue;
    }
    const size = kind === 2 ? varint() : kind === 1 ? 8 : kind === 5 ? 4 : NaN;
    if (!(at + size <= data.length)) throw new Error('Damaged crash record');
    if (kind === 2) yield { id, value: 0, bytes: data.subarray(at, at + size) };
    at += size;
  }
}

/** Plain text; other characters are not needed in code names and become "?". */
function ascii(bytes: Uint8Array | null): string {
  return Array.from((bytes ?? new Uint8Array()).subarray(0, MAX_TEXT), (byte) => (byte < 128 ? String.fromCharCode(byte) : '?')).join('');
}

/** One frame of a C++ stack: BacktraceFrame in Android's tombstone.proto. */
function cppFrame(data: Uint8Array): Json {
  let address = 0;
  let name = '';
  let file = '';
  for (const { id, value, bytes } of fields(data)) {
    if (id === 1) address = value;
    if (id === 4) name = ascii(bytes);
    if (id === 6) file = ascii(bytes);
  }
  return {
    ...NOT_JS,
    // "/data/app/<random>/base.apk!libname.so" → "libname.so"
    filename: file.slice(Math.max(file.lastIndexOf('/'), file.lastIndexOf('!')) + 1),
    // Without a name, the place in the library, which ndk's llvm-symbolizer turns into one.
    function: name.replace(/\.(?:__uniq|llvm)\.\d+/g, '').replace(/::/g, '.').replace(/[(),*&]+/g, ' ').trim() || `0x${address.toString(16)}`,
  };
}

/** The crash in Android's own record: Tombstone in its tombstone.proto. Only the fields named here are read. */
function cppException(record: Uint8Array): Json {
  let crashed = 0;
  let type = '';
  let code = '';
  let abort = '';
  const threads: Uint8Array[] = [];
  for (const { id, value, bytes } of fields(record)) {
    if (id === 6) crashed = value;
    if (id === 10 && bytes) {
      for (const part of fields(bytes)) {
        if (part.id === 2) type = ascii(part.bytes);
        if (part.id === 4) code = ascii(part.bytes);
      }
    }
    if (id === 14) abort = ascii(bytes);
    if (id === 16 && bytes) threads.push(bytes);
  }
  let frames: Json[] = [];
  for (const entry of threads) {
    const parts = [...fields(entry)];
    if (parts.find((part) => part.id === 1)?.value !== crashed) continue;
    const thread = parts.find((part) => part.id === 2)?.bytes;
    if (!thread) continue;
    for (const part of fields(thread)) if (part.id === 4 && part.bytes && frames.length < 2 * MAX_FRAMES) frames.push(cppFrame(part.bytes));
  }
  if (!type || !frames.length) throw new Error('Crash record without a crash');
  const own = frames.findIndex((frame) => !SYSTEM.test(String(frame.filename)));
  frames = frames.slice(Math.max(own, 0), Math.max(own, 0) + MAX_FRAMES).reverse();
  return {
    type,
    value: message([code, abort].filter(Boolean).join(': ')),
    mechanism: { type: 'tombstone', handled: false },
    stacktrace: { frames },
  };
}

/** A crash as an event, or null when it can't be read for certain. */
export function crashEvent(crash: Crash): Json | null {
  try {
    if (!Number.isFinite(crash.time)) return null;
    const values = crash.record ? [cppException(crash.record)] : javaExceptions(crash.java ?? '');
    if (!values.length) return null;
    return { platform: crash.record ? 'native' : 'java', level: 'fatal', timestamp: crash.time / 1000, exception: { values } };
  } catch {
    return null;
  }
}

/** Watch for native crashes, and return the ones since the last start as events. Never throws. */
export function startNativeCrashes(): Json[] {
  try {
    const crashes = nativeCrashes()?.start() ?? [];
    return crashes.map(crashEvent).filter((event) => event !== null);
  } catch {
    return [];
  }
}

/** Stop watching and delete anything saved. Throws when the phone could not delete it. */
export function clearNativeCrashes(): void {
  nativeCrashes()?.clear();
}
