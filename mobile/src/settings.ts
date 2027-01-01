import * as SecureStore from 'expo-secure-store';

import { MIN_API_KEY_LENGTH } from './config';

export type Settings = { apiUrl: string; apiKey: string };

const URL_KEY = 'artlens.apiUrl';
const API_KEY_KEY = 'artlens.apiKey';
// Stored in the iOS Keychain / Android Keystore, readable only while the phone is unlocked.
const STORE_OPTIONS = { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY };

/** Release builds talk to the API only over HTTPS, so the key and photos are never sent
 * unencrypted. Development builds may also use plain HTTP to the Mac on the local network. */
function allowsPlainHttp(): boolean {
  return __DEV__;
}

/** The example address shown in the form and its error: plain HTTP only where it is allowed. */
export function exampleApiUrl(): string {
  return allowsPlainHttp() ? 'http://192.168.1.20:8000' : 'https://artlens.example.org';
}

/** Normalise and check the settings form; returns the clean settings or a message for the user. */
export function validateSettings(apiUrl: string, apiKey: string): Settings | { error: string } {
  const plainHttp = allowsPlainHttp();
  const url = apiUrl.trim().replace(/\/+$/, '');
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return { error: `Enter the API address, for example ${exampleApiUrl()}` };
  }
  if (!plainHttp && parsed.protocol !== 'https:') {
    return { error: 'The API address must start with https://' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { error: 'The API address must start with http:// or https://' };
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash || (parsed.pathname && parsed.pathname !== '/')) {
    return { error: 'Enter only the address and port, with no path or extra parts' };
  }
  const key = apiKey.trim();
  if (key.length < MIN_API_KEY_LENGTH) {
    return { error: `The API key is at least ${MIN_API_KEY_LENGTH} characters` };
  }
  return { apiUrl: `${parsed.protocol}//${parsed.host}`, apiKey: key };
}

/**
 * Servers ArtLens has moved away from (#531). Add the old address here in the release that changes
 * EXPO_PUBLIC_API_URL: a phone keeps the address it signed up with, so an update alone wouldn't move it.
 */
export const FORMER_SERVERS: readonly string[] = ['https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech'];

/** The saved settings, pointed at the built-in server if they name one ArtLens has left. The key stays:
 * the move takes the keys along, and a key the new server refuses is renewed like any other. */
export function followMove(saved: Settings, builtIn: string | null): Settings {
  if (!builtIn || saved.apiUrl === builtIn || !FORMER_SERVERS.includes(saved.apiUrl)) return saved;
  return { ...saved, apiUrl: builtIn };
}

export async function loadSettings(): Promise<Settings | null> {
  const [apiUrl, apiKey] = await Promise.all([
    SecureStore.getItemAsync(URL_KEY, STORE_OPTIONS),
    SecureStore.getItemAsync(API_KEY_KEY, STORE_OPTIONS),
  ]);
  if (!apiUrl || !apiKey) return null;
  // Re-checked on every load: in a release build a stored http:// address is dropped, so the
  // phone asks for the settings again instead of sending the key unencrypted.
  const checked = validateSettings(apiUrl, apiKey);
  return 'error' in checked ? null : checked;
}

export async function saveSettings(settings: Settings): Promise<void> {
  await SecureStore.setItemAsync(URL_KEY, settings.apiUrl, STORE_OPTIONS);
  await SecureStore.setItemAsync(API_KEY_KEY, settings.apiKey, STORE_OPTIONS);
}
