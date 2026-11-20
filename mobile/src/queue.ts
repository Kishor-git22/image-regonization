import { Directory, File, Paths } from 'expo-file-system';

import { type ScanResult, ScanError } from './api';
import type { Photo } from './photo';

/**
 * Scans that failed for lack of signal, kept in the app's private folder and sent when the
 * phone is back online. Switched by EXPO_PUBLIC_OFFLINE_QUEUE (see features.ts).
 *
 * Only failures that might clear up on their own are kept (no connection, timeout, server
 * error). A refused key, a bad photo or the per-minute limit are never queued. At most
 * MAX_QUEUED photos are kept, each for at most MAX_AGE_MS, and each is deleted once scanned.
 */

export const MAX_QUEUED = 5;
export const MAX_AGE_MS = 24 * 60 * 60 * 1000;

export interface Queued {
  id: string;
  file: string;
  width: number;
  height: number;
  createdAt: number;
}

export interface Finished {
  id: string;
  createdAt: number;
  result: ScanResult;
}

type Send = (photo: Photo) => Promise<ScanResult>;

const folder = () => new Directory(Paths.document, 'scan-queue');
const indexFile = () => new File(folder(), 'queue.json');

function isQueued(value: unknown): value is Queued {
  if (typeof value !== 'object' || value === null) return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.id === 'string' &&
    typeof item.file === 'string' &&
    /^[0-9a-z-]{1,64}\.jpg$/.test(item.file) &&
    typeof item.width === 'number' &&
    typeof item.height === 'number' &&
    typeof item.createdAt === 'number'
  );
}

export async function readQueue(): Promise<Queued[]> {
  const index = indexFile();
  if (!index.exists) return [];
  try {
    const parsed: unknown = JSON.parse(await index.text());
    return Array.isArray(parsed) ? parsed.filter(isQueued) : [];
  } catch {
    return []; // a damaged index is dropped rather than blocking every later scan
  }
}

async function writeQueue(items: Queued[]): Promise<void> {
  await indexFile().write(JSON.stringify(items));
}

function forget(item: Queued): void {
  const file = new File(folder(), item.file);
  if (file.exists) file.delete();
}

/** Whether a failed scan is worth keeping for later. */
export function shouldQueue(error: unknown): boolean {
  return error instanceof ScanError && error.retry;
}

/** Keep a prepared photo until there is signal. Returns how many are now waiting. */
export async function enqueue(photo: Photo, now = Date.now()): Promise<number> {
  const dir = folder();
  if (!dir.exists) dir.create();
  const id = `${now}-${Math.floor(Math.random() * 1e6)}`;
  const target = new File(dir, `${id}.jpg`);
  await new File(photo.uri).copy(target);
  const items = [...(await readQueue()), { id, file: `${id}.jpg`, width: photo.width, height: photo.height, createdAt: now }];
  const kept = items.slice(-MAX_QUEUED);
  items.slice(0, items.length - kept.length).forEach(forget);
  await writeQueue(kept);
  return kept.length;
}

let flushing = false;

/**
 * Send every waiting photo, oldest first. Stops at the first failure that suggests there is
 * still no signal, keeping the rest for next time. Returns the scans that finished.
 */
export async function flush(send: Send, now = Date.now()): Promise<Finished[]> {
  if (flushing) return [];
  flushing = true;
  try {
    const items = await readQueue();
    const finished: Finished[] = [];
    const remaining: Queued[] = [];
    let offline = false;
    for (const item of items) {
      if (offline) {
        remaining.push(item);
      } else if (now - item.createdAt > MAX_AGE_MS) {
        forget(item);
      } else if (!new File(folder(), item.file).exists) {
        // The photo is gone (cleared by the phone): sending would fail forever and look like no signal.
        continue;
      } else {
        try {
          const photo = { uri: new File(folder(), item.file).uri, width: item.width, height: item.height };
          finished.push({ id: item.id, createdAt: item.createdAt, result: await send(photo) });
          forget(item);
        } catch (error: unknown) {
          if (shouldQueue(error)) {
            offline = true;
            remaining.push(item);
          } else {
            forget(item); // refused for a reason waiting will not fix
          }
        }
      }
    }
    await writeQueue(remaining);
    return finished;
  } finally {
    flushing = false;
  }
}
