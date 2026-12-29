import { enabled, features, optedIn } from '../features';

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const artwork = {
  id: 'met:1',
  title: 'T',
  date: null,
  medium: null,
  imageUrl: '/v1/artworks/met:1/image',
  source: 'Met',
  sourceUrl: null,
  creditLine: null,
};

describe('feature switches', () => {
  it.each([
    [undefined, true],
    ['', true],
    ['true', true],
    ['1', true],
    ['false', false],
    [' FALSE ', false],
  ])('%p turns the feature %s', (value, expected) => {
    expect(enabled(value)).toBe(expected);
  });
});

describe('switches that are off unless turned on', () => {
  it.each([
    [undefined, false],
    ['', false],
    ['1', false],
    ['false', false],
    ['true', true],
    [' TRUE ', true],
  ])('%p turns the feature %s', (value, expected) => {
    expect(optedIn(value)).toBe(expected);
  });

  it('opens the detail page after a match by default, with no label left on the camera', () => {
    expect(features.stickyLens).toBe(false);
  });

  it('EXPO_PUBLIC_STICKY_LENS=true keeps a match on the camera', () => {
    const before = process.env.EXPO_PUBLIC_STICKY_LENS;
    jest.resetModules();
    process.env.EXPO_PUBLIC_STICKY_LENS = 'true';
    try {
      expect(jest.requireActual<typeof import('../features')>('../features').features.stickyLens).toBe(true);
    } finally {
      if (before === undefined) delete process.env.EXPO_PUBLIC_STICKY_LENS;
      else process.env.EXPO_PUBLIC_STICKY_LENS = before;
      jest.resetModules();
    }
  });
});

describe('recognising on the phone', () => {
  it('is off by default', () => {
    expect(features.phoneScan).toBe(false);
  });

  it('EXPO_PUBLIC_PHONE_SCAN=true switches it on', () => {
    const before = process.env.EXPO_PUBLIC_PHONE_SCAN;
    jest.resetModules();
    process.env.EXPO_PUBLIC_PHONE_SCAN = 'true';
    try {
      expect(jest.requireActual<typeof import('../features')>('../features').features.phoneScan).toBe(true);
    } finally {
      if (before === undefined) delete process.env.EXPO_PUBLIC_PHONE_SCAN;
      else process.env.EXPO_PUBLIC_PHONE_SCAN = before;
      jest.resetModules();
    }
  });
});

describe('result images', () => {
  afterEach(() => jest.resetModules());

  function load(smallImages: boolean) {
    jest.doMock('../features', () => ({ features: { offlineQueue: true, smallImages } }));
    return jest.requireActual<typeof import('../images')>('../images');
  }

  it('asks for the small image first when switched on, and the original on request', () => {
    const images = load(true);
    expect(images.resultImage(settings, artwork, {}, false).uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image?w=600');
    expect(images.resultImage(settings, artwork, {}, true).uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image');
    expect(images.offersFullSize()).toBe(true);
  });

  it('always loads the original when switched off', () => {
    const images = load(false);
    expect(images.resultImage(settings, artwork, {}, false).uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image');
    expect(images.offersFullSize()).toBe(false);
  });

  it('keeps the key and phone labels in headers, never in the address', () => {
    const images = load(true);
    const source = images.resultImage(settings, artwork, { 'X-Install-Id': 'id-1' }, false);
    expect(source.headers).toEqual({ 'X-Install-Id': 'id-1', 'X-API-Key': settings.apiKey });
    expect(source.uri).not.toContain(settings.apiKey);
  });
});
