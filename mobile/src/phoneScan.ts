import type { ArtworkFinder } from 'artlens-artwork-finder';
import { Directory, File, Paths } from 'expo-file-system';
import { NitroModules } from 'react-native-nitro-modules';

import { type Candidate, type ScanResult, readScanResult } from './api';
import type { Photo } from './photo';

/**
 * Recognises artworks on the phone itself (#271). Switched on by EXPO_PUBLIC_PHONE_SCAN (see
 * features.ts), iPhone only for now. A sure answer is shown right away, with or without signal, and
 * the photo is not sent. Anything else goes to the server as before: an unsure answer, an app or
 * phone without the finder, missing or broken files, or any failure here.
 *
 * It needs three files in the app's private folder `phone-scan`:
 *   model.mlpackage   the model, from ai/phone/export_coreml.py
 *   catalogue.bin     every artwork's numbers, from ai/artlens_ai/phone_catalogue.py
 *   artworks.json     { "format": 1, "artworks": { "<id>": … } }, where each entry holds the
 *                     `artwork`, `artist` and `duplicates` of a /v1/scan match
 */

/**
 * A match is sure only when it is this close and this far ahead: the server's own rule (search.py).
 * The phone knows only the museums' artworks, though, not the galleries' uploads: an upload that looks
 * like a museum's artwork would be taken for it. Measure that before switching this on for everyone.
 */
export const SURE_SIMILARITY = 0.8;
export const SURE_LEAD = 0.15;
/**
 * With no server to ask, the closest artwork is named as "may not be the same" from here up. Of 1,407
 * made test photos, 98% of the unsure ones above it were right; 6% of unknown artworks reach it.
 */
export const WORTH_NAMING = 0.6;

type Match = Extract<ScanResult, { status: 'match' }>;

export interface PhoneAnswer {
  /** Set only when the phone is sure. */
  match: Match | null;
  /** The closest artwork when it is not sure, for when the server can't be reached. */
  nearest: Candidate | null;
}

interface Ready {
  finder: ArtworkFinder;
  artworks: Record<string, unknown>;
}

const UNSURE: PhoneAnswer = { match: null, nearest: null };

let opening: Promise<void> | null = null;
let ready: Ready | null = null;

function createFinder(): ArtworkFinder | null {
  try {
    return NitroModules.createHybridObject<ArtworkFinder>('ArtworkFinder');
  } catch {
    return null; // Android, or an app build without it
  }
}

async function readArtworks(file: File): Promise<Record<string, unknown>> {
  const body = JSON.parse(await file.text()) as { format?: unknown; artworks?: unknown } | null;
  if (body?.format !== 1 || typeof body.artworks !== 'object' || body.artworks === null) throw new Error('artworks.json has another format');
  return body.artworks as Record<string, unknown>;
}

async function open(): Promise<void> {
  const folder = new Directory(Paths.document, 'phone-scan');
  const details = new File(folder, 'artworks.json');
  if (!details.exists) return;
  const finder = createFinder();
  if (!finder) return;
  const artworks = await readArtworks(details);
  await finder.open(folder.uri);
  ready = { finder, artworks };
}

/**
 * Get the phone ready to recognise artworks. Called once the app opens, so a scan never waits for it:
 * until it has finished, scans go to the server. Never fails: after a failure they all go there, and
 * the next start of the app tries again.
 */
export function preparePhoneScan(): Promise<void> {
  opening ??= open()
    .catch((failure: unknown) => console.warn(`recognising on the phone is off: ${reason(failure)}`))
    .finally(() => {
      if (!ready) opening = null;
    });
  return opening;
}

function reason(failure: unknown): string {
  return failure instanceof Error ? failure.message : String(failure);
}

/** The artwork's details as the server would answer, or null when we have none. */
function matchFor(artworks: Record<string, unknown>, id: string): Match | null {
  const record = Object.hasOwn(artworks, id) ? artworks[id] : null;
  if (typeof record !== 'object' || record === null) return null;
  const result = readScanResult({ ...record, status: 'match' });
  return result.status === 'match' && result.artwork.id === id ? result : null;
}

/** What the phone makes of a prepared photo. Never fails: when it can't tell, the server is asked. */
export async function recogniseOnPhone(photo: Photo): Promise<PhoneAnswer> {
  if (!ready) return UNSURE;
  try {
    const { finder, artworks } = ready;
    const { id, similarity, lead } = await finder.find(photo.uri);
    const found = similarity >= WORTH_NAMING ? matchFor(artworks, id) : null;
    if (!found) return UNSURE;
    if (similarity >= SURE_SIMILARITY && lead >= SURE_LEAD) return { match: found, nearest: null };
    return { match: null, nearest: { artwork: found.artwork, artist: found.artist } };
  } catch (failure: unknown) {
    console.warn(`the phone could not read this photo: ${reason(failure)}`);
    return UNSURE;
  }
}
