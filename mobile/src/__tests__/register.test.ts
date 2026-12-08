import { ScanError } from '../api';
import { builtInApiUrl, register } from '../register';

const URL = 'https://artlens.example.org';
const KEY = 'k'.repeat(43);
const DEVICE = { 'X-Install-Id': '3f2a9c1e-1b2c-4d5e-8f90-0123456789ab', 'X-Device-Model': 'iPhone' };

function answer(status: number, body: unknown = {}) {
  return jest.fn(async () => ({ ok: status >= 200 && status < 300, status, json: async () => body }) as unknown as Response);
}

/** Runs `check` as a release build would (__DEV__ false), then restores development mode. */
function inRelease<T>(check: () => T): T {
  const g = globalThis as unknown as { __DEV__: boolean };
  const was = g.__DEV__;
  g.__DEV__ = false;
  try {
    return check();
  } finally {
    g.__DEV__ = was;
  }
}

describe('the built-in server', () => {
  it.each([
    [undefined, null],
    ['', null],
    ['   ', null],
    ['not a url', null],
    ['https://box.example/path', null],
    [' https://box.example/ ', 'https://box.example'],
  ])('%p gives %p', (configured, expected) => {
    expect(builtInApiUrl(configured)).toBe(expected);
  });

  it('accepts only https in a release build', () => {
    expect(inRelease(() => builtInApiUrl('http://192.168.1.20:8000'))).toBeNull();
    expect(inRelease(() => builtInApiUrl('https://box.example'))).toBe('https://box.example');
  });

  it('reads EXPO_PUBLIC_API_URL by default', () => {
    expect(builtInApiUrl()).toBe(builtInApiUrl(process.env.EXPO_PUBLIC_API_URL));
  });
});

describe('register', () => {
  it('asks for a key with the install headers and returns the settings to save', async () => {
    const fetchImpl = answer(201, { api_key: KEY });
    await expect(register(URL, DEVICE, fetchImpl)).resolves.toEqual({ apiUrl: URL, apiKey: KEY });
    expect(fetchImpl).toHaveBeenCalledWith(
      `${URL}/v1/register`,
      expect.objectContaining({ method: 'POST', headers: { ...DEVICE, Accept: 'application/json' } }),
    );
  });

  it('sends no API key', async () => {
    const fetchImpl = answer(201, { api_key: KEY });
    await register(URL, DEVICE, fetchImpl);
    const init = (fetchImpl.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(Object.keys(init.headers as object)).not.toContain('X-API-Key');
  });

  it('says there is no connection when the network fails', async () => {
    const fetchImpl = jest.fn(async () => {
      throw new TypeError('Network request failed');
    });
    await expect(register(URL, DEVICE, fetchImpl)).rejects.toThrow('No connection to ArtLens');
  });

  it('says when this phone was cut off (a revoked install)', async () => {
    const failure = (await register(URL, DEVICE, answer(403)).catch((e: unknown) => e)) as ScanError;
    expect(failure.message).toBe('This phone can no longer use ArtLens. Contact the ArtLens team.');
    expect(failure.retry).toBe(false);
  });

  it('explains the sign-up limit', async () => {
    const failure = await register(URL, DEVICE, answer(429)).catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(ScanError);
    expect((failure as ScanError).message).toContain('Too many phones');
    expect((failure as ScanError).status).toBe(429);
  });

  it.each([404, 422, 500, 503])('a %p is a plain failure the user can retry', async (status) => {
    const failure = (await register(URL, DEVICE, answer(status)).catch((e: unknown) => e)) as ScanError;
    expect(failure.message).toBe('ArtLens could not set up this phone. Try again shortly.');
    expect(failure.status).toBe(status);
  });

  it.each([{}, { api_key: 42 }, { api_key: 'short' }, null, []])('refuses an answer without a usable key: %p', async (body) => {
    await expect(register(URL, DEVICE, answer(201, body))).rejects.toThrow('unexpected answer');
  });

  it('refuses a body that is not JSON', async () => {
    const fetchImpl = jest.fn(async () => ({ ok: true, status: 201, json: async () => Promise.reject(new SyntaxError('x')) }) as unknown as Response);
    await expect(register(URL, DEVICE, fetchImpl)).rejects.toThrow('unexpected answer');
  });
});
