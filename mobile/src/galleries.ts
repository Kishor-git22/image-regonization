import { REQUEST_TIMEOUT_MS } from './config';
import type { Settings } from './settings';

/** Galleries in India and their events, which usually run Friday to Sunday. */

export interface Gallery {
  id: number;
  name: string;
  city: string;
  latitude: number;
  longitude: number;
  hasEvents: boolean;
}

export interface GalleryEvent {
  id: number;
  name: string;
  description: string | null;
  /** YYYY-MM-DD */
  startsOn: string;
  endsOn: string;
  /** Artworks galleries have uploaded to this event. */
  artworkCount: number;
}

export type EventStatus = 'upcoming' | 'on-now' | 'past';

export class GalleryError extends Error {
  constructor(
    message: string,
    /** Whether it may clear up by itself, such as no signal. */
    readonly retry = false,
  ) {
    super(message);
    this.name = 'GalleryError';
  }
}

type Fetch = typeof fetch;

// ---------- reading the response; nothing from the network is trusted ----------

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const MAX_TEXT = 200;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown, max = MAX_TEXT): string | null {
  return typeof value === 'string' && value.length > 0 && value.length <= max ? value : null;
}

function id(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null;
}

function between(value: unknown, low: number, high: number): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= low && value <= high ? value : null;
}

function readGallery(value: unknown): Gallery | null {
  if (!isRecord(value)) return null;
  const galleryId = id(value.id);
  const name = text(value.name);
  const city = text(value.city);
  const latitude = between(value.latitude, -90, 90);
  const longitude = between(value.longitude, -180, 180);
  if (galleryId === null || !name || !city || latitude === null || longitude === null) return null;
  return { id: galleryId, name, city, latitude, longitude, hasEvents: value.has_events === true };
}

function readEvent(value: unknown): GalleryEvent | null {
  if (!isRecord(value)) return null;
  const eventId = id(value.id);
  const name = text(value.name);
  const startsOn = text(value.starts_on);
  const endsOn = text(value.ends_on);
  if (eventId === null || !name || !startsOn || !endsOn || !DATE.test(startsOn) || !DATE.test(endsOn)) return null;
  const count = value.artwork_count;
  const artworkCount = typeof count === 'number' && Number.isSafeInteger(count) && count >= 0 ? count : 0;
  return { id: eventId, name, description: text(value.description, 2000), startsOn, endsOn, artworkCount };
}

/** Turn a /v1/galleries body into galleries, dropping any malformed entry. */
export function readGalleries(body: unknown): Gallery[] {
  if (!isRecord(body) || !Array.isArray(body.galleries)) throw new GalleryError('ArtLens sent an unexpected answer. Please try again.');
  return body.galleries.flatMap((item) => readGallery(item) ?? []);
}

/** Turn a /v1/galleries/{id}/events body into events, dropping any malformed entry. */
export function readEvents(body: unknown): GalleryEvent[] {
  if (!isRecord(body) || !Array.isArray(body.events)) throw new GalleryError('ArtLens sent an unexpected answer. Please try again.');
  return body.events.flatMap((item) => readEvent(item) ?? []);
}

// ---------- dates ----------

/** Today on this phone as YYYY-MM-DD, so dates compare as plain strings. */
export function localDate(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function eventStatus(event: GalleryEvent, today: string): EventStatus {
  if (event.endsOn < today) return 'past';
  if (event.startsOn > today) return 'upcoming';
  return 'on-now';
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function parts(day: string): { weekday: string; date: number; month: string; year: number } {
  const [year, month, date] = day.split('-').map(Number);
  // UTC, so the weekday never shifts with the phone's time zone.
  const weekday = DAYS[new Date(Date.UTC(year, month - 1, date)).getUTCDay()];
  return { weekday, date, month: MONTHS[month - 1], year };
}

/** "Fri 13 – Sun 15 Nov 2026", or the full dates when the event spans two months. */
export function formatRange(event: GalleryEvent): string {
  const start = parts(event.startsOn);
  const end = parts(event.endsOn);
  if (event.startsOn === event.endsOn) return `${start.weekday} ${start.date} ${start.month} ${start.year}`;
  if (start.month === end.month && start.year === end.year) {
    return `${start.weekday} ${start.date} – ${end.weekday} ${end.date} ${end.month} ${end.year}`;
  }
  return `${start.weekday} ${start.date} ${start.month} – ${end.weekday} ${end.date} ${end.month} ${end.year}`;
}

// ---------- calling the API ----------

async function getJson(path: string, settings: Settings, fetchImpl: Fetch): Promise<unknown> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetchImpl(`${settings.apiUrl}${path}`, {
      headers: { 'X-API-Key': settings.apiKey, Accept: 'application/json' },
      signal: controller.signal,
    });
  } catch {
    throw new GalleryError('No connection to ArtLens. Check your signal or Wi-Fi.', true);
  } finally {
    clearTimeout(timer);
  }
  if (response.status === 401) throw new GalleryError('The API key was refused. Check it in Settings.');
  if (response.status === 404) throw new GalleryError('This gallery is no longer listed.');
  if (!response.ok) throw new GalleryError('ArtLens had a problem. Please try again.', response.status >= 500 || response.status === 429);
  try {
    return await response.json();
  } catch {
    // Cut off by a weak signal, or a Wi-Fi sign-in page instead of the answer.
    throw new GalleryError('ArtLens sent an unexpected answer. Please try again.', true);
  }
}

export async function fetchGalleries(settings: Settings, fetchImpl: Fetch = fetch): Promise<Gallery[]> {
  return readGalleries(await getJson('/v1/galleries', settings, fetchImpl));
}

export async function fetchEvents(settings: Settings, galleryId: number, fetchImpl: Fetch = fetch): Promise<GalleryEvent[]> {
  if (id(galleryId) === null) throw new GalleryError('This gallery is no longer listed.');
  return readEvents(await getJson(`/v1/galleries/${galleryId}/events`, settings, fetchImpl));
}
