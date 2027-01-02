import { File } from 'expo-file-system';
import { ImageManipulator, SaveFormat } from 'expo-image-manipulator';

import { resizeFor } from './photo';
import type { Settings } from './settings';

/** Uploading artworks to a gallery event: pick photos, fill in their details, confirm the rights. */

export interface ArtworkDraft {
  uri: string;
  width: number;
  height: number;
  title: string;
  artist: string;
  medium: string;
  year: string;
  size: string;
  price: string;
  description: string;
}

export class UploadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'UploadError';
  }
}

export const MAX_PHOTOS = 10;
/** Sharp enough for the result screen and the matcher; about 0.5 MB a photo. */
export const UPLOAD_LONG_SIDE = 2048;
const UPLOAD_QUALITY = 0.85;
/** Ten photos on a weak signal need longer than a scan. */
const UPLOAD_TIMEOUT_MS = 180_000;

/** Field limits, the same as the API's. */
export const LIMITS = { title: 200, artist: 200, medium: 200, year: 40, size: 100, price: 60, description: 2000 } as const;
export const REQUIRED = ['title', 'artist', 'medium'] as const;

// ---------- the form ----------

export function emptyDraft(photo: { uri: string; width: number; height: number }): ArtworkDraft {
  return { ...photo, title: '', artist: '', medium: '', year: '', size: '', price: '', description: '' };
}

/** The required fields this draft still lacks, as labels. */
export function missingFields(draft: ArtworkDraft): string[] {
  const labels = { title: 'Title', artist: 'Artist', medium: 'Medium' };
  return REQUIRED.filter((field) => draft[field].trim() === '').map((field) => labels[field]);
}

/** Save is allowed once there are photos, every one is complete, and the rights are confirmed. */
export function canSave(drafts: ArtworkDraft[], rightsConfirmed: boolean): boolean {
  return rightsConfirmed && drafts.length > 0 && drafts.length <= MAX_PHOTOS && drafts.every((draft) => missingFields(draft).length === 0);
}

function optional(value: string): string | null {
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

/** What the API receives for one photo. */
export function detailsFor(draft: ArtworkDraft) {
  return {
    title: draft.title.trim(),
    artist: draft.artist.trim(),
    medium: draft.medium.trim(),
    year: optional(draft.year),
    size: optional(draft.size),
    price: optional(draft.price),
    description: optional(draft.description),
  };
}

// ---------- sending ----------

type Fetch = typeof fetch;

const MESSAGES: Record<number, string> = {
  401: 'The API key was refused. Check it in Settings.',
  403: "This key can't add artworks here. Ask the gallery for its upload key.",
  404: 'This event is no longer listed.',
  413: 'The photos are too large to send together. Try fewer at a time.',
  415: 'One of the photos is not a JPEG or PNG.',
  429: 'Too many uploads. Wait a minute and try again.',
  503: 'Uploads are switched off right now.',
};

/** Shrink a picked photo for upload; the server strips any location data as well. */
export async function prepareArtworkPhoto(photo: { uri: string; width: number; height: number }): Promise<{ uri: string }> {
  const context = ImageManipulator.manipulate(photo.uri);
  const size = resizeFor(photo.width, photo.height, UPLOAD_LONG_SIDE);
  if (size) context.resize(size);
  const image = await context.renderAsync();
  const result = await image.saveAsync({ compress: UPLOAD_QUALITY, format: SaveFormat.JPEG });
  return { uri: result.uri };
}

function detailOf(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return null;
  const detail = (body as Record<string, unknown>).detail;
  return typeof detail === 'string' && detail.length <= 200 ? detail : null;
}

/** Send the batch; resolves to how many artworks were saved. All are saved, or none. */
export async function uploadArtworks(
  settings: Settings,
  eventId: number,
  drafts: ArtworkDraft[],
  rightsConfirmed: boolean,
  { fetchImpl = fetch, prepare = prepareArtworkPhoto }: { fetchImpl?: Fetch; prepare?: typeof prepareArtworkPhoto } = {},
): Promise<number> {
  if (!Number.isSafeInteger(eventId) || eventId < 1) throw new UploadError('This event is no longer listed.');
  if (!canSave(drafts, rightsConfirmed)) throw new UploadError('Fill in Title, Artist and Medium for every photo, and confirm the rights.');
  const form = new FormData();
  for (const [index, draft] of drafts.entries()) {
    const small = await prepare(draft);
    form.append('images', new File(small.uri) as unknown as Blob, `artwork-${index + 1}.jpg`);
  }
  form.append('details', JSON.stringify(drafts.map(detailsFor)));
  form.append('rights_confirmed', 'true');

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), UPLOAD_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetchImpl(`${settings.apiUrl}/v1/events/${eventId}/artworks`, {
      method: 'POST',
      headers: { 'X-API-Key': settings.apiKey, Accept: 'application/json' },
      body: form,
      signal: controller.signal,
    });
  } catch {
    throw new UploadError(
      controller.signal.aborted ? 'The connection is too slow. Nothing was saved; try again.' : 'No connection to ArtLens. Check your signal or Wi-Fi.',
    );
  } finally {
    clearTimeout(timer);
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    if (response.status === 422) throw new UploadError(detailOf(body) ?? 'Some details are missing or too long.');
    // Which 503 it is, the server says itself: busy, can't save right now, or perhaps saved (#711). Without
    // words: a busy server says when to retry, and uploads switched off on the server send no Retry-After.
    if (response.status === 503) {
      const busy = response.headers?.get('Retry-After') ? 'ArtLens is busy. Try again in a moment.' : MESSAGES[503];
      throw new UploadError(detailOf(body) ?? busy);
    }
    throw new UploadError(MESSAGES[response.status] ?? 'ArtLens had a problem. Nothing was saved; try again.');
  }
  const artworks = typeof body === 'object' && body !== null ? (body as Record<string, unknown>).artworks : null;
  if (!Array.isArray(artworks)) throw new UploadError('ArtLens sent an unexpected answer.');
  return artworks.length;
}
