import type { ClosestArtwork } from 'artlens-artwork-finder';

const mockFiles = new Map<string, string>();
jest.mock('expo-file-system', () => {
  const join = (parts: (string | { uri: string })[]) => parts.map((part) => (typeof part === 'string' ? part : part.uri)).join('/');
  class Entry {
    uri: string;
    constructor(...parts: (string | { uri: string })[]) {
      this.uri = join(parts);
    }
    get exists() {
      return mockFiles.has(this.uri);
    }
    async text() {
      return mockFiles.get(this.uri);
    }
  }
  return { File: Entry, Directory: Entry, Paths: { document: { uri: 'file:///documents' } } };
});
const mockFinder = { open: jest.fn(), find: jest.fn() };
const mockCreate = jest.fn();
jest.mock('react-native-nitro-modules', () => ({ NitroModules: { createHybridObject: (name: string) => mockCreate(name) } }));

const DETAILS = 'file:///documents/phone-scan/artworks.json';
const photo = { uri: 'file:///small.jpg', width: 1024, height: 768 };
const entry = (id: string) => ({
  artwork: { id, title: 'Water Lilies', image_url: `/v1/artworks/${id}/image`, source: 'The Met', date: '1906' },
  artist: { name: 'Claude Monet', life: '1840–1926' },
  duplicates: [],
});
const file = (artworks: Record<string, unknown>) => JSON.stringify({ format: 1, artworks });
const NOTHING = { match: null, nearest: null };

let warn: jest.SpyInstance;

/** The module keeps its state, so each test gets a fresh copy. */
function fresh() {
  let module: typeof import('../phoneScan') | undefined;
  jest.isolateModules(() => {
    module = jest.requireActual<typeof import('../phoneScan')>('../phoneScan');
  });
  return module!;
}

async function answer(closest: ClosestArtwork) {
  const phone = fresh();
  await phone.preparePhoneScan();
  mockFinder.find.mockResolvedValue(closest);
  return phone.recogniseOnPhone(photo);
}

beforeEach(() => {
  jest.clearAllMocks();
  mockFiles.clear();
  mockFiles.set(DETAILS, file({ 'met:1': entry('met:1'), 'met:2': entry('met:3'), 'met:4': { artwork: { id: 'met:4' } } }));
  mockCreate.mockReturnValue(mockFinder);
  mockFinder.open.mockResolvedValue(10046);
  warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
});
afterEach(() => warn.mockRestore());

describe('a photo the phone can read', () => {
  it('is a match at exactly the sure limits, with the same details a server match has', async () => {
    const found = await answer({ id: 'met:1', similarity: 0.8, lead: 0.15 });
    expect(mockFinder.open).toHaveBeenCalledWith('file:///documents/phone-scan');
    expect(mockFinder.find).toHaveBeenCalledWith('file:///small.jpg');
    expect(found.nearest).toBeNull();
    expect(found.match).toMatchObject({
      status: 'match',
      artwork: { id: 'met:1', title: 'Water Lilies', date: '1906', imageUrl: '/v1/artworks/met:1/image' },
      artist: { name: 'Claude Monet', life: '1840–1926' },
      duplicates: [],
    });
  });

  it.each([
    ['not close enough', 0.799, 0.5],
    ['another artwork nearly as close', 0.95, 0.149],
    ['only just worth naming', 0.6, 0],
  ])('is only a guess when it is %s', async (_, similarity, lead) => {
    const found = await answer({ id: 'met:1', similarity, lead });
    expect(found.match).toBeNull();
    expect(found.nearest).toMatchObject({ artwork: { id: 'met:1' }, artist: { name: 'Claude Monet' } });
  });

  it.each([
    ['too far from every artwork', 'met:1', 0.599],
    ['an artwork without details', 'met:9', 0.99],
    ['details of another artwork', 'met:2', 0.99],
    ['broken details', 'met:4', 0.99],
    ['a name every object has', 'constructor', 0.99],
    ['numbers that are not numbers', 'met:1', NaN],
  ])('is left to the server: %s', async (_, id, similarity) => {
    expect(await answer({ id, similarity, lead: 0.9 })).toEqual(NOTHING);
  });
});

describe('everything else goes to the server', () => {
  it('until the finder is ready', async () => {
    const phone = fresh();
    let opened: (count: number) => void = () => undefined;
    mockFinder.open.mockReturnValue(new Promise((resolve) => (opened = resolve)));
    const preparing = phone.preparePhoneScan();
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
    expect(mockFinder.find).not.toHaveBeenCalled();
    opened(10046);
    await preparing;
    mockFinder.find.mockResolvedValue({ id: 'met:1', similarity: 0.9, lead: 0.3 });
    expect((await phone.recogniseOnPhone(photo)).match).not.toBeNull();
  });

  it('when a photo cannot be read', async () => {
    const phone = fresh();
    await phone.preparePhoneScan();
    mockFinder.find.mockRejectedValue(new Error('smaller than 224 pixels'));
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
    mockFinder.find.mockImplementation(() => {
      throw 'gone';
    });
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
  });

  it('on a phone without the files, quietly', async () => {
    mockFiles.clear();
    const phone = fresh();
    await phone.preparePhoneScan();
    expect(mockCreate).not.toHaveBeenCalled();
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
    expect(warn).not.toHaveBeenCalled();
  });

  it('on an app build without the finder, such as Android, quietly', async () => {
    mockCreate.mockImplementation(() => {
      throw new Error('ArtworkFinder is not registered');
    });
    const phone = fresh();
    await phone.preparePhoneScan();
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
    expect(warn).not.toHaveBeenCalled();
  });

  it.each([
    ['cut short', '{"format":1,'],
    ['nothing', 'null'],
    ['another format', '{"format":2,"artworks":{}}'],
    ['no artworks', '{"format":1}'],
  ])('with a broken details file: %s', async (_, content) => {
    mockFiles.set(DETAILS, content);
    const phone = fresh();
    await phone.preparePhoneScan();
    expect(mockFinder.open).not.toHaveBeenCalled();
    expect(await phone.recogniseOnPhone(photo)).toEqual(NOTHING);
    expect(warn).toHaveBeenCalledTimes(1);
  });
});

describe('getting ready', () => {
  it('opens the files once, however often it is asked', async () => {
    const phone = fresh();
    await Promise.all([phone.preparePhoneScan(), phone.preparePhoneScan()]);
    await phone.preparePhoneScan();
    expect(mockFinder.open).toHaveBeenCalledTimes(1);
  });

  it('is tried again after a failure', async () => {
    const phone = fresh();
    mockFinder.open.mockRejectedValueOnce(new Error('no space left'));
    await phone.preparePhoneScan();
    expect(warn).toHaveBeenCalledWith('recognising on the phone is off: no space left');
    await phone.preparePhoneScan();
    expect(mockFinder.open).toHaveBeenCalledTimes(2);
  });
});
