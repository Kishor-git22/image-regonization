import { fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Linking } from 'react-native';

import type { ScanResult } from '../api';
import { CameraScreen } from '../screens/CameraScreen';
import { QueueBanner } from '../screens/QueueBanner';
import { ResultScreen } from '../screens/ResultScreen';
import { SettingsScreen } from '../screens/SettingsScreen';

const mockPermission = { current: { granted: true } as { granted: boolean } | null };
const mockRequest = jest.fn();
const mockTakePicture = jest.fn();

jest.mock('expo-camera', () => {
  const { forwardRef, useImperativeHandle } = jest.requireActual('react');
  const { View } = jest.requireActual('react-native');
  return {
    useCameraPermissions: () => [mockPermission.current, mockRequest],
    CameraView: forwardRef((props: object, ref: unknown) => {
      useImperativeHandle(ref, () => ({ takePictureAsync: mockTakePicture }));
      return <View testID="camera" {...props} />;
    }),
  };
});

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };
const artwork = {
  id: 'met:1',
  title: 'Wheat Field with Cypresses',
  date: '1889',
  medium: 'Oil on canvas',
  imageUrl: '/v1/artworks/met:1/image',
  source: 'The Metropolitan Museum of Art',
  sourceUrl: 'https://www.metmuseum.org/x',
  creditLine: 'Purchase, 1993',
};

beforeEach(() => {
  jest.clearAllMocks();
  mockPermission.current = { granted: true };
});

describe('SettingsScreen', () => {
  it('saves valid settings', async () => {
    const onSave = jest.fn(async () => undefined);
    await render(<SettingsScreen initial={null} onSave={onSave} />);
    await fireEvent.changeText(screen.getByLabelText('API address'), 'http://192.168.1.20:8000');
    await fireEvent.changeText(screen.getByLabelText('API key'), settings.apiKey);
    await fireEvent.press(screen.getByText('Save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(settings));
  });

  it('shows what is wrong and does not save', async () => {
    const onSave = jest.fn();
    await render(<SettingsScreen initial={null} onSave={onSave} />);
    await fireEvent.changeText(screen.getByLabelText('API address'), 'http://host:8000');
    await fireEvent.changeText(screen.getByLabelText('API key'), 'short');
    await fireEvent.press(screen.getByText('Save'));
    expect(screen.getByRole('alert')).toHaveTextContent(/at least 32/);
    expect(onSave).not.toHaveBeenCalled();
  });

  it('says so when the phone cannot store the settings', async () => {
    await render(<SettingsScreen initial={settings} onSave={jest.fn(async () => Promise.reject(new Error('x')))} />);
    await fireEvent.press(screen.getByText('Save'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not save/);
  });
});

describe('CameraScreen', () => {
  it('asks for camera access first', async () => {
    mockPermission.current = { granted: false };
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByText('Allow camera'));
    expect(mockRequest).toHaveBeenCalled();
  });

  it('shows nothing while the permission is still being read', async () => {
    mockPermission.current = null;
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(screen.queryByText('Scan')).toBeNull();
  });

  it('takes a photo and hands it on', async () => {
    mockTakePicture.mockResolvedValue({ uri: 'file:///p.jpg', width: 4032, height: 3024 });
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByLabelText('Scan'));
    await waitFor(() => expect(onCapture).toHaveBeenCalledWith({ uri: 'file:///p.jpg', width: 4032, height: 3024 }, null));
    expect(mockTakePicture).toHaveBeenCalledWith({ quality: 0.8, shutterSound: false });
  });

  it('shows the framing guide and crops the photo to it once the preview is measured', async () => {
    mockTakePicture.mockResolvedValue({ uri: 'file:///p.jpg', width: 3024, height: 4032 });
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    expect(screen.queryByText('Fit the tall artwork inside the frame')).toBeNull();
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(screen.getByText('Fit the tall artwork inside the frame')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    // Portrait frame in a 400x800 preview: 360x480 at (20, 160), mapped back onto the photo.
    await waitFor(() =>
      expect(onCapture).toHaveBeenCalledWith(
        { uri: 'file:///p.jpg', width: 3024, height: 4032 },
        { originX: 605, originY: 806, width: 1814, height: 2420 },
      ),
    );
  });

  it('switches to a wide frame for a landscape artwork', async () => {
    mockTakePicture.mockResolvedValue({ uri: 'file:///p.jpg', width: 3024, height: 4032 });
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(screen.getByRole('radio', { name: 'Portrait' })).toBeSelected();
    await fireEvent.press(screen.getByRole('radio', { name: 'Landscape' }));
    expect(screen.getByRole('radio', { name: 'Landscape' })).toBeSelected();
    expect(screen.getByText('Fit the wide artwork inside the frame')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    // Landscape frame in a 400x800 preview: 360x270 at (20, 265).
    await waitFor(() =>
      expect(onCapture).toHaveBeenCalledWith(
        { uri: 'file:///p.jpg', width: 3024, height: 4032 },
        { originX: 605, originY: 1336, width: 1814, height: 1360 },
      ),
    );
  });

  it('explains a failed photo', async () => {
    mockTakePicture.mockRejectedValue(new Error('camera busy'));
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not be taken/);
  });

  it('shows progress while scanning, with the shutter disabled', async () => {
    await render(<CameraScreen busy="Sending to ArtLens…" error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(screen.getByText('Sending to ArtLens…')).toBeTruthy();
    expect(screen.getByLabelText('Scan')).toBeDisabled();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows the last error, and has a light and settings', async () => {
    const onSettings = jest.fn();
    await render(<CameraScreen busy={null} error="No connection" onCapture={jest.fn()} onSettings={onSettings} />);
    expect(screen.getByRole('alert')).toHaveTextContent(/No connection/);
    await fireEvent.press(screen.getByLabelText('Light on'));
    expect(screen.getByLabelText('Light off')).toBeSelected();
    await fireEvent.press(screen.getByLabelText('Settings'));
    expect(onSettings).toHaveBeenCalled();
  });

  it('shows a banner inside the camera view', async () => {
    const { Text } = jest.requireActual('react-native');
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} banner={<Text>2 waiting</Text>} />);
    expect(screen.getByText('2 waiting')).toBeTruthy();
  });
});

describe('ResultScreen', () => {
  async function show(result: ScanResult, onDone = jest.fn()) {
    await render(<ResultScreen result={result} settings={settings} onDone={onDone} />);
    return onDone;
  }

  it('shows a match with the original, artist, credit and the other records', async () => {
    jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
    await show({
      status: 'match',
      artwork,
      artist: { name: 'Vincent van Gogh', life: '1853–1890' },
      duplicates: [{ artwork: { ...artwork, id: 'aic:1', source: 'Art Institute of Chicago' }, artist: null }],
    });
    expect(screen.getByText('Wheat Field with Cypresses')).toBeTruthy();
    expect(screen.getByText('Vincent van Gogh (1853–1890)')).toBeTruthy();
    expect(screen.getByText(/Purchase, 1993/)).toBeTruthy();
    expect(screen.getByText(/Also held as: .*Art Institute of Chicago/)).toBeTruthy();
    await fireEvent.press(screen.getByText('View at the museum'));
    expect(Linking.openURL).toHaveBeenCalledWith('https://www.metmuseum.org/x');
  });

  it('offers candidates when it is not sure', async () => {
    await show({
      status: 'candidates',
      candidates: [
        { artwork, artist: { name: 'Van Gogh', life: null } },
        { artwork: { ...artwork, id: 'met:2', title: 'Irises', sourceUrl: null, date: null, medium: null, creditLine: null }, artist: null },
      ],
    });
    expect(screen.getByText('Not sure. Is it one of these?')).toBeTruthy();
    expect(screen.getByText('Irises')).toBeTruthy();
    expect(screen.getByText('Van Gogh')).toBeTruthy();
  });

  it('says plainly when there is no match, and goes back', async () => {
    const onDone = await show({ status: 'no_match' });
    expect(screen.getByText('No match')).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    expect(onDone).toHaveBeenCalled();
  });
});

describe('QueueBanner', () => {
  it('shows nothing when nothing is waiting', async () => {
    await render(<QueueBanner waiting={0} ready={[]} onOpen={jest.fn()} />);
    expect(screen.toJSON()).toBeNull();
  });

  it('counts waiting scans and opens finished ones', async () => {
    const onOpen = jest.fn();
    const match = { status: 'match' as const, artwork, artist: null, duplicates: [] };
    const ready = [
      { id: 'a', createdAt: 1, result: match },
      { id: 'b', createdAt: 2, result: { status: 'candidates' as const, candidates: [{ artwork, artist: null }] } },
      { id: 'c', createdAt: 3, result: { status: 'no_match' as const } },
    ];
    await render(<QueueBanner waiting={2} ready={ready} onOpen={onOpen} />);
    expect(screen.getByText('2 scans are waiting for signal')).toBeTruthy();
    expect(screen.getByText('Ready: Not sure: tap to choose')).toBeTruthy();
    expect(screen.getByText('Ready: No match')).toBeTruthy();
    await fireEvent.press(screen.getByText('Ready: Wheat Field with Cypresses'));
    expect(onOpen).toHaveBeenCalledWith('a', match);
  });

  it('says one scan in the singular', async () => {
    await render(<QueueBanner waiting={1} ready={[]} onOpen={jest.fn()} />);
    expect(screen.getByText('1 scan is waiting for signal')).toBeTruthy();
  });
});

describe('ResultScreen images', () => {
  it('shows the small image first, and the original after "View full size"', async () => {
    await render(<ResultScreen result={{ status: 'match', artwork, artist: null, duplicates: [] }} settings={settings} onDone={jest.fn()} />);
    const image = () => screen.getByLabelText('Wheat Field with Cypresses');
    expect(image().props.source.uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image?w=600');
    await fireEvent.press(screen.getByText('View full size'));
    expect(image().props.source.uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image');
    expect(screen.queryByText('View full size')).toBeNull();
  });
});
