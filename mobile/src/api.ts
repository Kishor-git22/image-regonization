import { File } from 'expo-file-system';

import { MAX_ATTEMPTS, REQUEST_TIMEOUT_MS, RETRY_BASE_MS } from './config';
import { type Area, readArea } from './matchArea';
import type { Photo } from './photo';
import type { Settings } from './settings';

export interface Artwork {
  id: string;
  title: string;
  date: string | null;
  medium: string | null;
  imageUrl: string;
  source: string;
  sourceUrl: string | null;
  creditLine: string | null;
  /** Only for artworks uploaded to a gallery event. */
  gallery?: GalleryDetails;
}

export interface PaletteColour {
  hex: string;
  /** 0–1: how much of the picture this colour covers. */
  share: number;
}

export interface GalleryDetails {
  event: { name: string; gallery: string; city: string | null; startsOn: string; endsOn: string } | null;
  price: string | null;
  palette: PaletteColour[];
  /** API path of the line drawing, loaded with the key in a header like the image. */
  skeletonUrl: string | null;
}

export interface Artist {
  name: string;
  life: string | null;
}

export interface Candidate {
  artwork: Artwork;
  artist: Artist | null;
}

export type ScanResult =
  | { status: 'match'; artwork: Artwork; artist: Artist | null; duplicates: Candidate[]; matchArea?: Area | null }
  | { status: 'candidates'; candidates: Candidate[] }
  | { status: 'no_match'; nearest?: Candidate };

/** A failure the user can read. `retry` says whether trying again might help. */
export class ScanError extends Error {
  constructor(
    message: string,
    readonly retry: boolean,
    /** The HTTP status when the server answered, so a refused key (401) can be told apart. */
    readonly status?: number,
  ) {
    super(message);
    this.name = 'ScanError';
  }
}

const MESSAGES: Record<number, string> = {
  401: 'The API key was refused. Check it in Settings.',
  413: 'The photo is too large to send.',
  415: 'The photo format was not accepted.',
  422: 'The photo could not be read. Try another one.',
  429: 'Too many scans in a minute. Wait a moment and try again.',
};

type Fetch = typeof fetch;
type Sleep = (ms: number) => Promise<void>;
const sleep: Sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---------- reading the response; nothing from the network is trusted ----------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

/** Only images served by this API are loaded, so the API key is never sent anywhere else. */
const IMAGE_PATH = /^\/v1\/artworks\/[A-Za-z0-9:_-]{1,100}\/image$/;
const WEB_LINK = /^https:\/\//;
const SKELETON_PATH = /^\/v1\/artworks\/[A-Za-z0-9:_-]{1,100}\/skeleton$/;
const HEX = /^#[0-9a-fA-F]{6}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MAX_COLOURS = 8;

function readPalette(value: unknown): PaletteColour[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, MAX_COLOURS).flatMap((item) => {
    if (!isRecord(item) || typeof item.hex !== 'string' || !HEX.test(item.hex)) return [];
    const share = item.share;
    if (typeof share !== 'number' || !Number.isFinite(share) || share < 0 || share > 1) return [];
    return [{ hex: item.hex.toLowerCase(), share }];
  });
}

function readEvent(value: unknown): GalleryDetails['event'] {
  if (!isRecord(value)) return null;
  const name = text(value.name);
  const gallery = text(value.gallery);
  const startsOn = text(value.starts_on);
  const endsOn = text(value.ends_on);
  if (!name || !gallery || !startsOn || !endsOn || !DAY.test(startsOn) || !DAY.test(endsOn)) return null;
  return { name, gallery, city: text(value.city), startsOn, endsOn };
}

function readGallery(value: Record<string, unknown>): GalleryDetails | undefined {
  // Only gallery uploads carry these fields; museum works never do.
  if (!('palette' in value) && !('event' in value) && !('skeleton_url' in value)) return undefined;
  const skeletonUrl = text(value.skeleton_url);
  return {
    event: readEvent(value.event),
    price: text(value.price),
    palette: readPalette(value.palette),
    skeletonUrl: skeletonUrl && SKELETON_PATH.test(skeletonUrl) ? skeletonUrl : null,
  };
}

function readArtwork(value: unknown): Artwork | null {
  if (!isRecord(value)) return null;
  const id = text(value.id);
  const title = text(value.title);
  const imageUrl = text(value.image_url);
  const source = text(value.source);
  if (!id || !title || !imageUrl || !IMAGE_PATH.test(imageUrl) || !source) return null;
  const sourceUrl = text(value.source_url);
  return {
    id,
    title,
    date: text(value.date),
    medium: text(value.medium),
    imageUrl,
    source,
    sourceUrl: sourceUrl && WEB_LINK.test(sourceUrl) ? sourceUrl : null,
    creditLine: text(value.credit_line),
    gallery: readGallery(value),
  };
}

function readArtist(value: unknown): Artist | null {
  if (!isRecord(value)) return null;
  const name = text(value.name);
  return name ? { name, life: text(value.life) } : null;
}

function readCandidates(value: unknown): Candidate[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (!isRecord(item)) return [];
    // Candidates are artwork records with an `artist` field; duplicates are artwork records alone.
    const artwork = readArtwork(isRecord(item.artwork) ? item.artwork : item);
    return artwork ? [{ artwork, artist: readArtist(item.artist) }] : [];
  });
}

/** Turn a /v1/scan response body into a ScanResult, or throw if it is not one. */
export function readScanResult(body: unknown): ScanResult {
  if (!isRecord(body)) throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
  if (body.status === 'match') {
    const artwork = readArtwork(body.artwork);
    if (!artwork) throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
    return {
      status: 'match',
      artwork,
      artist: readArtist(body.artist),
      duplicates: readCandidates(body.duplicates),
      matchArea: readArea(body.match_area),
    };
  }
  if (body.status === 'candidates') {
    const candidates = readCandidates(body.candidates);
    return candidates.length ? { status: 'candidates', candidates } : { status: 'no_match' };
  }
  if (body.status === 'no_match') {
    // The closest artwork, only ever shown as "it may not be the same".
    const [nearest] = isRecord(body.nearest) ? readCandidates([body.nearest]) : [];
    return nearest ? { status: 'no_match', nearest } : { status: 'no_match' };
  }
  throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
}

// ---------- calling the API ----------

async function attempt(photo: Photo, settings: Settings, fetchImpl: Fetch, device: Record<string, string>): Promise<ScanResult> {
  const form = new FormData();
  // Expo's fetch reads a file part through the Blob interface; the old { uri, name, type }
  // object is refused with "Unsupported FormDataPart implementation".
  form.append('image', new File(photo.uri) as unknown as Blob, 'scan.jpg');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetchImpl(`${settings.apiUrl}/v1/scan`, {
      method: 'POST',
      headers: { ...device, 'X-API-Key': settings.apiKey, Accept: 'application/json' },
      body: form,
      signal: controller.signal,
    });
  } catch (error: unknown) {
    // The address and the technical reason go to the developer log (Expo) only; the key is never part of it.
    const reason = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
    console.warn(`scan request to ${settings.apiUrl} failed: ${reason}`);
    throw new ScanError(
      controller.signal.aborted
        ? 'The connection is very slow, so the scan did not go through.'
        : 'No connection to ArtLens. Check your signal or Wi-Fi.',
      true,
    );
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    const known = MESSAGES[response.status];
    // Only server errors are worth retrying; a refused request, or the per-minute limit, won't change in seconds.
    throw new ScanError(known ?? 'ArtLens had a problem. Please try again.', !known, response.status);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
  }
  return readScanResult(body);
}

/**
 * Send a prepared photo to /v1/scan. Network failures, timeouts and server errors are retried
 * with a growing wait; a refused request (4xx other than 429) is not.
 */
export async function scan(
  photo: Photo,
  settings: Settings,
  { fetchImpl = fetch, wait = sleep, device = {} }: { fetchImpl?: Fetch; wait?: Sleep; device?: Record<string, string> } = {},
): Promise<ScanResult> {
  let last: ScanError | null = null;
  for (let index = 0; index < MAX_ATTEMPTS; index += 1) {
    if (index > 0) await wait(RETRY_BASE_MS * 2 ** (index - 1));
    try {
      return await attempt(photo, settings, fetchImpl, device);
    } catch (error: unknown) {
      if (!(error instanceof ScanError) || !error.retry) throw error;
      last = error;
    }
  }
  throw last ?? new ScanError('ArtLens had a problem. Please try again.', true);
}

/** Where to load an artwork's image from, with the key in a header rather than the URL. */
export function imageSource(
  settings: Settings,
  artwork: Artwork,
  device: Record<string, string> = {},
): { uri: string; headers: Record<string, string> } {
  return { uri: `${settings.apiUrl}${artwork.imageUrl}`, headers: { ...device, 'X-API-Key': settings.apiKey } };
}
