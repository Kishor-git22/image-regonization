import { ScanError, imageSource, readScanResult, scan } from '../api';
import { MAX_ATTEMPTS } from '../config';

const mockFiles: string[] = [];
jest.mock('expo-file-system', () => ({
  File: class extends Blob {
    constructor(uri: string) {
      super(['jpeg-bytes'], { type: 'image/jpeg' });
      mockFiles.push(uri);
    }
  },
}));

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const photo = { uri: 'file:///scan.jpg', width: 1024, height: 768 };
const noWait = jest.fn(async () => undefined);

const artwork = {
  id: 'met:436535',
  title: 'Wheat Field with Cypresses',
  date: '1889',
  medium: 'Oil on canvas',
  image_url: '/v1/artworks/met:436535/image',
  source: 'The Metropolitan Museum of Art',
  source_url: 'https://www.metmuseum.org/art/collection/search/436535',
  credit_line: 'Purchase, 1993',
};

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

beforeEach(() => noWait.mockClear());

describe('readScanResult', () => {
  it('reads a match with its artist and other records', () => {
    const result = readScanResult({
      status: 'match',
      artwork,
      artist: { name: 'Vincent van Gogh', life: '1853–1890' },
      duplicates: [{ ...artwork, id: 'aic:1', image_url: '/v1/artworks/aic:1/image', source: 'Art Institute of Chicago' }],
    });
    expect(result).toMatchObject({
      status: 'match',
      artwork: { id: 'met:436535', title: 'Wheat Field with Cypresses', creditLine: 'Purchase, 1993' },
      artist: { name: 'Vincent van Gogh', life: '1853–1890' },
      duplicates: [{ artwork: { id: 'aic:1', source: 'Art Institute of Chicago' }, artist: null }],
    });
  });

  it('reads candidates, each with its artist', () => {
    const result = readScanResult({ status: 'candidates', candidates: [{ ...artwork, artist: { name: 'Van Gogh' } }] });
    expect(result).toMatchObject({ status: 'candidates', candidates: [{ artwork: { id: 'met:436535' }, artist: { name: 'Van Gogh' } }] });
  });

  it('treats an empty list of candidates as no match', () => {
    expect(readScanResult({ status: 'candidates', candidates: [] })).toEqual({ status: 'no_match' });
  });

  it('reads no match', () => {
    expect(readScanResult({ status: 'no_match' })).toEqual({ status: 'no_match' });
  });

  it('reads the nearest artwork that comes with a no match', () => {
    const result = readScanResult({ status: 'no_match', nearest: { ...artwork, artist: { name: 'Van Gogh' }, inliers: 11 } });
    expect(result).toMatchObject({ status: 'no_match', nearest: { artwork: { id: 'met:436535' }, artist: { name: 'Van Gogh' } } });
  });

  it('ignores a nearest artwork that is missing or broken', () => {
    expect(readScanResult({ status: 'no_match', nearest: null })).toEqual({ status: 'no_match' });
    expect(readScanResult({ status: 'no_match', nearest: { title: 'no id' } })).toEqual({ status: 'no_match' });
  });

  it('never sends the key to an image outside this API', () => {
    const result = readScanResult({
      status: 'candidates',
      candidates: [
        { ...artwork, image_url: 'https://evil.example/steal' },
        { ...artwork, id: 'met:2', image_url: '/v1/artworks/met:2/image/../../x' },
        { ...artwork, id: 'met:3', image_url: '/v1/artworks/met:3/image' },
      ],
    });
    expect(result).toMatchObject({ status: 'candidates', candidates: [{ artwork: { id: 'met:3' } }] });
  });

  it('drops a museum link that is not https', () => {
    const result = readScanResult({ status: 'match', artwork: { ...artwork, source_url: 'javascript:alert(1)' } });
    expect(result).toMatchObject({ artwork: { sourceUrl: null } });
  });

  it.each([null, 'text', [], { status: 'maybe' }, { status: 'match' }, { status: 'match', artwork: { id: 'x' } }])(
    'refuses the unexpected answer %p',
    (body) => {
      expect(() => readScanResult(body)).toThrow(ScanError);
    },
  );
});

describe('match area', () => {
  const body = {
    status: 'match',
    artwork: { id: 'met:1', title: 'T', image_url: '/v1/artworks/met:1/image', source: 'Met' },
    artist: null,
  };

  it('reads the area the photo matched', () => {
    const area = [
      [0.1, 0.2],
      [0.6, 0.2],
      [0.6, 0.7],
      [0.1, 0.7],
    ];
    expect(readScanResult({ ...body, match_area: area })).toEqual(expect.objectContaining({ matchArea: area }));
  });

  it('treats a missing or broken area as none', () => {
    expect(readScanResult(body)).toEqual(expect.objectContaining({ matchArea: null }));
    expect(readScanResult({ ...body, match_area: [[1, 2]] })).toEqual(expect.objectContaining({ matchArea: null }));
  });
});

describe('gallery artworks', () => {
  const upload = {
    id: 'gallery:abc',
    title: 'Temple at dusk',
    image_url: '/v1/artworks/gallery:abc/image',
    source: 'Gallery ABC',
    source_url: null,
    event: { name: 'Temple Lines', gallery: 'Gallery ABC', city: 'Chennai', starts_on: '2026-11-13', ends_on: '2026-11-15' },
    price: '₹40,000',
    palette: [
      { hex: '#2850C8', share: 0.67 },
      { hex: '#dcdc1e', share: 0.33 },
    ],
    skeleton_url: '/v1/artworks/gallery:abc/skeleton',
  };

  function read(artwork: Record<string, unknown>) {
    const result = readScanResult({ status: 'match', artwork, artist: null });
    if (result.status !== 'match') throw new Error('expected a match');
    return result.artwork;
  }

  it('reads the event, price, palette and skeleton', () => {
    expect(read(upload).gallery).toEqual({
      event: { name: 'Temple Lines', gallery: 'Gallery ABC', city: 'Chennai', startsOn: '2026-11-13', endsOn: '2026-11-15' },
      price: '₹40,000',
      palette: [
        { hex: '#2850c8', share: 0.67 },
        { hex: '#dcdc1e', share: 0.33 },
      ],
      skeletonUrl: '/v1/artworks/gallery:abc/skeleton',
    });
  });

  it('leaves museum works without gallery details', () => {
    const { event: _event, price: _price, palette: _palette, skeleton_url: _skeleton, ...museum } = upload;
    expect(read({ ...museum, id: 'met:1' }).gallery).toBeUndefined();
  });

  it('never loads a skeleton from outside this API', () => {
    expect(read({ ...upload, skeleton_url: 'https://evil.example/x.png' }).gallery?.skeletonUrl).toBeNull();
    expect(read({ ...upload, skeleton_url: '/v1/artworks/../../x/skeleton' }).gallery?.skeletonUrl).toBeNull();
  });

  it('drops colours that are not colours', () => {
    const palette = [{ hex: 'red', share: 0.5 }, { hex: '#123456', share: 2 }, { hex: '#123456', share: 0.5 }, 'x', { hex: '#abcdef' }];
    expect(read({ ...upload, palette }).gallery?.palette).toEqual([{ hex: '#123456', share: 0.5 }]);
    expect(read({ ...upload, palette: Array.from({ length: 20 }, () => ({ hex: '#000000', share: 0.05 })) }).gallery?.palette).toHaveLength(8);
  });

  it('drops an event with bad dates', () => {
    expect(read({ ...upload, event: { ...upload.event, starts_on: 'soon' } }).gallery?.event).toBeNull();
  });
});

describe('scan', () => {
  it('sends the photo with the key in a header and returns the result', async () => {
    const fetchImpl = jest.fn(async () => reply(200, { status: 'no_match' }));
    await expect(scan(photo, settings, { fetchImpl, wait: noWait })).resolves.toEqual({ status: 'no_match' });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://192.168.1.20:8000/v1/scan');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'X-API-Key': settings.apiKey });
    expect(url).not.toContain(settings.apiKey);
    expect(init.body).toBeInstanceOf(FormData);
    const part = (init.body as FormData).get('image') as File;
    expect(part).toBeInstanceOf(Blob);
    expect(part.name).toBe('scan.jpg');
    expect(mockFiles).toContain('file:///scan.jpg');
  });

  it('sends the phone labels for the API log, and cannot be made to replace the key', async () => {
    const fetchImpl = jest.fn(async () => reply(200, { status: 'no_match' }));
    const device = { 'X-Install-Id': 'id-1', 'X-Device-Model': 'iPhone 13', 'X-API-Key': 'not-this' };
    await scan(photo, settings, { fetchImpl, wait: noWait, device });
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.headers).toMatchObject({ 'X-Install-Id': 'id-1', 'X-Device-Model': 'iPhone 13', 'X-API-Key': settings.apiKey });
  });

  it('retries a lost connection with a growing wait, then succeeds', async () => {
    const fetchImpl = jest
      .fn()
      .mockRejectedValueOnce(new TypeError('Network request failed'))
      .mockRejectedValueOnce(new TypeError('Network request failed'))
      .mockResolvedValueOnce(reply(200, { status: 'no_match' }));
    await expect(scan(photo, settings, { fetchImpl, wait: noWait })).resolves.toEqual({ status: 'no_match' });
    expect(noWait.mock.calls).toEqual([[1500], [3000]]);
  });

  it('tells the visitor no address, logs it with the reason, and never shows the key', async () => {
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    const fetchImpl = jest.fn().mockRejectedValue(new TypeError('Network request failed'));
    const failure = (await scan(photo, settings, { fetchImpl, wait: noWait }).catch((e: unknown) => e)) as Error;
    expect(failure.message).toBe('No connection to ArtLens. Check your signal or Wi-Fi.');
    expect(warn).toHaveBeenCalledWith('scan request to http://192.168.1.20:8000 failed: TypeError: Network request failed');
    const logged = warn.mock.calls.flat().join(' ');
    expect(failure.message + logged).not.toContain(settings.apiKey);
    warn.mockRestore();
  });

  it('gives up after the last attempt with a clear message', async () => {
    const fetchImpl = jest.fn().mockRejectedValue(new TypeError('Network request failed'));
    await expect(scan(photo, settings, { fetchImpl, wait: noWait })).rejects.toThrow('No connection to ArtLens');
    expect(fetchImpl).toHaveBeenCalledTimes(MAX_ATTEMPTS);
  });

  it('retries a server error', async () => {
    const fetchImpl = jest.fn().mockResolvedValueOnce(reply(503, {})).mockResolvedValueOnce(reply(200, { status: 'no_match' }));
    await expect(scan(photo, settings, { fetchImpl, wait: noWait })).resolves.toEqual({ status: 'no_match' });
  });

  it.each([
    [401, 'API key was refused'],
    [413, 'too large'],
    [415, 'format'],
    [422, 'could not be read'],
    [429, 'Too many scans'],
  ])('does not retry a %i and explains it', async (status, message) => {
    const fetchImpl = jest.fn(async () => reply(status, {}));
    const failure = (await scan(photo, settings, { fetchImpl, wait: noWait }).catch((e: unknown) => e)) as ScanError;
    expect(failure).toBeInstanceOf(ScanError);
    expect(failure.message).toContain(message);
    // The status travels with the error, so the app can tell a refused key (401) apart (#272).
    expect(failure.status).toBe(status);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('reports a slow connection that timed out', async () => {
    jest.useFakeTimers();
    const fetchImpl = jest.fn(
      (_url: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new Error('aborted')))),
    );
    const pending = scan(photo, settings, { fetchImpl, wait: noWait });
    const outcome = expect(pending).rejects.toMatchObject({ message: 'The connection is very slow, so the scan did not go through.', retry: true });
    for (let i = 0; i < MAX_ATTEMPTS; i += 1) await jest.advanceTimersByTimeAsync(45_000);
    await outcome;
    jest.useRealTimers();
  });

  it('refuses a body that is not JSON', async () => {
    const bad = { ok: true, status: 200, json: async () => Promise.reject(new SyntaxError('x')) } as unknown as Response;
    const fetchImpl = jest.fn(async () => bad);
    await expect(scan(photo, settings, { fetchImpl, wait: noWait })).rejects.toMatchObject({ message: 'ArtLens sent an unexpected answer. Please try again.', retry: true });
  });
});

it('loads an artwork image with the key in a header, not the address', () => {
  const result = readScanResult({ status: 'match', artwork });
  if (result.status !== 'match') throw new Error('expected a match');
  expect(imageSource(settings, result.artwork)).toEqual({
    uri: 'http://192.168.1.20:8000/v1/artworks/met:436535/image',
    headers: { 'X-API-Key': settings.apiKey },
  });
});

it('labels an image request with the phone, and the labels cannot replace the key', () => {
  const result = readScanResult({ status: 'match', artwork });
  if (result.status !== 'match') throw new Error('expected a match');
  const device = { 'X-Install-Id': 'id-1', 'X-API-Key': 'not-this' };
  expect(imageSource(settings, result.artwork, device).headers).toEqual({ 'X-Install-Id': 'id-1', 'X-API-Key': settings.apiKey });
});
