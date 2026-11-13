import Constants from 'expo-constants';
import { randomUUID } from 'expo-crypto';
import * as Device from 'expo-device';
import * as SecureStore from 'expo-secure-store';

const INSTALL_KEY = 'artlens.installId';
const STORE_OPTIONS = { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY };

let cached: Record<string, string> | null = null;

/**
 * Headers that let the API log say which phone a request came from: the model (never the
 * phone's own name, which is personal), the app version, and a random id made once per install.
 */
export async function deviceHeaders(): Promise<Record<string, string>> {
  if (cached) return cached;
  let installId = await SecureStore.getItemAsync(INSTALL_KEY, STORE_OPTIONS);
  if (!installId) {
    installId = randomUUID();
    await SecureStore.setItemAsync(INSTALL_KEY, installId, STORE_OPTIONS);
  }
  cached = {
    'X-Install-Id': installId,
    'X-Device-Model': Device.modelName ?? 'unknown',
    'X-App-Version': Constants.expoConfig?.version ?? 'unknown',
  };
  return cached;
}

/** For tests: forget the cached headers. */
export function resetDeviceHeaders(): void {
  cached = null;
}
