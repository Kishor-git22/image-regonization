import { File } from 'expo-file-system';

import { ScanError } from './api';
import { REQUEST_TIMEOUT_MS } from './config';
import type { Photo } from './photo';
import type { Settings } from './settings';

/**
 * "Help improve ArtLens" (#494): sending one photo that found no match, only after the visitor
 * agrees, and deleting it with its code. These requests carry the key but never the phone's model
 * or install id, so the server has nothing to keep about who sent a photo.
 */

/** The API's limit for the artwork's name. */
export const MAX_NAME = 200;
/** What the server's codes look like; only this is ever shown as one. */
const CODE = /^[A-Z0-9-]{10,64}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const UNEXPECTED = 'The server sent an unexpected answer.';

export interface Sent {
  code: string;
  /** The day it is deleted by itself, as YYYY-MM-DD. */
  deleteOn: string;
}

type Fetch = typeof fetch;

async function request(settings: Settings, path: string, form: FormData | null, messages: Record<number, string>, fetchImpl: Fetch): Promise<Record<string, unknown>> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetchImpl(`${settings.apiUrl}${path}`, {
      method: form ? 'POST' : 'GET',
      headers: { 'X-API-Key': settings.apiKey, Accept: 'application/json' },
      body: form ?? undefined,
      signal: controller.signal,
    }).catch(() => {
      throw new ScanError(controller.signal.aborted ? 'The connection is too slow. Try again.' : 'No connection to ArtLens. Check your signal or Wi-Fi.', true);
    });
    if (!response.ok) {
      throw new ScanError(messages[response.status] ?? 'ArtLens had a problem. Please try again.', true, response.status);
    }
    const body: unknown = await response.json().catch(() => null);
    if (typeof body !== 'object' || body === null || Array.isArray(body)) throw new ScanError(UNEXPECTED, true);
    return body as Record<string, unknown>;
  } finally {
    clearTimeout(timer);
  }
}

/** For how many days a photo is kept, or null while the server takes none (or can't be reached). */
export async function photosWanted(settings: Settings, fetchImpl: Fetch = fetch): Promise<number | null> {
  try {
    const body = await request(settings, '/v1/contributions', null, {}, fetchImpl);
    const days = body.keep_days;
    return body.open === true && typeof days === 'number' && Number.isSafeInteger(days) && days > 0 ? days : null;
  } catch {
    return null; // the button is an extra: without an answer it just isn't offered
  }
}

/** Send one photo its sender agreed to send. `name` is null when they don't know the artwork. */
export async function sendPhoto(photo: Photo, name: string | null, settings: Settings, fetchImpl: Fetch = fetch): Promise<Sent> {
  const form = new FormData();
  form.append('image', new File(photo.uri) as unknown as Blob, 'photo.jpg');
  form.append('consent', 'true');
  if (name?.trim()) form.append('title', name.trim());
  const body = await request(
    settings,
    '/v1/contributions',
    form,
    {
      401: 'The API key was refused. Check it in Settings.',
      404: 'ArtLens is not taking photos right now.',
      422: 'The photo could not be read.',
      429: 'Too many photos today. Try again tomorrow.',
      503: 'ArtLens is not taking photos right now.',
    },
    fetchImpl,
  );
  if (typeof body.code !== 'string' || !CODE.test(body.code) || typeof body.delete_on !== 'string' || !DAY.test(body.delete_on)) {
    throw new ScanError(UNEXPECTED, true);
  }
  return { code: body.code, deleteOn: body.delete_on };
}

/** Delete a sent photo with its code. */
export async function deletePhoto(code: string, settings: Settings, fetchImpl: Fetch = fetch): Promise<void> {
  const form = new FormData();
  form.append('code', code.trim());
  await request(
    settings,
    '/v1/contributions/delete',
    form,
    {
      401: 'The API key was refused. Check it in Settings.',
      404: 'No photo has this code. It may already be deleted.',
      422: 'That is not a code. Check it and try again.',
      429: 'Too many tries. Wait a minute and try again.',
    },
    fetchImpl,
  );
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "2027-03-31" as "31 Mar 2027". */
export function formatDay(day: string): string {
  const [year, month, date] = day.split('-').map(Number);
  return `${date} ${MONTHS[month - 1]} ${year}`;
}
