import { Directory, File, Paths } from 'expo-file-system';

import { type ScanResult, ScanError, readScanResult } from './api';
import type { Photo } from './photo';

/**
 * Scans that failed for lack of signal, kept in the app's private folder and sent when the
 * phone is back online. Switched by EXPO_PUBLIC_OFFLINE_QUEUE (see features.ts).
 *
 * Only failures that might clear up on their own are kept (no connection, timeout, server
 * error). A refused key, a bad photo or the per-minute limit are never queued. At most
 * MAX_QUEUED photos are kept, each for at most MAX_AGE_MS, and each is deleted once scanned.
 *
 * The answer to such a scan, without the photo, is kept in a small file of its own until the
 * visitor opens or dismisses it, for at most ANSWER_MAX_AGE_MS after the scan. One file each, so
 * a damaged one costs one answer. Scans given up without an answer are counted until the visitor
 * has seen it.
 */

export const MAX_QUEUED = 5;
export const MAX_AGE_MS = 24 * 60 * 60 * 1000;
/** Long enough to look up a weekend's scans back at home. */
export const ANSWER_MAX_AGE_MS = 7 * MAX_AGE_MS;

export interface Queued {
  id: string;
  file: string;
  width: number;
  height: number;
  createdAt: number;
}

export interface Finished {
  id: string;
  /** The server that answered: its artworks and images are not on another one. */
  server: string;
  createdAt: number;
  result: ScanResult;
}

type Send = (photo: Photo) => Promise<ScanResult>;

const folder = () => new Directory(Paths.document, 'scan-queue');
const indexFile = () => new File(folder(), 'queue.json');

const lostFile = () => new File(folder(), 'lost.json');

const ANSWER_END = '.answer.json';
/** Goes up when the stored shape changes: an answer another app version wrote differently is dropped, not shown broken. */
const ANSWER_VERSION = 1;
const answerFile = (id: string) => new File(folder(), `${id}${ANSWER_END}`);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isQueued(item: unknown): item is Queued {
  return (
    isRecord(item) &&
    typeof item.id === 'string' &&
    typeof item.file === 'string' &&
    item.file === `${item.id}.jpg` &&
    /^[0-9a-z-]{1,64}\.jpg$/.test(item.file) &&
    typeof item.width === 'number' &&
    typeof item.height === 'number' &&
    typeof item.createdAt === 'number'
  );
}

/** Answered or given up since the app opened. A full phone may not let them off the list, but they are done. */
const settled = new Set<string>();

export async function readQueue(): Promise<Queued[]> {
  const index = indexFile();
  if (!index.exists) return [];
  try {
    const parsed: unknown = JSON.parse(await index.text());
    return Array.isArray(parsed) ? parsed.filter(isQueued).filter(({ id }) => !settled.has(id)) : [];
  } catch {
    return []; // a damaged index is dropped rather than blocking every later scan
  }
}

let lastTurn: Promise<unknown> = Promise.resolve();

/** One change to a file at a time, so a scan saved while others are being sent is never lost. */
function inTurn<T>(work: () => Promise<T>): Promise<T> {
  const run = lastTurn.then(work);
  lastTurn = run.catch(() => undefined);
  return run;
}

/** Write the list without the settled scans. With a full phone it stays as it is until the next time. */
async function tidyQueue(): Promise<void> {
  await inTurn(async () => indexFile().write(JSON.stringify(await readQueue()))).catch(() => undefined);
}

/** A file the phone will not delete now goes later, once it is too old. */
function remove(file: File): void {
  try {
    if (file.exists) file.delete();
  } catch {
    // Never stops the other scans.
  }
}

const forget = (item: Queued) => remove(new File(folder(), item.file));

function savedFiles(): File[] {
  const dir = folder();
  return dir.exists ? dir.list().filter((entry) => entry instanceof File) : [];
}

// ---------- scans given up ----------

/** Could not be written: counted here until it can, or until the app closes. */
let unsavedLost = 0;

/** Scans given up without an answer since the visitor last closed that message. */
export async function readLost(): Promise<number> {
  const file = lostFile();
  try {
    const saved: unknown = file.exists ? JSON.parse(await file.text()) : 0;
    return unsavedLost + (typeof saved === 'number' && Number.isSafeInteger(saved) && saved > 0 ? saved : 0);
  } catch {
    return unsavedLost;
  }
}

async function addLost(count: number): Promise<void> {
  await inTurn(async () => {
    const total = (await readLost()) + count;
    try {
      await lostFile().write(JSON.stringify(total));
      unsavedLost = 0;
    } catch {
      unsavedLost += count;
    }
  });
}

/** The visitor has seen it. */
export async function clearLost(): Promise<void> {
  await inTurn(async () => {
    unsavedLost = 0;
    remove(lostFile());
  });
}

/**
 * Photos missing from the list (it was damaged, or the app closed while saving) go at the same age
 * as the others. Returns how many.
 */
function removeStrays(items: Queued[], now: number): number {
  const listed = new Set(items.map((item) => item.file));
  const strays = savedFiles().filter(({ name }) => name.endsWith('.jpg') && !listed.has(name) && now - Number.parseInt(name, 10) > MAX_AGE_MS);
  strays.forEach(remove);
  return strays.filter((file) => !file.exists && !settled.has(file.name.slice(0, -'.jpg'.length))).length;
}

// ---------- answers ----------

/** A stored result with the server's own names again, so readScanResult checks it as strictly as a fresh answer. */
function asSent(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(asSent);
  if (!isRecord(value)) return value;
  // The server sends a gallery's details as part of the artwork itself.
  const { gallery, ...rest } = value;
  const flat = isRecord(gallery) ? { ...rest, ...gallery } : value;
  return Object.fromEntries(Object.entries(flat).map(([key, field]) => [key.replace(/[A-Z]/g, (letter) => `_${letter.toLowerCase()}`), asSent(field)]));
}

async function readAnswer(file: File): Promise<Finished | null> {
  try {
    const saved: unknown = JSON.parse(await file.text());
    if (!isRecord(saved) || saved.version !== ANSWER_VERSION || typeof saved.server !== 'string' || typeof saved.createdAt !== 'number') return null;
    return { id: file.name.slice(0, -ANSWER_END.length), server: saved.server, createdAt: saved.createdAt, result: readScanResult(asSent(saved.result)) };
  } catch {
    return null; // cut off while it was written, or damaged
  }
}

async function saveAnswer({ id, ...answer }: Finished): Promise<void> {
  await answerFile(id).write(JSON.stringify({ version: ANSWER_VERSION, ...answer }));
}

/**
 * Answers not opened yet, oldest first. Each file is deleted a week after its scan, whose time its
 * name starts with. A damaged one is skipped until then: it may be one still being written.
 */
export async function readAnswers(now = Date.now()): Promise<Finished[]> {
  const answers: Finished[] = [];
  for (const file of savedFiles().filter(({ name }) => name.endsWith(ANSWER_END))) {
    if (now - Number.parseInt(file.name, 10) > ANSWER_MAX_AGE_MS) {
      remove(file);
      continue;
    }
    const answer = await readAnswer(file);
    if (answer) answers.push(answer);
  }
  return answers.sort((a, b) => a.createdAt - b.createdAt);
}

/** The visitor opened or dismissed this answer. */
export function forgetAnswer(id: string): void {
  remove(answerFile(id));
}

// ---------- waiting scans ----------

/** Whether a failed scan is worth keeping for later. */
export function shouldQueue(error: unknown): boolean {
  return error instanceof ScanError && error.retry;
}

/** The scan being sent at this moment. */
let sending: string | null = null;

/** Keep a prepared photo until there is signal. Returns how many are now waiting. */
export async function enqueue(photo: Photo, now = Date.now()): Promise<number> {
  const dir = folder();
  if (!dir.exists) dir.create();
  const id = `${now}-${Math.floor(Math.random() * 1e6)}`;
  const target = new File(dir, `${id}.jpg`);
  await new File(photo.uri).copy(target);
  const { waiting, evicted } = await inTurn(async () => {
    const items = [...(await readQueue()), { id, file: `${id}.jpg`, width: photo.width, height: photo.height, createdAt: now }];
    // The one being sent now keeps its place: its answer is on the way.
    const oldest = items.filter((item) => item.id !== sending).slice(0, Math.max(0, items.length - MAX_QUEUED));
    const kept = items.filter((item) => !oldest.includes(item));
    await indexFile().write(JSON.stringify(kept));
    oldest.forEach(forget);
    return { waiting: kept.length, evicted: oldest.length };
  }).catch((error: unknown) => {
    remove(target); // not saved, and the visitor is told so now
    throw error;
  });
  if (evicted) await addLost(evicted);
  return waiting;
}

/** Still no signal, or too many scans this minute: the scan keeps its place and is tried again later. */
function shouldWait(error: unknown): boolean {
  return shouldQueue(error) || (error instanceof ScanError && error.status === 429);
}

let flushing = false;

/**
 * Send every waiting photo to `server`, oldest first. Stops at the first failure that waiting might
 * clear up, keeping the rest for next time. Returns the scans that finished; those given up are
 * counted (readLost).
 *
 * The answer is saved before the photo goes, so an app closed in between neither loses it nor sends
 * the photo twice. Only a phone too full to save it keeps the answer in memory alone.
 */
export async function flush(send: Send, server: string, now = Date.now()): Promise<Finished[]> {
  if (flushing) return [];
  flushing = true;
  const finished: Finished[] = [];
  try {
    if (settled.size) await tidyQueue();
    const items = await readQueue();
    const strays = removeStrays(items, now);
    if (strays) await addLost(strays);
    for (const item of items) {
      const listed = await inTurn(async () => {
        sending = item.id;
        return (await readQueue()).some(({ id }) => id === item.id);
      });
      // A newer scan took its place meanwhile, and it was counted then.
      if (!listed) continue;
      const photo = new File(folder(), item.file);
      const answer = answerFile(item.id);
      // Otherwise it was answered just before the app closed, and only has to be tidied away.
      if (!answer.exists || !(await readAnswer(answer))) {
        if (now - item.createdAt > MAX_AGE_MS || !photo.exists) {
          await addLost(1);
        } else {
          try {
            const result = await send({ uri: photo.uri, width: item.width, height: item.height });
            const done = { id: item.id, server, createdAt: item.createdAt, result };
            finished.push(done);
            await saveAnswer(done).catch(() => undefined);
          } catch (error: unknown) {
            if (shouldWait(error)) break;
            await addLost(1); // refused for a reason waiting will not fix
          }
        }
      }
      settled.add(item.id);
      remove(photo);
      await tidyQueue();
    }
    return finished;
  } finally {
    flushing = false;
    sending = null;
  }
}
