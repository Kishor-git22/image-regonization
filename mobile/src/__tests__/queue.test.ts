import { ScanError } from '../api';
import { ANSWER_MAX_AGE_MS, MAX_AGE_MS, MAX_QUEUED, clearLost, enqueue, flush, forgetAnswer, readAnswers, readLost, readQueue, shouldQueue } from '../queue';

// An in-memory stand-in for the phone's private folder.
const mockDisk = new Map<string, string>();
/** How long a write takes, in turns of the event loop's small tasks. */
let mockDiskTicks = 0;
const mockDirs = new Set<string>();
// A full phone: nothing more can be written.
const mockFull = { now: false };

jest.mock('expo-file-system', () => {
  const join = (...parts: (string | { uri: string })[]) => parts.map((p) => (typeof p === 'string' ? p : p.uri)).join('/');
  class MockDirectory {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(...parts);
    }
    get exists() {
      return mockDirs.has(this.uri);
    }
    create() {
      mockDirs.add(this.uri);
    }
    list() {
      return [...mockDisk.keys()].filter((key) => key.startsWith(`${this.uri}/`)).map((key) => new MockFile(key));
    }
  }
  class MockFile {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(...parts);
    }
    get name() {
      return this.uri.slice(this.uri.lastIndexOf('/') + 1);
    }
    get exists() {
      return mockDisk.has(this.uri);
    }
    async text() {
      return mockDisk.get(this.uri) ?? '';
    }
    async write(content: string) {
      if (mockFull.now) throw new Error('disk full');
      for (let tick = 0; tick < mockDiskTicks; tick += 1) await Promise.resolve();
      mockDisk.set(this.uri, content);
    }
    async copy(target: { uri: string }) {
      mockDisk.set(target.uri, mockDisk.get(this.uri) ?? 'jpeg');
    }
    delete() {
      mockDisk.delete(this.uri);
    }
  }
  return { Directory: MockDirectory, File: MockFile, Paths: { document: { uri: 'doc' } } };
});

const photo = { uri: 'cache/small.jpg', width: 1024, height: 768 };
const queuedPhotos = () => [...mockDisk.keys()].filter((key) => key.endsWith('.jpg') && key.startsWith('doc/scan-queue/'));
const server = 'https://artlens.test';
const noMatch = { status: 'no_match' as const };

beforeEach(async () => {
  await clearLost();
  mockDisk.clear();
  mockDirs.clear();
  mockFull.now = false;
  mockDisk.set('cache/small.jpg', 'jpeg');
});

it('keeps only failures that might clear up on their own', () => {
  expect(shouldQueue(new ScanError('No connection', true))).toBe(true);
  expect(shouldQueue(new ScanError('API key refused', false))).toBe(false);
  expect(shouldQueue(new Error('disk full'))).toBe(false);
});

it('keeps a copy of the photo in the private folder', async () => {
  await expect(enqueue(photo, 1000)).resolves.toBe(1);
  expect(queuedPhotos()).toHaveLength(1);
  expect(await readQueue()).toMatchObject([{ width: 1024, height: 768, createdAt: 1000 }]);
});

it(`keeps at most ${MAX_QUEUED} photos, dropping the oldest`, async () => {
  for (let n = 0; n < MAX_QUEUED + 2; n += 1) await enqueue(photo, 1000 + n);
  const items = await readQueue();
  expect(items).toHaveLength(MAX_QUEUED);
  expect(items[0].createdAt).toBe(1002);
  expect(queuedPhotos()).toHaveLength(MAX_QUEUED);
  expect(await readLost()).toBe(2); // and the visitor is told
});

it('sends waiting photos oldest first, then deletes them', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  const send = jest.fn(async () => noMatch);
  const finished = await flush(send, server, 3000);
  expect(finished.map((f) => f.createdAt)).toEqual([1000, 2000]);
  expect(send).toHaveBeenCalledTimes(2);
  expect(await readQueue()).toEqual([]);
  expect(queuedPhotos()).toEqual([]);
});

it('stops at the first sign of still no signal and keeps the rest', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  const send = jest.fn().mockRejectedValue(new ScanError('No connection', true));
  await expect(flush(send, server, 3000)).resolves.toEqual([]);
  expect(await readLost()).toBe(0);
  expect(send).toHaveBeenCalledTimes(1);
  expect(await readQueue()).toHaveLength(2);
});

it('drops a photo the server refuses for a reason waiting will not fix', async () => {
  await enqueue(photo, 1000);
  await expect(flush(jest.fn().mockRejectedValue(new ScanError('API key refused', false)), server, 2000)).resolves.toEqual([]);
  expect(await readLost()).toBe(1);
  expect(await readQueue()).toEqual([]);
  expect(queuedPhotos()).toEqual([]);
});

it('throws away photos older than a day without sending them', async () => {
  await enqueue(photo, 0);
  const send = jest.fn(async () => noMatch);
  await expect(flush(send, server, MAX_AGE_MS + 1)).resolves.toEqual([]);
  expect(await readLost()).toBe(1);
  expect(send).not.toHaveBeenCalled();
  expect(queuedPhotos()).toEqual([]);
});

it('ignores a damaged or tampered list', async () => {
  mockDisk.set('doc/scan-queue/queue.json', 'not json');
  await expect(readQueue()).resolves.toEqual([]);
  mockDisk.set('doc/scan-queue/queue.json', JSON.stringify([{ id: 'x', file: '../../secret', width: 1, height: 1, createdAt: 1 }, 'junk']));
  await expect(readQueue()).resolves.toEqual([]);
  mockDisk.set('doc/scan-queue/queue.json', JSON.stringify({ not: 'a list' }));
  await expect(readQueue()).resolves.toEqual([]);
});

it('does not send the same photos twice when asked twice at once', async () => {
  await enqueue(photo, 1000);
  let release: () => void = () => undefined;
  const send = jest.fn(() => new Promise<typeof noMatch>((resolve) => (release = () => resolve(noMatch))));
  const first = flush(send, server, 2000);
  await expect(flush(send, server, 2000)).resolves.toEqual([]);
  expect(await readLost()).toBe(0);
  await new Promise(setImmediate);
  release();
  expect(await first).toHaveLength(1);
  expect(send).toHaveBeenCalledTimes(1);
});

it('drops a waiting scan whose photo is gone, instead of waiting for signal forever', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  mockDisk.delete(queuedPhotos()[0]);
  const send = jest.fn(async () => noMatch);
  const finished = await flush(send, server, 3000);
  expect(send).toHaveBeenCalledTimes(1);
  expect(finished).toHaveLength(1);
  expect(await readQueue()).toEqual([]);
});

it('keeps its place when the server has had too many scans this minute', async () => {
  await enqueue(photo, 1000);
  await expect(flush(jest.fn().mockRejectedValue(new ScanError('Too many scans', false, 429)), server, 2000)).resolves.toEqual([]);
  expect(await readLost()).toBe(0);
  expect(await readQueue()).toHaveLength(1);
});

it('does not lose a scan saved while another is being sent', async () => {
  await enqueue(photo, 1000);
  await flush(async () => {
    await enqueue(photo, 2000);
    return noMatch;
  }, server, 3000);
  expect(await readQueue()).toMatchObject([{ createdAt: 2000 }]);
});

it('deletes a photo that is on no list once it is too old, and not before', async () => {
  await enqueue(photo, 1000);
  mockDisk.set('doc/scan-queue/queue.json', 'not json');
  await flush(jest.fn(), server, 2000);
  expect(queuedPhotos()).toHaveLength(1);
  await flush(jest.fn(), server, 1001 + MAX_AGE_MS);
  expect(queuedPhotos()).toEqual([]);
  expect(await readLost()).toBe(1); // the damaged list cost a scan
});

describe('scans given up', () => {
  const refuse = () => jest.fn().mockRejectedValue(new ScanError('API key refused', false));

  it('are counted until the visitor has seen it', async () => {
    await enqueue(photo, 1000);
    await flush(refuse(), server, 2000);
    expect(mockDisk.get('doc/scan-queue/lost.json')).toBe('1'); // there after a restart
    await clearLost();
    expect(await readLost()).toBe(0);
  });

  it.each(['not json', '-3', '"2"'])('a damaged count is none: %s', async (content) => {
    mockDisk.set('doc/scan-queue/lost.json', content);
    expect(await readLost()).toBe(0);
  });

  it('are counted once with a full phone, and no longer wait', async () => {
    await enqueue(photo, 1000);
    mockFull.now = true;
    await flush(refuse(), server, 2000);
    await flush(refuse(), server, 2000);
    expect(await readLost()).toBe(1);
    expect(await readQueue()).toEqual([]);
    // Room again: what could not be written before is now.
    mockFull.now = false;
    await enqueue(photo, 3000);
    await flush(refuse(), server, 4000);
    expect(mockDisk.get('doc/scan-queue/lost.json')).toBe('2');
    expect(mockDisk.get('doc/scan-queue/queue.json')).toBe('[]');
  });

  it('do not include a scan the phone had no room to save', async () => {
    mockFull.now = true;
    await expect(enqueue(photo, 1000)).rejects.toThrow('disk full');
    expect(queuedPhotos()).toEqual([]);
  });

  it('do not include the one being sent when a sixth scan comes, nor count one twice', async () => {
    for (let n = 1; n <= MAX_QUEUED; n += 1) await enqueue(photo, n);
    const send = jest.fn(async () => noMatch);
    send.mockImplementationOnce(async () => {
      await enqueue(photo, 9);
      return noMatch;
    });
    const finished = await flush(send, server, 10);
    expect(finished.map(({ createdAt }) => createdAt)).toEqual([1, 3, 4, 5]);
    expect(await readLost()).toBe(1);
    expect(await readQueue()).toMatchObject([{ createdAt: 9 }]);
  });

  it('count every scan once, whenever a sixth one comes while the next is taken up', async () => {
    mockDiskTicks = 5;
    for (let pause = 0; pause < 40; pause += 1) {
      mockDisk.clear();
      for (let n = 1; n <= MAX_QUEUED; n += 1) await enqueue(photo, n);
      let sixth: Promise<number> | undefined;
      const send = jest.fn(async () => noMatch);
      send.mockImplementationOnce(async () => {
        sixth = (async () => {
          for (let tick = 0; tick < pause; tick += 1) await Promise.resolve();
          return enqueue(photo, 9);
        })();
        return noMatch;
      });
      const answered = (await flush(send, server, 10)).length;
      await sixth;
      expect([pause, answered + (await readLost()) + (await readQueue()).length]).toEqual([pause, MAX_QUEUED + 1]);
    }
    mockDiskTicks = 0;
  });
});

describe('answers', () => {
  const artwork = { id: 'met:1', title: 'Wheat Field', source: 'met', imageUrl: '/v1/artworks/met:1/image', date: null, medium: null, sourceUrl: null, creditLine: null };
  const match = { status: 'match' as const, artwork, artist: null, duplicates: [{ artwork, artist: null }], matchArea: null };
  const answerKeys = () => [...mockDisk.keys()].filter((key) => key.endsWith('.answer.json'));
  const store = (content: string) => {
    mockDirs.add('doc/scan-queue');
    mockDisk.set('doc/scan-queue/1000-1.answer.json', content);
  };

  it('are still there after a restart, without the photo, until opened', async () => {
    await enqueue(photo, 2000);
    await enqueue(photo, 1000);
    const finished = await flush(jest.fn().mockResolvedValueOnce(noMatch).mockResolvedValueOnce(match), server, 3000);
    expect(queuedPhotos()).toEqual([]);
    const saved = await readAnswers(3000);
    expect(saved).toEqual([finished[1], finished[0]]); // oldest first
    forgetAnswer(saved[0].id);
    expect(await readAnswers(3000)).toEqual([finished[0]]);
  });

  it('there are none before the first saved scan', async () => {
    await expect(readAnswers()).resolves.toEqual([]);
  });

  it('are not asked for twice when the app closed before tidying up', async () => {
    await enqueue(photo, 1000);
    const [{ id }] = await readQueue();
    mockDisk.set(`doc/scan-queue/${id}.answer.json`, JSON.stringify({ version: 1, server, createdAt: 1000, result: noMatch }));
    const send = jest.fn();
    await expect(flush(send, server, 2000)).resolves.toEqual([]);
    expect(await readLost()).toBe(0);
    expect(send).not.toHaveBeenCalled();
    expect(queuedPhotos()).toEqual([]);
    expect(await readQueue()).toEqual([]);
    expect(await readAnswers(2000)).toHaveLength(1);
  });

  it('are asked for again when the app closed halfway through saving one', async () => {
    await enqueue(photo, 1000);
    const [{ id }] = await readQueue();
    mockDisk.set(`doc/scan-queue/${id}.answer.json`, '{"version":1,"crea');
    expect(await flush(async () => noMatch, server, 2000)).toHaveLength(1);
    expect(await readAnswers(2000)).toHaveLength(1);
  });

  it('are still shown when the phone is too full to save them', async () => {
    await enqueue(photo, 1000);
    mockFull.now = true;
    expect(await flush(async () => noMatch, server, 2000)).toHaveLength(1);
    expect(queuedPhotos()).toEqual([]);
    // It is still on the list, but is neither waiting nor lost.
    await expect(flush(jest.fn(), server, 2000)).resolves.toEqual([]);
    expect(await readLost()).toBe(0);
    expect(await readQueue()).toEqual([]);
  });

  it('go a week after the scan', async () => {
    store(JSON.stringify({ version: 1, server, createdAt: 1000, result: noMatch }));
    await expect(readAnswers(1000 + ANSWER_MAX_AGE_MS)).resolves.toHaveLength(1);
    await expect(readAnswers(1001 + ANSWER_MAX_AGE_MS)).resolves.toEqual([]);
    expect(answerKeys()).toEqual([]);
  });

  it.each([
    ['a match', { ...match, matchArea: [[0, 0], [1, 0], [1, 1], [0, 1]] }],
    [
      'a match from a gallery event',
      {
        ...match,
        artwork: {
          ...artwork,
          gallery: {
            event: { name: 'Monsoon Colours', gallery: 'Gallery ABC', city: null, startsOn: '2026-11-06', endsOn: '2026-11-08' },
            price: null,
            palette: [{ hex: '#aabbcc', share: 0.5 }],
            skeletonUrl: '/v1/artworks/met:1/skeleton',
          },
        },
      },
    ],
    ['a choice', { status: 'candidates', candidates: [{ artwork, artist: null }] }],
    ['no match with a nearest artwork', { status: 'no_match', nearest: { artwork, artist: null } }],
  ])('bring back %s', async (_what, result) => {
    store(JSON.stringify({ version: 1, server, createdAt: 1000, result }));
    await expect(readAnswers(2000)).resolves.toEqual([{ id: '1000-1', server, createdAt: 1000, result }]);
  });

  it.each([
    ['cut off', '{"version":1,'],
    ['not an answer', 'null'],
    ['from another version', JSON.stringify({ version: 2, server, createdAt: 1000, result: noMatch })],
    ['without a date', JSON.stringify({ version: 1, server, result: noMatch })],
    ['without a result', JSON.stringify({ version: 1, server, createdAt: 1000 })],
    ['a match without an artwork', JSON.stringify({ version: 1, server, createdAt: 1000, result: { ...match, artwork: null } })],
    ['without a server', JSON.stringify({ version: 1, createdAt: 1000, result: noMatch })],
    ['an image from another server', JSON.stringify({ version: 1, server, createdAt: 1000, result: { ...match, artwork: { ...artwork, imageUrl: '@elsewhere.test/x' } } })],
  ])('skip a damaged file, and delete it after a week: %s', async (_why, content) => {
    store(content);
    await expect(readAnswers(2000)).resolves.toEqual([]);
    await expect(readAnswers(1001 + ANSWER_MAX_AGE_MS)).resolves.toEqual([]);
    expect(answerKeys()).toEqual([]);
  });

  it('are checked as strictly as the server\'s own: no links or pictures from elsewhere', async () => {
    const gallery = { event: null, price: null, palette: [], skeletonUrl: '@elsewhere.test/x' };
    store(JSON.stringify({ version: 1, server, createdAt: 1000, result: { ...match, artwork: { ...artwork, sourceUrl: 'javascript:alert(1)', gallery } } }));
    const [{ result }] = await readAnswers(2000);
    expect(result).toMatchObject({ artwork: { sourceUrl: null, gallery: { skeletonUrl: null } } });
  });
});
