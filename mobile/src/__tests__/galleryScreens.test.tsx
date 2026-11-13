import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import type { Gallery } from '../galleries';
import { GalleryMapScreen, sortGalleries } from '../screens/GalleryMapScreen';
import { GalleryScreen, groupEvents } from '../screens/GalleryScreen';

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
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

describe('GalleryMapScreen', () => {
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
