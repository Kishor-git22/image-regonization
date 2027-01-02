import { type ArtworkDraft, MAX_PHOTOS, UploadError, canSave, detailsFor, emptyDraft, missingFields, prepareArtworkPhoto, uploadArtworks } from '../uploads';

const mockFiles: string[] = [];
jest.mock('expo-file-system', () => ({
  File: class extends Blob {
    constructor(uri: string) {
      super(['jpeg-bytes'], { type: 'image/jpeg' });
      mockFiles.push(uri);
    }
  },
}));
const mockManipulate = { resize: jest.fn(), renderAsync: jest.fn() };
jest.mock('expo-image-manipulator', () => ({
  SaveFormat: { JPEG: 'jpeg' },
  ImageManipulator: { manipulate: jest.fn(() => mockManipulate) },
}));

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const prepare = jest.fn(async (photo: { uri: string }) => ({ uri: photo.uri.replace('.jpg', '-small.jpg') }));

function draft(changes: Partial<ArtworkDraft> = {}): ArtworkDraft {
  return { ...emptyDraft({ uri: 'file:///a.jpg', width: 3000, height: 2000 }), title: 'Dusk', artist: 'R. Kumar', medium: 'Oil', ...changes };
}

function reply(status: number, body: unknown) {
  return jest.fn(async () => ({ ok: status < 400, status, json: async () => body }) as Response);
}

describe('the artwork form', () => {
  it('names the required fields still missing', () => {
    expect(missingFields(emptyDraft({ uri: 'x', width: 1, height: 1 }))).toEqual(['Title', 'Artist', 'Medium']);
    expect(missingFields(draft({ artist: '   ' }))).toEqual(['Artist']);
    expect(missingFields(draft())).toEqual([]);
  });

  it('allows Save only with complete photos and the rights confirmed', () => {
    expect(canSave([draft()], true)).toBe(true);
    expect(canSave([draft()], false)).toBe(false);
    expect(canSave([], true)).toBe(false);
    expect(canSave([draft(), draft({ medium: '' })], true)).toBe(false);
    expect(canSave(Array.from({ length: MAX_PHOTOS + 1 }, () => draft()), true)).toBe(false);
  });

  it('sends trimmed values and leaves empty optional fields out', () => {
    expect(detailsFor(draft({ title: '  Dusk ', year: ' ', price: '₹40,000' }))).toEqual({
      title: 'Dusk',
      artist: 'R. Kumar',
      medium: 'Oil',
      year: null,
      size: null,
      price: '₹40,000',
      description: null,
    });
  });
});

describe('uploading', () => {
  it('sends every photo with its details and the rights confirmation, with the API key', async () => {
    const fetchImpl = reply(201, { artworks: [{ id: 'gallery:1' }, { id: 'gallery:2' }] });
    await expect(uploadArtworks(settings, 7, [draft(), draft({ title: 'Second' })], true, { fetchImpl, prepare })).resolves.toBe(2);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://192.168.1.20:8000/v1/events/7/artworks');
    expect(init.headers).toEqual(expect.objectContaining({ 'X-API-Key': settings.apiKey }));
    const form = init.body as FormData;
    expect(form.getAll('images')).toHaveLength(2);
    expect(mockFiles.slice(-2)).toEqual(['file:///a-small.jpg', 'file:///a-small.jpg']);
    expect(JSON.parse(form.get('details') as string).map((d: { title: string }) => d.title)).toEqual(['Dusk', 'Second']);
    expect(form.get('rights_confirmed')).toBe('true');
  });

  it.each([
    ['an incomplete photo', [draft({ title: '' })], true, 7],
    ['no rights confirmation', [draft()], false, 7],
    ['a bad event id', [draft()], true, Number.NaN],
  ])('never sends a batch with %s', async (_why, drafts, rights, eventId) => {
    const fetchImpl = reply(201, {});
    await expect(uploadArtworks(settings, eventId, drafts, rights, { fetchImpl, prepare })).rejects.toThrow(UploadError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it.each([
    [401, {}, 'The API key was refused. Check it in Settings.'],
    [403, {}, "This key can't add artworks here. Ask the gallery for its upload key."],
    [404, {}, 'This event is no longer listed.'],
    [413, {}, 'The photos are too large to send together. Try fewer at a time.'],
    [415, {}, 'One of the photos is not a JPEG or PNG.'],
    [422, { detail: 'Confirm that you own the rights to these images' }, 'Confirm that you own the rights to these images'],
    [422, { detail: 'x'.repeat(201) }, 'Some details are missing or too long.'],
    [429, {}, 'Too many uploads. Wait a minute and try again.'],
    [503, {}, 'Uploads are switched off right now.'],
    [503, { detail: "ArtLens didn't answer, so this may or may not have been saved." }, 'may or may not have been saved'],
    [500, {}, 'ArtLens had a problem. Nothing was saved; try again.'],
  ])('explains a %i', async (status, body, message) => {
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl: reply(status, body), prepare })).rejects.toThrow(message);
  });

  it('tells a busy server apart from uploads being switched off', async () => {
    const busy = jest.fn(
      async () => ({ ok: false, status: 503, json: async () => ({}), headers: new Headers({ 'Retry-After': '10' }) }) as Response,
    );
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl: busy, prepare })).rejects.toThrow(
      'ArtLens is busy. Try again in a moment.',
    );
    expect(busy).toHaveBeenCalledTimes(1); // shown to the person; not retried automatically
    const off = jest.fn(async () => ({ ok: false, status: 503, json: async () => ({}), headers: new Headers() }) as Response);
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl: off, prepare })).rejects.toThrow(
      'Uploads are switched off right now.',
    );
    // A response with no headers object at all (some fetch mocks and older clients).
    const bare = jest.fn(async () => ({ ok: false, status: 503, json: async () => ({}) }) as Response);
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl: bare, prepare })).rejects.toThrow(
      'Uploads are switched off right now.',
    );
    expect(bare).toHaveBeenCalledTimes(1);
  });

  it("shows the server's own words when it can't save right now, not that it is busy", async () => {
    const detail = "ArtLens can't save this right now. Try again later.";
    const standby = jest.fn(
      async () => ({ ok: false, status: 503, json: async () => ({ detail }), headers: new Headers({ 'Retry-After': '600' }) }) as Response,
    );
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl: standby, prepare })).rejects.toThrow(detail);
  });

  it('explains a lost connection without the key or the address', async () => {
    const fetchImpl = jest.fn(async () => {
      throw new TypeError('Network request failed');
    });
    const failure = (await uploadArtworks(settings, 7, [draft()], true, { fetchImpl, prepare }).catch((error: Error) => error)) as Error;
    expect(failure.message).toBe('No connection to ArtLens. Check your signal or Wi-Fi.');
  });

  it('refuses an answer that is not a list of artworks', async () => {
    const fetchImpl = jest.fn(async () => ({ ok: true, status: 201, json: async () => Promise.reject(new SyntaxError('x')) }) as unknown as Response);
    await expect(uploadArtworks(settings, 7, [draft()], true, { fetchImpl, prepare })).rejects.toThrow('ArtLens sent an unexpected answer.');
  });

  it('shrinks a big photo to 2048 pixels as a JPEG', async () => {
    mockManipulate.renderAsync.mockResolvedValue({ saveAsync: jest.fn(async () => ({ uri: 'file:///small.jpg' })) });
    await expect(prepareArtworkPhoto({ uri: 'file:///big.jpg', width: 4000, height: 3000 })).resolves.toEqual({ uri: 'file:///small.jpg' });
    expect(mockManipulate.resize).toHaveBeenCalledWith({ width: 2048 });
  });

  it('leaves a small photo at its size', async () => {
    mockManipulate.resize.mockClear();
    mockManipulate.renderAsync.mockResolvedValue({ saveAsync: jest.fn(async () => ({ uri: 'file:///same.jpg' })) });
    await prepareArtworkPhoto({ uri: 'file:///s.jpg', width: 1000, height: 800 });
    expect(mockManipulate.resize).not.toHaveBeenCalled();
  });
});
