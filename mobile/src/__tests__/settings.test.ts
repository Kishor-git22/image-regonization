import * as SecureStore from 'expo-secure-store';

import { loadSettings, saveSettings, validateSettings } from '../settings';

jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    WHEN_UNLOCKED_THIS_DEVICE_ONLY: 'device-only',
    getItemAsync: jest.fn(async (key: string) => store.get(key) ?? null),
    setItemAsync: jest.fn(async (key: string, value: string) => void store.set(key, value)),
    __store: store,
  };
});

const KEY = 'k'.repeat(32);
const store = (SecureStore as unknown as { __store: Map<string, string> }).__store;

beforeEach(() => store.clear());

/** Runs `check` as a release build would (__DEV__ false), then restores development mode. */
async function inRelease(check: () => unknown) {
  const g = globalThis as unknown as { __DEV__: boolean };
  const was = g.__DEV__;
  g.__DEV__ = false;
  try {
    await check();
  } finally {
    g.__DEV__ = was;
  }
}

describe('validateSettings', () => {
  it('accepts an address and a long enough key, and tidies them', () => {
    expect(validateSettings('  http://192.168.1.20:8000/ ', ` ${KEY} `)).toEqual({
      apiUrl: 'http://192.168.1.20:8000',
      apiKey: KEY,
    });
  });

  it.each([
    ['', 'Enter the API address'],
    ['not a url', 'Enter the API address'],
    ['ftp://host:21', 'must start with http'],
    ['javascript:alert(1)', 'must start with http'],
    ['http://host:8000/v1/scan', 'no path'],
    ['http://user:pass@host:8000', 'no path'],
    ['http://host:8000?x=1', 'no path'],
  ])('refuses the address %p', (url, message) => {
    expect(validateSettings(url, KEY)).toEqual({ error: expect.stringContaining(message) });
  });

  it('refuses a short key', () => {
    expect(validateSettings('http://host:8000', 'short')).toEqual({ error: expect.stringContaining('32') });
  });
});

describe('stored settings', () => {
  it('are saved in secure storage, readable only on this unlocked device', async () => {
    await saveSettings({ apiUrl: 'https://artlens.example', apiKey: KEY });
    expect(SecureStore.setItemAsync).toHaveBeenCalledWith('artlens.apiKey', KEY, { keychainAccessible: 'device-only' });
    await expect(loadSettings()).resolves.toEqual({ apiUrl: 'https://artlens.example', apiKey: KEY });
  });

  it('are missing until saved', async () => {
    await expect(loadSettings()).resolves.toBeNull();
  });

  it('that are no longer valid are ignored', async () => {
    store.set('artlens.apiUrl', 'ftp://old');
    store.set('artlens.apiKey', KEY);
    await expect(loadSettings()).resolves.toBeNull();
  });
});

describe('release builds', () => {
  it('refuse a plain http address, so the key and photos are never sent unencrypted', () =>
    inRelease(() => {
      expect(validateSettings('http://192.168.1.20:8000', KEY)).toEqual({
        error: 'The API address must start with https://',
      });
    }));

  it('accept an https address', () =>
    inRelease(() => {
      expect(validateSettings('https://artlens.example', KEY)).toEqual({ apiUrl: 'https://artlens.example', apiKey: KEY });
    }));

  it('show an https example when the address is unreadable', () =>
    inRelease(() => {
      expect(validateSettings('not a url', KEY)).toEqual({
        error: 'Enter the API address, for example https://artlens.example.org',
      });
    }));

  it('ignore a stored http address, so the phone asks for the settings again', () =>
    inRelease(async () => {
      store.set('artlens.apiUrl', 'http://your-mac.local:8000');
      store.set('artlens.apiKey', KEY);
      await expect(loadSettings()).resolves.toBeNull();
    }));

  it('still load a stored https address', () =>
    inRelease(async () => {
      store.set('artlens.apiUrl', 'https://artlens.example');
      store.set('artlens.apiKey', KEY);
      await expect(loadSettings()).resolves.toEqual({ apiUrl: 'https://artlens.example', apiKey: KEY });
    }));
});

describe('development builds', () => {
  it('still accept plain http to the Mac on the local network', () => {
    expect(validateSettings('http://your-mac.local:8000', KEY)).toEqual({ apiUrl: 'http://your-mac.local:8000', apiKey: KEY });
  });
});
