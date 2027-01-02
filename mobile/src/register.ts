import { ScanError } from './api';
import { MIN_API_KEY_LENGTH, REQUEST_TIMEOUT_MS } from './config';
import { type Settings, validateSettings } from './settings';

/**
 * The ArtLens server built into this app (EXPO_PUBLIC_API_URL), so nobody types an address (#272).
 * Checked like a typed one: a release build accepts only https://. Null when unset or not valid,
 * and the app then asks for the settings as before.
 */
// Expo only inlines EXPO_PUBLIC_ variables written out in full like this.
export function builtInApiUrl(configured: string | undefined = process.env.EXPO_PUBLIC_API_URL): string | null {
  const raw = configured?.trim();
  if (!raw) return null;
  const checked = validateSettings(raw, 'x'.repeat(MIN_API_KEY_LENGTH));
  return 'error' in checked ? null : checked.apiUrl;
}

type Fetch = typeof fetch;

/**
 * Ask the server for this install's own scan key (POST /v1/register) and return the settings to
 * save. The key is only ever kept in the phone's secure storage, never logged.
 */
export async function register(apiUrl: string, device: Record<string, string>, fetchImpl: Fetch = fetch): Promise<Settings> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetchImpl(`${apiUrl}/v1/register`, {
      method: 'POST',
      headers: { ...device, Accept: 'application/json' },
      signal: controller.signal,
    });
  } catch {
    throw new ScanError('No connection to ArtLens. Check your signal or Wi-Fi, then try again.', true);
  } finally {
    clearTimeout(timer);
  }
  if (response.status === 403) {
    throw new ScanError('This phone can no longer use ArtLens. Contact the ArtLens team.', false, 403);
  }
  if (response.status === 409) {
    throw new ScanError('ArtLens could not renew this phone’s access. Contact the ArtLens team.', false, 409);
  }
  if (response.status === 429) {
    throw new ScanError('Too many phones signed up from this network just now. Try again later.', false, 429);
  }
  if (!response.ok) {
    throw new ScanError('ArtLens could not set up this phone. Try again shortly.', response.status >= 500, response.status);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
  }
  const key = typeof body === 'object' && body !== null ? (body as Record<string, unknown>).api_key : undefined;
  const checked = typeof key === 'string' ? validateSettings(apiUrl, key) : { error: 'no key' };
  if ('error' in checked) throw new ScanError('ArtLens sent an unexpected answer. Please try again.', true);
  return checked;
}
