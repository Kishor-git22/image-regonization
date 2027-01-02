import {
  type GalleryEvent,
  GalleryError,
  eventStatus,
  fetchEvents,
  fetchGalleries,
  formatRange,
  localDate,
  readEvents,
  readGalleries,
} from '../galleries';
import { MAP_HEIGHT, MAP_WIDTH, project } from '../indiaMap';

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.0827, longitude: 80.2707, has_events: true };

function event(startsOn: string, endsOn: string): GalleryEvent {
  return { id: 1, name: 'Show', description: null, startsOn, endsOn, artworkCount: 0 };
}

function reply(status: number, body: unknown) {
  return jest.fn(async () => ({ ok: status < 400, status, json: async () => body }) as Response);
}

describe('reading galleries', () => {
  it('keeps good galleries and their event flag', () => {
    expect(readGalleries({ galleries: [abc, { ...abc, id: 2, has_events: false }] })).toEqual([
      { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.0827, longitude: 80.2707, hasEvents: true },
      { id: 2, name: 'Gallery ABC', city: 'Chennai', latitude: 13.0827, longitude: 80.2707, hasEvents: false },
    ]);
  });

  it.each([
    ['no id', { ...abc, id: undefined }],
    ['a negative id', { ...abc, id: -1 }],
    ['a fractional id', { ...abc, id: 1.5 }],
    ['an empty name', { ...abc, name: '' }],
    ['an overlong name', { ...abc, name: 'x'.repeat(201) }],
    ['a latitude off the globe', { ...abc, latitude: 91 }],
    ['a longitude that is text', { ...abc, longitude: '80' }],
    ['not an object', 'Gallery ABC'],
  ])('drops a gallery with %s', (_why, bad) => {
    expect(readGalleries({ galleries: [bad, abc] })).toHaveLength(1);
  });

  it('treats anything but true as no events', () => {
    expect(readGalleries({ galleries: [{ ...abc, has_events: 'yes' }] })[0].hasEvents).toBe(false);
  });

  it.each([null, [], { galleries: 'x' }])('refuses a body that is not a gallery list: %p', (body) => {
    expect(() => readGalleries(body)).toThrow(GalleryError);
  });
});

describe('reading events', () => {
  const good = { id: 7, name: 'Temple Lines', description: 'Ink.', starts_on: '2026-11-13', ends_on: '2026-11-15' };

  it('keeps good events', () => {
    expect(readEvents({ events: [good] })).toEqual([
      { id: 7, name: 'Temple Lines', description: 'Ink.', startsOn: '2026-11-13', endsOn: '2026-11-15', artworkCount: 0 },
    ]);
  });

  it.each([
    ['a bad start date', { ...good, starts_on: '13/11/2026' }],
    ['no end date', { ...good, ends_on: null }],
    ['no name', { ...good, name: undefined }],
  ])('drops an event with %s', (_why, bad) => {
    expect(readEvents({ events: [bad] })).toEqual([]);
  });

  it('allows a missing description', () => {
    expect(readEvents({ events: [{ ...good, description: null }] })[0].description).toBeNull();
  });

  it('refuses a body without events', () => {
    expect(() => readEvents({})).toThrow(GalleryError);
  });
});

describe('event dates', () => {
  it.each([
    ['2026-11-12', 'upcoming'],
    ['2026-11-13', 'on-now'],
    ['2026-11-14', 'on-now'],
    ['2026-11-15', 'on-now'],
    ['2026-11-16', 'past'],
  ])('on %s a Fri–Sun event is %s', (today, status) => {
    expect(eventStatus(event('2026-11-13', '2026-11-15'), today)).toBe(status);
  });

  it('formats a weekend in one month', () => {
    expect(formatRange(event('2026-11-13', '2026-11-15'))).toBe('Fri 13 – Sun 15 Nov 2026');
  });

  it('formats a weekend across two months', () => {
    expect(formatRange(event('2026-10-30', '2026-11-01'))).toBe('Fri 30 Oct – Sun 1 Nov 2026');
  });

  it('formats a one-day event', () => {
    expect(formatRange(event('2026-11-14', '2026-11-14'))).toBe('Sat 14 Nov 2026');
  });

  it("uses the phone's own date", () => {
    expect(localDate(new Date(2026, 0, 5, 23, 30))).toBe('2026-01-05');
  });
});

describe('calling the API', () => {
  it('sends the key in a header and reads the galleries', async () => {
    const fetchImpl = reply(200, { galleries: [abc] });
    await expect(fetchGalleries(settings, fetchImpl)).resolves.toHaveLength(1);
    expect(fetchImpl).toHaveBeenCalledWith(
      'http://192.168.1.20:8000/v1/galleries',
      expect.objectContaining({ headers: expect.objectContaining({ 'X-API-Key': settings.apiKey }) }),
    );
  });

  it("reads a gallery's events", async () => {
    const fetchImpl = reply(200, { events: [] });
    await expect(fetchEvents(settings, 3, fetchImpl)).resolves.toEqual([]);
    expect(fetchImpl.mock.calls[0]).toEqual(['http://192.168.1.20:8000/v1/galleries/3/events', expect.anything()]);
  });

  it('never builds a URL from a bad gallery id', async () => {
    const fetchImpl = reply(200, { events: [] });
    await expect(fetchEvents(settings, Number.NaN, fetchImpl)).rejects.toThrow(GalleryError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it.each([
    [401, 'The API key was refused. Check it in Settings.'],
    [404, 'This gallery is no longer listed.'],
    [500, 'ArtLens had a problem. Please try again.'],
  ])('explains a %i', async (status, message) => {
    await expect(fetchGalleries(settings, reply(status, {}))).rejects.toThrow(message);
  });

  it.each([
    [401, false],
    [403, false],
    [404, false],
    [429, true],
    [500, true],
    [503, true],
  ])('after a %i, trying again by itself: %p', async (status, retry) => {
    await expect(fetchGalleries(settings, reply(status, {}))).rejects.toMatchObject({ retry });
  });

  it('explains a lost connection without the key or the address', async () => {
    const fetchImpl = jest.fn(async () => {
      throw new TypeError('Network request failed');
    });
    const failure = await fetchGalleries(settings, fetchImpl).catch((error: Error) => error);
    expect(failure).toBeInstanceOf(GalleryError);
    expect((failure as Error).message).toBe('No connection to ArtLens. Check your signal or Wi-Fi.');
  });

  it('explains an answer that is not JSON', async () => {
    const fetchImpl = jest.fn(async () => ({ ok: true, status: 200, json: async () => Promise.reject(new SyntaxError('x')) }) as unknown as Response);
    await expect(fetchGalleries(settings, fetchImpl)).rejects.toMatchObject({ message: 'ArtLens sent an unexpected answer. Please try again.', retry: true });
  });
});

describe('the India map', () => {
  it.each([
    ['Chennai', 13.0827, 80.2707],
    ['New Delhi', 28.6139, 77.209],
    ['Guwahati', 26.1445, 91.7362],
    ['Kochi', 9.9312, 76.2673],
  ])('places %s inside the map', (_city, latitude, longitude) => {
    const { x, y } = project(latitude, longitude);
    expect(x).toBeGreaterThan(0);
    expect(x).toBeLessThan(MAP_WIDTH);
    expect(y).toBeGreaterThan(0);
    expect(y).toBeLessThan(MAP_HEIGHT);
  });

  it('puts Delhi north-west of Kolkata', () => {
    const delhi = project(28.6139, 77.209);
    const kolkata = project(22.5726, 88.3639);
    expect(delhi.x).toBeLessThan(kolkata.x);
    expect(delhi.y).toBeLessThan(kolkata.y);
  });
});
