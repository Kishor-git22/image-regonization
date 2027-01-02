import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Dimensions, StyleSheet } from 'react-native';

import { RETRY_EVERY_MS } from '../backOnline';
import type { Gallery } from '../galleries';
import { MAP_HEIGHT, MAP_WIDTH, project } from '../indiaMap';
import { GalleryMapScreen, nearestPin, sortGalleries } from '../screens/GalleryMapScreen';
import { GalleryScreen, groupEvents } from '../screens/GalleryScreen';
import { CONTENT_MAX } from '../theme';

let mockListeners = 0;
let mockOnline: ((event: { isConnected?: boolean }) => void) | null = null;
jest.mock('expo-network', () => ({
  addNetworkStateListener: (listener: (event: object) => void) => {
    mockOnline = listener;
    mockListeners += 1;
    return { remove: () => (mockOnline = null) };
  },
}));

// New settings for each test: what was loaded is kept per settings.
let settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
beforeEach(() => {
  settings = { ...settings };
});
const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.0827, longitude: 80.2707, has_events: true };
const z = { id: 9, name: 'Gallery Z', city: 'Guwahati', latitude: 26.1445, longitude: 91.7362, has_events: false };
const efg = { id: 2, name: 'Gallery EFG', city: 'Mumbai', latitude: 19.076, longitude: 72.8777, has_events: true };
const ABC: Gallery = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.0827, longitude: 80.2707, hasEvents: true };

function answer(...bodies: { status?: number; body: unknown }[]) {
  const mock = jest.fn();
  for (const { status = 200, body } of bodies) {
    mock.mockResolvedValueOnce({ ok: status < 400, status, json: async () => body });
  }
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
}

async function layoutMap(width = 340) {
  await act(async () => {
    fireEvent(screen.getByTestId('india-map'), 'layout', { nativeEvent: { layout: { width, height: 380, x: 0, y: 0 } } });
  });
}

const NO_SIGNAL = 'No connection to ArtLens. Check your signal or Wi-Fi.';

describe('GalleryMapScreen', () => {
  const page = () => <GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={jest.fn()} />;

  it('loads by itself when the signal is back', async () => {
    const fetchMock = answer().mockRejectedValueOnce(new TypeError('offline'));
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ galleries: [abc] }) });
    await render(page());
    expect(await screen.findByText(NO_SIGNAL)).toBeTruthy();
    await act(async () => mockOnline?.({ isConnected: true }));
    expect(screen.getByText('1 gallery · 1 with events')).toBeTruthy();
    expect(screen.queryByText(NO_SIGNAL)).toBeNull();
    expect(mockOnline).toBeNull(); // nothing left to wait for
  });

  it('listens once for all tries, so a phone that says "connected" to each new listener causes no loop', async () => {
    const fetchMock = answer().mockRejectedValue(new TypeError('offline'));
    await render(page());
    await screen.findByText(NO_SIGNAL);
    const before = mockListeners;
    await act(async () => mockOnline?.({ isConnected: true }));
    await act(async () => mockOnline?.({ isConnected: true }));
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(mockListeners).toBe(before);
  });

  it('keeps trying after a failure even when the network raises no event', async () => {
    jest.useFakeTimers();
    try {
      const fetchMock = answer().mockRejectedValue(new TypeError('offline'));
      await render(page());
      await act(async () => undefined);
      for (const calls of [2, 3]) {
        await act(async () => jest.advanceTimersByTime(RETRY_EVERY_MS));
        expect(fetchMock).toHaveBeenCalledTimes(calls);
      }
    } finally {
      jest.useRealTimers();
    }
  });

  it('does not keep asking when waiting will not help', async () => {
    answer({ status: 401, body: {} });
    await render(page());
    expect(await screen.findByText('The API key was refused. Check it in Settings.')).toBeTruthy();
    expect(mockOnline).toBeNull();
  });

  it('explains a failure it does not know', async () => {
    answer({ body: { galleries: [abc] } });
    const broken = jest.spyOn(Array.prototype, 'sort').mockImplementationOnce(() => {
      throw new Error('x');
    });
    await render(page());
    broken.mockRestore();
    expect(await screen.findByText('Something went wrong. Please try again.')).toBeTruthy();
  });

  it('shows what was loaded when coming back without signal, then refreshes it quietly', async () => {
    const fetchMock = answer({ body: { galleries: [abc] } });
    const first = await render(page());
    await screen.findByText('1 gallery · 1 with events');
    await first.unmount();
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => ({ galleries: [abc, z] }) });
    await render(page());
    expect(screen.queryByLabelText('Loading galleries')).toBeNull();
    await act(async () => undefined);
    expect(screen.getByText('1 gallery · 1 with events')).toBeTruthy();
    expect(screen.queryByText(NO_SIGNAL)).toBeNull();
    await act(async () => mockOnline?.({ isConnected: true }));
    expect(screen.getByText('2 galleries · 1 with events')).toBeTruthy();
  });

  it('drops what was loaded when the server refuses the key', async () => {
    answer({ body: { galleries: [abc] } }, { status: 401, body: {} }, { status: 500, body: {} });
    for (const expected of ['1 gallery · 1 with events', 'The API key was refused. Check it in Settings.', 'ArtLens had a problem. Please try again.']) {
      const visit = await render(page());
      expect(await screen.findByText(expected)).toBeTruthy();
      if (expected !== '1 gallery · 1 with events') expect(screen.queryByText('1 gallery · 1 with events')).toBeNull();
      await visit.unmount();
    }
  });

  it('ignores an older request that fails after a newer one answered', async () => {
    let fail: (error: Error) => void = () => undefined;
    const fetchMock = answer().mockRejectedValueOnce(new TypeError('offline'));
    await render(page());
    await screen.findByText(NO_SIGNAL);
    fetchMock.mockReturnValueOnce(new Promise((_resolve, reject) => (fail = reject)));
    fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ galleries: [abc] }) });
    await act(async () => mockOnline?.({ isConnected: true }));
    await act(async () => mockOnline?.({ isConnected: true }));
    await act(async () => fail(new TypeError('timed out')));
    expect(screen.getByText('1 gallery · 1 with events')).toBeTruthy();
    expect(mockOnline).toBeNull();
  });

  describe('on other screens', () => {
    const before = Dimensions.get('window');
    const turn = (width: number, height: number) => act(async () => Dimensions.set({ window: { ...before, width, height } }));
    const styleOf = (id: string) => StyleSheet.flatten(screen.getByTestId(id).props.style);
    afterEach(() => turn(before.width, before.height));

    it('puts map and list side by side on a tablet held sideways, with the whole map in view', async () => {
      await turn(1280, 800);
      answer({ body: { galleries: [abc] } });
      await render(page());
      await screen.findByTestId('india-map');
      expect((styleOf('map-part').width as number) * (MAP_HEIGHT / MAP_WIDTH)).toBeCloseTo(480);
      expect(styleOf('list-part').flex).toBe(1);
      // The list beside the map is no wider than a page of its own: 1280 dp would stretch its cards.
      const content = StyleSheet.flatten(screen.getByTestId('map-page').props.contentContainerStyle);
      expect(content.maxWidth).toBeCloseTo(480 / (MAP_HEIGHT / MAP_WIDTH) + 24 + CONTENT_MAX);
      expect(content.alignSelf).toBe('center');
    });

    it.each([
      ['a tablet held upright', 800, 1280],
      ['a phone', 360, 640],
      ['a phone held sideways', 800, 360],
    ])('keeps the list under the full-width map on %s', async (_what, width, height) => {
      await turn(width, height);
      answer({ body: { galleries: [abc] } });
      await render(page());
      await screen.findByTestId('india-map');
      expect(styleOf('map-part').width).toBeUndefined();
      expect(styleOf('list-part').flex).toBeUndefined();
    });
  });

  it('shows every gallery, with those that have events first and highlighted', async () => {
    answer({ body: { galleries: [z, abc, efg] } });
    await render(<GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={jest.fn()} />);
    expect(await screen.findByText('3 galleries · 2 with events')).toBeTruthy();
    const names = screen.getAllByText(/^Gallery [A-Z]+$/).map((node) => node.props.children);
    expect(names).toEqual(['Gallery ABC', 'Gallery EFG', 'Gallery Z']);
    expect(screen.getAllByText('Events')).toHaveLength(2);
    expect(screen.getByLabelText('Gallery Z, Guwahati')).toBeTruthy();
  });

  it('draws a pin per gallery on the map, placed from its coordinates', async () => {
    answer({ body: { galleries: [abc, z] } });
    await render(<GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={jest.fn()} />);
    await screen.findByTestId('india-map');
    await layoutMap();
    expect(screen.getByTestId('pin-1')).toBeTruthy();
    expect(screen.getByTestId('pin-9')).toBeTruthy();
    expect(screen.getByLabelText('Map of India with 2 galleries')).toBeTruthy();
  });

  it('opens a gallery from its pin and from the list', async () => {
    answer({ body: { galleries: [abc] } });
    const onOpen = jest.fn();
    await render(<GalleryMapScreen settings={settings} onOpen={onOpen} onBack={jest.fn()} />);
    await screen.findByTestId('india-map');
    await layoutMap();
    await fireEvent.press(screen.getByTestId('pin-1'));
    await fireEvent.press(screen.getByLabelText('Gallery ABC, Chennai, has events'));
    expect(onOpen).toHaveBeenCalledTimes(2);
    expect(onOpen).toHaveBeenLastCalledWith(ABC);
  });

  describe('the pins', () => {
    const near: Gallery = { ...ABC, id: 3, name: 'Gallery Near', latitude: 14.1, hasEvents: false };
    const WIDTH = 340;
    const ratio = WIDTH / MAP_WIDTH;
    const placed = (gallery: Gallery) => {
      const { x, y } = project(gallery.latitude, gallery.longitude);
      return { x: x * ratio, y: y * ratio };
    };
    /** Where a place on the map is inside the area to tap of `pressed`. */
    const inside = (pressed: Gallery, x: number, y: number) => ({ locationX: x - placed(pressed).x + 24, locationY: y - placed(pressed).y + 24 });

    it('have 48 dp to tap around a dot that keeps its size, centred on the place', async () => {
      answer({ body: { galleries: [abc, z] } });
      await render(page());
      await screen.findByTestId('india-map');
      await layoutMap(WIDTH);
      for (const [gallery, size] of [[ABC, 18], [{ ...ABC, id: 9, latitude: z.latitude, longitude: z.longitude }, 14]] as const) {
        const pin = screen.getByTestId(`pin-${gallery.id}`);
        expect(pin).toHaveStyle({ width: 48, height: 48, alignItems: 'center', justifyContent: 'center' });
        expect(screen.getByTestId(`dot-${gallery.id}`)).toHaveStyle({ width: size, height: size });
        const spot = StyleSheet.flatten(pin.parent?.props.style);
        expect(spot.left + 24).toBeCloseTo(placed(gallery).x);
        expect(spot.top + 24).toBeCloseTo(placed(gallery).y);
      }
    });

    it('open the nearest gallery where their areas overlap, whichever lies on top', async () => {
      answer({ body: { galleries: [abc, { ...abc, id: near.id, name: near.name, latitude: near.latitude, has_events: false }] } });
      const onOpen = jest.fn();
      await render(<GalleryMapScreen settings={settings} onOpen={onOpen} onBack={jest.fn()} />);
      await screen.findByTestId('india-map');
      await layoutMap(WIDTH);
      const [a, b] = [placed(ABC), placed(near)];
      expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeLessThan(24); // both dots lie inside both areas
      await fireEvent.press(screen.getByTestId('pin-3'), { nativeEvent: inside(near, a.x, a.y + 2) });
      expect(onOpen).toHaveBeenLastCalledWith(ABC);
      await fireEvent.press(screen.getByTestId('pin-3'), { nativeEvent: inside(near, b.x, b.y) });
      expect(onOpen).toHaveBeenLastCalledWith(near);
      await fireEvent.press(screen.getByTestId('pin-1'), { nativeEvent: inside(ABC, b.x, b.y - 2) });
      expect(onOpen).toHaveBeenLastCalledWith(near);
    });

    it('keep the pin that was chosen when two share a place, or a screen reader gives none', () => {
      const same = { ...ABC, id: 4 };
      expect(nearestPin(same, [ABC, same], ratio, { locationX: 24, locationY: 24 })).toBe(same);
      expect(nearestPin(near, [ABC, near], ratio, {})).toBe(near);
    });
  });

  it('keeps each dot of the legend beside its words', async () => {
    answer({ body: { galleries: [abc] } });
    await render(page());
    for (const words of ['Events on now or coming up', 'Gallery']) {
      const text = await screen.findByText(words);
      expect(text).toHaveStyle({ flexShrink: 1 });
      // The pair wraps as one, and is never wider than the page.
      expect(text.parent).toHaveStyle({ flexDirection: 'row', maxWidth: '100%' });
      expect(text.parent?.children).toHaveLength(2);
    }
  });

  it('says so when no galleries are listed', async () => {
    answer({ body: { galleries: [] } });
    await render(<GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={jest.fn()} />);
    expect(await screen.findByText('No galleries are listed yet.')).toBeTruthy();
  });

  it('shows the error and tries again', async () => {
    const fetchMock = answer({ status: 401, body: {} }, { body: { galleries: [abc] } });
    await render(<GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={jest.fn()} />);
    expect(await screen.findByText('The API key was refused. Check it in Settings.')).toBeTruthy();
    await fireEvent.press(screen.getByText('Try again'));
    expect(await screen.findByText('1 gallery · 1 with events')).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('goes back to the camera', async () => {
    answer({ body: { galleries: [] } });
    const onBack = jest.fn();
    await render(<GalleryMapScreen settings={settings} onOpen={jest.fn()} onBack={onBack} />);
    await fireEvent.press(screen.getByLabelText('Back to the camera'));
    expect(onBack).toHaveBeenCalled();
  });

  it('sorts by events, then by name', () => {
    const galleries = [z, efg, abc].map((g) => ({ ...g, hasEvents: g.has_events }));
    expect(sortGalleries(galleries).map((g) => g.id)).toEqual([1, 2, 9]);
  });
});

describe('GalleryScreen', () => {
  const events = [
    { id: 1, name: 'Monsoon Colours', description: 'Watercolours.', starts_on: '2026-11-06', ends_on: '2026-11-08' },
    { id: 2, name: 'Temple Lines', description: null, starts_on: '2026-11-13', ends_on: '2026-11-15' },
    { id: 3, name: 'Kolam and Form', description: null, starts_on: '2026-11-20', ends_on: '2026-11-22' },
  ];

  it('groups the events as on now, upcoming and past, with their dates', async () => {
    answer({ body: { gallery: abc, events } });
    await render(<GalleryScreen settings={settings} gallery={ABC} onBack={jest.fn()} today="2026-11-14" />);
    expect(await screen.findByText('Temple Lines')).toBeTruthy();
    expect(screen.getByText('Gallery ABC')).toBeTruthy();
    expect(screen.getByText('Fri 13 – Sun 15 Nov 2026')).toBeTruthy();
    expect(screen.getByText('Watercolours.')).toBeTruthy();
    expect(screen.getAllByText('On now')).toHaveLength(2); // the heading and the badge
    expect(screen.getAllByText('Upcoming')).toHaveLength(2);
    expect(screen.getAllByText('Past')).toHaveLength(2);
    expect(globalThis.fetch).toHaveBeenCalledWith('http://192.168.1.20:8000/v1/galleries/1/events', expect.anything());
  });

  it('lets the badge go under a title that leaves no room beside it', async () => {
    answer({ body: { gallery: abc, events } });
    await render(<GalleryScreen settings={settings} gallery={ABC} onBack={jest.fn()} today="2026-11-14" />);
    const name = await screen.findByText('Temple Lines');
    expect(StyleSheet.flatten(name.props.style).flexShrink).toBe(1);
    expect(StyleSheet.flatten(name.parent?.props.style).flexWrap).toBe('wrap');
  });

  it('keeps the events already loaded when the signal drops', async () => {
    const fetchMock = answer({ body: { gallery: abc, events } });
    const page = () => <GalleryScreen settings={settings} gallery={ABC} onBack={jest.fn()} today="2026-11-14" />;
    const first = await render(page());
    await screen.findByText('Temple Lines');
    await first.unmount();
    fetchMock.mockRejectedValue(new TypeError('offline'));
    await render(page());
    await act(async () => undefined);
    expect(screen.getByText('Temple Lines')).toBeTruthy();
    expect(screen.queryByText(NO_SIGNAL)).toBeNull();
  });

  it('says so when the gallery has no events', async () => {
    answer({ body: { gallery: abc, events: [] } });
    await render(<GalleryScreen settings={settings} gallery={ABC} onBack={jest.fn()} today="2026-11-14" />);
    expect(await screen.findByText('No events yet. Check back for the next weekend show.')).toBeTruthy();
  });

  it('shows the error and tries again', async () => {
    answer({ status: 404, body: {} }, { body: { gallery: abc, events } });
    await render(<GalleryScreen settings={settings} gallery={ABC} onBack={jest.fn()} today="2026-11-14" />);
    expect(await screen.findByText('This gallery is no longer listed.')).toBeTruthy();
    await fireEvent.press(screen.getByText('Try again'));
    await waitFor(() => expect(screen.getByText('Temple Lines')).toBeTruthy());
  });

  it('goes back to the map', async () => {
    answer({ body: { gallery: abc, events: [] } });
    const onBack = jest.fn();
    await render(<GalleryScreen settings={settings} gallery={ABC} onBack={onBack} today="2026-11-14" />);
    await fireEvent.press(screen.getByLabelText('Back to the map'));
    expect(onBack).toHaveBeenCalled();
  });

  it('lists past events newest first', () => {
    const past = [
      { id: 1, name: 'a', description: null, startsOn: '2026-10-02', endsOn: '2026-10-04', artworkCount: 0 },
      { id: 2, name: 'b', description: null, startsOn: '2026-10-30', endsOn: '2026-11-01', artworkCount: 0 },
    ];
    expect(groupEvents(past, '2026-11-14')).toEqual([{ status: 'past', events: [past[1], past[0]] }]);
  });
});
