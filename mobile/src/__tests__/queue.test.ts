import { ScanError } from '../api';
import { MAX_AGE_MS, MAX_QUEUED, enqueue, flush, readQueue, shouldQueue } from '../queue';

// An in-memory stand-in for the phone's private folder.
const mockDisk = new Map<string, string>();
const mockDirs = new Set<string>();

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
  }
  class MockFile {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(...parts);
    }
    get exists() {
      return mockDisk.has(this.uri);
    }
    async text() {
      return mockDisk.get(this.uri) ?? '';
    }
    async write(content: string) {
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
const noMatch = { status: 'no_match' as const };

beforeEach(() => {
  mockDisk.clear();
  mockDirs.clear();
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
});

it('sends waiting photos oldest first, then deletes them', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  const send = jest.fn(async () => noMatch);
  const finished = await flush(send, 3000);
  expect(finished.map((f) => f.createdAt)).toEqual([1000, 2000]);
  expect(send).toHaveBeenCalledTimes(2);
  expect(await readQueue()).toEqual([]);
  expect(queuedPhotos()).toEqual([]);
});

it('stops at the first sign of still no signal and keeps the rest', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  const send = jest.fn().mockRejectedValue(new ScanError('No connection', true));
  await expect(flush(send, 3000)).resolves.toEqual([]);
  expect(send).toHaveBeenCalledTimes(1);
  expect(await readQueue()).toHaveLength(2);
});

it('drops a photo the server refuses for a reason waiting will not fix', async () => {
  await enqueue(photo, 1000);
  await flush(jest.fn().mockRejectedValue(new ScanError('API key refused', false)), 2000);
  expect(await readQueue()).toEqual([]);
  expect(queuedPhotos()).toEqual([]);
});

it('throws away photos older than a day without sending them', async () => {
  await enqueue(photo, 0);
  const send = jest.fn(async () => noMatch);
  await expect(flush(send, MAX_AGE_MS + 1)).resolves.toEqual([]);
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
  const first = flush(send, 2000);
  await expect(flush(send, 2000)).resolves.toEqual([]);
  await Promise.resolve();
  release();
  await expect(first).resolves.toHaveLength(1);
  expect(send).toHaveBeenCalledTimes(1);
});

it('drops a waiting scan whose photo is gone, instead of waiting for signal forever', async () => {
  await enqueue(photo, 1000);
  await enqueue(photo, 2000);
  mockDisk.delete(queuedPhotos()[0]);
  const send = jest.fn(async () => noMatch);
  const finished = await flush(send, 3000);
  expect(send).toHaveBeenCalledTimes(1);
  expect(finished).toHaveLength(1);
  expect(await readQueue()).toEqual([]);
});
