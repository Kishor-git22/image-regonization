import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';

import type { Gallery, GalleryEvent } from '../galleries';
import { GalleryScreen } from '../screens/GalleryScreen';
import { UploadScreen } from '../screens/UploadScreen';
import { uploadArtworks } from '../uploads';

jest.mock('../uploads', () => ({ ...jest.requireActual('../uploads'), uploadArtworks: jest.fn() }));
const mockPicked = { result: { canceled: true, assets: [] } as unknown };
jest.mock('expo-image-picker', () => ({ launchImageLibraryAsync: jest.fn(async () => mockPicked.result) }));

const { UploadError } = jest.requireActual('../uploads');
const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const gallery: Gallery = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.08, longitude: 80.27, hasEvents: true };
const event: GalleryEvent = { id: 7, name: 'Temple Lines', description: null, startsOn: '2026-11-13', endsOn: '2026-11-15', artworkCount: 0 };

function photos(count: number) {
  mockPicked.result = {
    canceled: false,
    assets: Array.from({ length: count }, (_, i) => ({ uri: `file:///p${i}.jpg`, width: 3000, height: 2000 })),
  };
}

beforeEach(() => {
  jest.clearAllMocks();
  mockPicked.result = { canceled: true, assets: [] };
});

describe('UploadScreen', () => {
  async function open(onDone = jest.fn()) {
    await render(<UploadScreen settings={settings} galleryName="Gallery ABC" event={event} onDone={onDone} onBack={jest.fn()} />);
  }

  async function fill(index: number) {
    await fireEvent.changeText(screen.getByLabelText(`Title for photo ${index}`), `Artwork ${index}`);
    await fireEvent.changeText(screen.getByLabelText(`Artist for photo ${index}`), 'R. Kumar');
    await fireEvent.changeText(screen.getByLabelText(`Medium for photo ${index}`), 'Oil on canvas');
  }

  function save() {
    return screen.getByRole('button', { name: 'Save' });
  }

  it('names the event the photos go to', async () => {
    await open();
    expect(screen.getByText(/To “Temple Lines”/)).toBeTruthy();
    expect(screen.getByText('Gallery ABC')).toBeTruthy();
  });

  it('keeps Save locked until every photo is complete and the rights are confirmed', async () => {
    photos(2);
    await open();
    expect(save().props.accessibilityState.disabled).toBe(true);
    await fireEvent.press(screen.getByText('Choose photos'));
    expect(await screen.findByTestId('draft-1')).toBeTruthy();
    expect(screen.getByText('2 of 2 still need Title, Artist and Medium.')).toBeTruthy();
    await fill(1);
    expect(screen.getByText('✓ Complete')).toBeTruthy();
    expect(screen.getByText('Needs Title, Artist, Medium')).toBeTruthy();
    await fill(2);
    expect(screen.getByText('Confirm the rights to save.')).toBeTruthy();
    expect(save().props.accessibilityState.disabled).toBe(true);
    await fireEvent.press(screen.getByRole('checkbox'));
    expect(screen.getByText('Ready to save 2.')).toBeTruthy();
    expect(save().props.accessibilityState.disabled).toBe(false);
  });

  it('uploads the batch to the chosen event', async () => {
    photos(1);
    jest.mocked(uploadArtworks).mockResolvedValue(1);
    const onDone = jest.fn();
    await open(onDone);
    await fireEvent.press(screen.getByText('Choose photos'));
    await screen.findByTestId('draft-0');
    await fill(1);
    await fireEvent.changeText(screen.getByLabelText('Price for photo 1'), '₹40,000');
    await fireEvent.press(screen.getByRole('checkbox'));
    await fireEvent.press(save());
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(1));
    const [, eventId, drafts, rights] = jest.mocked(uploadArtworks).mock.calls[0];
    expect(eventId).toBe(7);
    expect(rights).toBe(true);
    expect(drafts[0]).toEqual(expect.objectContaining({ uri: 'file:///p0.jpg', title: 'Artwork 1', price: '₹40,000' }));
  });

  it('never holds more than 10 photos', async () => {
    photos(12);
    await open();
    await fireEvent.press(screen.getByText('Choose photos'));
    expect(await screen.findByTestId('draft-9')).toBeTruthy();
    expect(screen.queryByTestId('draft-10')).toBeNull();
    expect(screen.queryByText(/Add more photos/)).toBeNull();
  });

  it('lets a photo be removed', async () => {
    photos(2);
    await open();
    await fireEvent.press(screen.getByText('Choose photos'));
    await screen.findByTestId('draft-1');
    await fireEvent.press(screen.getByLabelText('Remove photo 2'));
    expect(screen.queryByTestId('draft-1')).toBeNull();
    expect(screen.getByText('Add more photos (9 left)')).toBeTruthy();
  });

  it('shows why an upload failed', async () => {
    photos(1);
    jest.mocked(uploadArtworks).mockRejectedValueOnce(new UploadError('One of the photos is not a JPEG or PNG.'));
    jest.mocked(uploadArtworks).mockRejectedValueOnce(new Error('boom'));
    await open();
    await fireEvent.press(screen.getByText('Choose photos'));
    await screen.findByTestId('draft-0');
    await fill(1);
    await fireEvent.press(screen.getByRole('checkbox'));
    await fireEvent.press(save());
    expect(await screen.findByText('One of the photos is not a JPEG or PNG.')).toBeTruthy();
    await fireEvent.press(save());
    expect(await screen.findByText('Something went wrong. Nothing was saved; try again.')).toBeTruthy();
  });

  it('does nothing when the picker is cancelled', async () => {
    await open();
    await fireEvent.press(screen.getByText('Choose photos'));
    expect(screen.queryByTestId('draft-0')).toBeNull();
  });
});

describe('GalleryScreen with uploads', () => {
  const body = {
    events: [
      { id: 7, name: 'Temple Lines', description: null, starts_on: '2026-11-13', ends_on: '2026-11-15', artwork_count: 3 },
      { id: 8, name: 'Kolam and Form', description: null, starts_on: '2026-11-20', ends_on: '2026-11-22', artwork_count: 1 },
      { id: 1, name: 'Old Show', description: null, starts_on: '2026-10-02', ends_on: '2026-10-04', artwork_count: 0 },
    ],
  };

  beforeEach(() => {
    globalThis.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => body })) as unknown as typeof fetch;
  });

  it('offers Add artworks on current and upcoming events, not past ones', async () => {
    const onUpload = jest.fn();
    await render(<GalleryScreen settings={settings} gallery={gallery} onBack={jest.fn()} onUpload={onUpload} today="2026-11-14" />);
    expect(await screen.findByText('3 artworks')).toBeTruthy();
    expect(screen.getByText('1 artwork')).toBeTruthy();
    expect(screen.getAllByText('Add artworks')).toHaveLength(2);
    await fireEvent.press(screen.getAllByText('Add artworks')[1]);
    expect(onUpload).toHaveBeenCalledWith(expect.objectContaining({ id: 8 }));
  });

  it('is read-only without an upload handler', async () => {
    await render(<GalleryScreen settings={settings} gallery={gallery} onBack={jest.fn()} today="2026-11-14" />);
    await screen.findByText('Temple Lines');
    expect(screen.queryByText('Add artworks')).toBeNull();
  });
});
