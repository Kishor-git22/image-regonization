import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { AccessibilityInfo, Image, Linking, Platform, StyleSheet } from 'react-native';

import type { ScanResult } from '../api';
import { toPreview } from '../autoFrame/judge';
import type { StickyArtwork } from '../autoFrame/sticky';
import { GalleryError, fetchGalleries } from '../galleries';
import { frameFor } from '../frameModes';
import { cropForFrame } from '../photo';
import { CameraScreen, STICKY_UNTRACKED_MS, reportCameraError, widen } from '../screens/CameraScreen';
import { MAX_SHOWN, QueueBanner } from '../screens/QueueBanner';
import { LARGE_TEXT_SCALE, ResultScreen } from '../screens/ResultScreen';
import { SettingsScreen } from '../screens/SettingsScreen';

const mockRequest = jest.fn(async () => true);
const mockCamera = {
  hasPermission: true,
  device: { id: 'back' } as object | undefined,
  capture: jest.fn(),
  deviceArgs: [] as unknown[],
  started: false,
  props: null as null | { outputs: unknown[]; torchMode: string; zoom?: number },
};
const mockAuto = {
  output: { kind: 'frames' },
  state: 'searching' as 'searching' | 'adjusting' | 'perfect',
  detection: null as null | { x: number; y: number; width: number; height: number; score: number },
  frameSize: null as null | { width: number; height: number },
  missing: false,
  rescale: jest.fn(),
  receive: jest.fn(),
};
const mockPhotoOutput = { kind: 'photos', capturePhotoToFile: (...args: unknown[]) => mockCamera.capture(...args) };

jest.mock('react-native-vision-camera', () => {
  const { View } = jest.requireActual('react-native');
  return {
    useCameraPermission: () => ({ hasPermission: mockCamera.hasPermission, canRequestPermission: true, requestPermission: mockRequest, status: 'x' }),
    VisionCamera: { createDeviceFactory: async () => ({ cameraDevices: [] }) },
    useCameraDevice: (...args: unknown[]) => {
      mockCamera.deviceArgs = args;
      return mockCamera.device;
    },
    usePhotoOutput: () => mockPhotoOutput,
    Camera: (props: { outputs: unknown[]; torchMode: string; zoom?: number; onStarted?: () => void }) => {
      mockCamera.props = props;
      // The camera starts as soon as it is shown (once).
      if (!mockCamera.started) {
        mockCamera.started = true;
        const { onStarted } = props;
        setTimeout(() => onStarted?.(), 0);
      }
      return <View testID="camera" />;
    },
  };
});
// Settings asks for the galleries to see whether the app is connected.
jest.mock('../galleries', () => ({ ...jest.requireActual('../galleries'), fetchGalleries: jest.fn(async () => []) }));
jest.mock('../autoFrame/useAutoFrame', () => ({ useAutoFrame: () => mockAuto }));

/** The photo the camera "takes": a file path, whose size is read from the file. */
function photoOf(width: number, height: number) {
  mockCamera.capture.mockResolvedValue({ filePath: '/tmp/p.jpg' });
  (jest.spyOn(Image, 'getSize') as unknown as jest.Mock).mockResolvedValue({ width, height });
}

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
  mockCamera.hasPermission = true;
  mockCamera.device = { id: 'back', hasTorch: true, minZoom: 1, maxZoom: 10 };
  mockCamera.props = null;
  mockCamera.started = false;
  mockAuto.state = 'searching';
  mockAuto.detection = null;
  mockAuto.frameSize = null;
  mockAuto.missing = false;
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

  it('in a release build, refuses an http address and does not save', async () => {
    const g = globalThis as unknown as { __DEV__: boolean };
    g.__DEV__ = false;
    try {
      const onSave = jest.fn();
      await render(<SettingsScreen initial={null} onSave={onSave} />);
      expect(screen.getByLabelText('API address').props.placeholder).toMatch(/^https:\/\//);
      await fireEvent.changeText(screen.getByLabelText('API address'), 'http://192.168.1.20:8000');
      await fireEvent.changeText(screen.getByLabelText('API key'), settings.apiKey);
      await fireEvent.press(screen.getByText('Save'));
      expect(screen.getByRole('alert')).toHaveTextContent(/must start with https:\/\//);
      expect(onSave).not.toHaveBeenCalled();
    } finally {
      g.__DEV__ = true;
    }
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
    await fireEvent.press(screen.getByLabelText('Advanced'));
    await fireEvent.press(screen.getByText('Save'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not save/);
  });

  it('tells a visitor it is connected and keeps the server behind Advanced, with the saved values', async () => {
    const onBack = jest.fn();
    await render(<SettingsScreen initial={settings} onSave={jest.fn()} onBack={onBack} />);
    expect(screen.getByRole('header', { name: 'Settings' })).toBeTruthy();
    expect(await screen.findByText('Connected to ArtLens.')).toBeTruthy();
    expect(fetchGalleries).toHaveBeenCalledWith(settings);
    expect(screen.getByText('Photos you sent')).toBeTruthy();
    expect(screen.queryByText(/Mac|your network/)).toBeNull();
    expect(screen.queryByLabelText('API address')).toBeNull();
    expect(screen.queryByText('Save')).toBeNull();
    expect(screen.getByLabelText('Advanced')).not.toBeExpanded();
    await fireEvent.press(screen.getByLabelText('Advanced'));
    expect(screen.getByLabelText('Advanced')).toBeExpanded();
    expect(screen.getByLabelText('API address').props.value).toBe(settings.apiUrl);
    expect(screen.getByLabelText('API key').props.value).toBe(settings.apiKey);
    // Closing it keeps what was typed.
    await fireEvent.changeText(screen.getByLabelText('API address'), 'http://other:8000');
    await fireEvent.press(screen.getByLabelText('Advanced'));
    expect(screen.queryByLabelText('API address')).toBeNull();
    await fireEvent.press(screen.getByLabelText('Advanced'));
    expect(screen.getByLabelText('API address').props.value).toBe('http://other:8000');
    await fireEvent.press(screen.getByLabelText('Back to the camera'));
    expect(onBack).toHaveBeenCalled();
  });

  it('before it is set up, shows the fields at once, asks no server and has no back arrow', async () => {
    await render(<SettingsScreen initial={null} onSave={jest.fn()} />);
    expect(screen.getByText(/Not connected yet/)).toBeTruthy();
    expect(screen.getByLabelText('API address')).toBeTruthy();
    expect(screen.queryByLabelText('Back to the camera')).toBeNull();
    expect(fetchGalleries).not.toHaveBeenCalled();
  });

  it('without a connection says so in plain words and keeps the saved server behind Advanced', async () => {
    let refuse = () => {};
    jest.mocked(fetchGalleries).mockReturnValueOnce(new Promise((_, reject) => (refuse = () => reject(new GalleryError('The API key was refused. Check it in Settings.')))));
    await render(<SettingsScreen initial={settings} onSave={jest.fn()} />);
    expect(screen.getByText('Checking the connection…')).toBeTruthy();
    await act(async () => refuse());
    expect(await screen.findByText(/^Could not connect to ArtLens\. .*under Advanced\.$/)).toBeTruthy();
    expect(screen.queryByLabelText('API address')).toBeNull();
    await fireEvent.press(screen.getByLabelText('Advanced'));
    expect(screen.getByLabelText('API address').props.value).toBe(settings.apiUrl);
    expect(screen.getByLabelText('API key').props.value).toBe(settings.apiKey);
  });

  it('tries again, and tells VoiceOver how it went', async () => {
    const announce = jest.spyOn(AccessibilityInfo, 'announceForAccessibility');
    jest.mocked(fetchGalleries).mockRejectedValueOnce(new GalleryError('no signal'));
    await render(<SettingsScreen initial={settings} onSave={jest.fn()} />);
    await fireEvent.press(await screen.findByText('Try again'));
    expect((await screen.findByText('Connected to ArtLens.')).props.accessibilityLiveRegion).toBe('polite');
    expect(screen.queryByText('Try again')).toBeNull();
    expect(announce.mock.calls.map(([text]) => text)).toEqual([expect.stringMatching(/^Could not connect/), 'Connected to ArtLens.']);
    announce.mockRestore();
  });

  it('follows a key renewed while the page is open: ignores the old answer and never saves the old key', async () => {
    let refuse = () => {};
    jest.mocked(fetchGalleries).mockReturnValueOnce(new Promise((_, reject) => (refuse = () => reject(new GalleryError('refused')))));
    const onSave = jest.fn(async () => undefined);
    const page = await render(<SettingsScreen initial={settings} onSave={onSave} />);
    const renewed = { ...settings, apiKey: `${settings.apiKey}-new` };
    await page.rerender(<SettingsScreen initial={renewed} onSave={onSave} />);
    expect(await screen.findByText('Connected to ArtLens.')).toBeTruthy();
    await act(async () => refuse());
    expect(screen.getByText('Connected to ArtLens.')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Advanced'));
    await fireEvent.press(screen.getByText('Save'));
    expect(onSave).toHaveBeenCalledWith(renewed);
  });
});

describe('CameraScreen', () => {
  it('asks for camera access first', async () => {
    mockCamera.hasPermission = false;
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByText('Allow camera'));
    expect(mockRequest).toHaveBeenCalled();
  });

  it('opens the galleries from the top bar', async () => {
    const onGalleries = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} onGalleries={onGalleries} />);
    await fireEvent.press(screen.getByLabelText('Galleries'));
    expect(onGalleries).toHaveBeenCalled();
  });

  it('has no Gallery button when nothing handles it', async () => {
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(screen.queryByLabelText('Galleries')).toBeNull();
  });

  it('explains when the phone has no back camera', async () => {
    mockCamera.device = undefined;
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(await screen.findByText('No camera found')).toBeTruthy();
    expect(screen.queryByLabelText('Scan')).toBeNull();
  });

  it('takes a photo and hands it on', async () => {
    photoOf(4032, 3024);
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByLabelText('Scan'));
    await waitFor(() => expect(onCapture).toHaveBeenCalledWith({ uri: 'file:///tmp/p.jpg', width: 4032, height: 3024 }, null, false));
    expect(Image.getSize).toHaveBeenCalledWith('file:///tmp/p.jpg');
  });

  it('shows the framing guide and crops the photo to it once the preview is measured', async () => {
    photoOf(3024, 4032);
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    expect(screen.queryByText('Fit the tall artwork inside the frame')).toBeNull();
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(screen.getByText('Fit the tall artwork inside the frame')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    // Portrait frame in a 400x800 preview: 360x480 at (20, 160), mapped back onto the photo.
    await waitFor(() =>
      expect(onCapture).toHaveBeenCalledWith(
        { uri: 'file:///tmp/p.jpg', width: 3024, height: 4032 },
        { originX: 605, originY: 806, width: 1814, height: 2420 },
        false,
      ),
    );
  });

  it('switches to a wide frame for a landscape artwork', async () => {
    photoOf(3024, 4032);
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(screen.getByRole('radio', { name: 'Portrait' })).toBeChecked();
    await fireEvent.press(screen.getByRole('radio', { name: 'Landscape' }));
    expect(screen.getByRole('radio', { name: 'Landscape' })).toBeChecked();
    expect(screen.getByText('Fit the wide artwork inside the frame')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    // Landscape frame in a 400x800 preview: 360x270 at (20, 265).
    await waitFor(() =>
      expect(onCapture).toHaveBeenCalledWith(
        { uri: 'file:///tmp/p.jpg', width: 3024, height: 4032 },
        { originX: 605, originY: 1336, width: 1814, height: 1360 },
        false,
      ),
    );
  });

  it('explains a failed photo', async () => {
    mockCamera.capture.mockRejectedValue(new Error('camera busy'));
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

  it('sets no torch and shows no light button on a camera without a flash', async () => {
    // A torch setting, even 'off', throws "No flash unit" on such a camera.
    mockCamera.device = { id: 'back', hasTorch: false };
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(mockCamera.props?.torchMode).toBeUndefined();
    expect(screen.queryByLabelText('Light on')).toBeNull();
  });

  it('shows the zoom level and pinches to zoom in Manual', async () => {
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('1.0×');
    // The zoom reaches the camera once it has started.
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(1));
    const area = screen.getByTestId('pinch-area');
    const touches = (gap: number) => ({
      touches: [
        { pageX: 100, pageY: 100 },
        { pageX: 100 + gap, pageY: 100 },
      ],
    });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(100) });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(250) });
    await waitFor(() => expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.5×'));
    expect(mockCamera.props?.zoom).toBe(2.5);
  });

  it('in Auto, zooms in by itself on a small, far-away artwork', async () => {
    mockAuto.state = 'adjusting';
    // A real camera frame size: the detection is a share of it, never pixels.
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    // Fills 20%: one decision doubles the zoom (gliding in small steps), then it looks again before going further.
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(2), { timeout: 3000 });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×');
  });

  it('in Auto, does not keep zooming on readings taken before the zoom landed', async () => {
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 1000, height: 1000 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    const view = await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    // A lagging reading mid-glide (still small) must not push the zoom past this decision's 2×.
    mockAuto.detection = { x: 0.38, y: 0.38, width: 0.24, height: 0.24, score: 1 };
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(2), { timeout: 3000 });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×');
  });

  it('in Auto, moves the remembered artwork with every zoom step, so the frame follows the zoom at once', async () => {
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(2), { timeout: 3000 });
    // Every glide step told the frame how much the picture grew; together they add up to the whole zoom (2×).
    const factors = mockAuto.rescale.mock.calls.map((call: number[]) => call[0]);
    expect(factors.length).toBeGreaterThan(1);
    expect(factors.reduce((a: number, b: number) => a * b, 1)).toBeCloseTo(2);
  });

  it('in Auto, zooms back out when the camera comes close and the artwork overflows the picture', async () => {
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    const view = await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    await waitFor(() => expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×'), { timeout: 3000 });
    // Walking up to it: no four sides fit in the picture any more, so nothing is found for a moment.
    mockAuto.missing = true;
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await waitFor(() => expect(screen.getByTestId('zoom-level')).toHaveTextContent('1.0×'), { timeout: 8000 });
  }, 15_000);

  it('in Hands-free, zooms out to 0.5× on a multi-lens phone when the artwork is held right up to the camera', async () => {
    mockCamera.device = { id: 'back', hasTorch: true, minZoom: 1, maxZoom: 30, zoomLensSwitchFactors: [2, 6] };
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 480, height: 640 };
    const view = await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Hands-free' }));
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('1.0×');
    // So close that no four sides fit in the picture.
    mockAuto.missing = true;
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    // Glides down until it lands on the ultra-wide: zoom 1 in the camera's own units.
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(1), { timeout: 8000 });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('0.5×');
  }, 15_000);

  it('does not loop in and out on an artwork held close: after an overflow it stays below that zoom', async () => {
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    const view = await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(2), { timeout: 3000 });
    // Too close at 2×: nothing found, so it steps out.
    mockAuto.missing = true;
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await waitFor(() => expect(mockCamera.props?.zoom).toBeLessThan(1.5), { timeout: 3000 });
    // Found again, looking small: it may zoom in, but only to 80% of the 2× it overflowed at.
    mockAuto.missing = false;
    mockAuto.detection = { x: 0.41, y: 0.41, width: 0.18, height: 0.18, score: 1 };
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    for (let n = 0; n < 4; n += 1) {
      mockAuto.detection = { ...mockAuto.detection, x: 0.41 + n * 0.001 };
      await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    expect(mockCamera.props?.zoom).toBeLessThanOrEqual(1.6 + 1e-9);
  }, 15_000);

  it('in Auto, goes back to 1× when the artwork is lost', async () => {
    mockAuto.state = 'adjusting';
    mockAuto.frameSize = { width: 1000, height: 1000 };
    mockAuto.detection = { x: 0.4, y: 0.4, width: 0.2, height: 0.2, score: 1 };
    const view = await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    await waitFor(() => expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×'), { timeout: 3000 });
    mockAuto.state = 'searching';
    mockAuto.detection = null;
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await waitFor(() => expect(screen.getByTestId('zoom-level')).toHaveTextContent('1.0×'), { timeout: 3000 });
  });

  it('sets no zoom until the camera has started (Android refuses one before that)', async () => {
    mockCamera.started = true; // this camera never reports that it started
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(mockCamera.props?.zoom).toBeUndefined();
    await act(async () => (mockCamera.props as unknown as { onStarted: () => void }).onStarted());
    expect(mockCamera.props?.zoom).toBe(1);
  });

  it("drops Android's harmless zoom cancellations, and still reports any other camera error", () => {
    const spy = jest.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      reportCameraError(new Error('androidx.camera.core.CameraControl$OperationCanceledException: Camera is not active.'));
      reportCameraError(new Error('androidx.camera.core.CameraControl$OperationCanceledException: Cancelled due to another zoom value being set.'));
      expect(spy).not.toHaveBeenCalled();
      // Other cancellations, such as the torch, are still reported.
      const torch = new Error('androidx.camera.core.CameraControl$OperationCanceledException: Torch could not be turned on.');
      reportCameraError(torch);
      expect(spy).toHaveBeenCalledWith(torch);
      const other = new Error('Camera device was disconnected');
      reportCameraError(other);
      expect(spy).toHaveBeenCalledWith(other);
    } finally {
      spy.mockRestore();
    }
  });

  it('hands camera errors to that filter', async () => {
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect((mockCamera.props as unknown as { onError: unknown }).onError).toBe(reportCameraError);
  });

  it('asks for the multi-lens back camera, so the visitor can zoom out to 0.5×', async () => {
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(mockCamera.deviceArgs).toEqual(['back', { physicalDevices: ['ultra-wide-angle', 'wide-angle', 'telephoto'] }]);
  });

  it('shows 0.5× on the ultra-wide of a multi-lens phone, in the camera’s own zoom units', async () => {
    mockCamera.device = { id: 'back', hasTorch: true, minZoom: 1, maxZoom: 30, zoomLensSwitchFactors: [2, 6] };
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('1.0×');
    await waitFor(() => expect(mockCamera.props?.zoom).toBe(2));
    const area = screen.getByTestId('pinch-area');
    const touches = (gap: number) => ({
      touches: [
        { pageX: 100, pageY: 100 },
        { pageX: 100 + gap, pageY: 100 },
      ],
    });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(200) });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(50) });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('0.5×');
    expect(mockCamera.props?.zoom).toBe(1);
  });

  it('starts a new pinch after a finger lifts, without a jump', async () => {
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    const area = screen.getByTestId('pinch-area');
    const touches = (gap: number) => ({
      touches: [
        { pageX: 100, pageY: 100 },
        { pageX: 100 + gap, pageY: 100 },
      ],
    });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(100) });
    await fireEvent(area, 'responderMove', { nativeEvent: touches(200) });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×');
    await fireEvent(area, 'responderMove', { nativeEvent: { touches: [{ pageX: 100, pageY: 100 }] } });
    // The fingers come back much closer together: that is the new starting point, not a pinch out.
    await fireEvent(area, 'responderMove', { nativeEvent: touches(50) });
    expect(screen.getByTestId('zoom-level')).toHaveTextContent('2.0×');
  });

  it('shows the last error, and has a light and settings', async () => {
    const onSettings = jest.fn();
    await render(<CameraScreen busy={null} error="No connection" onCapture={jest.fn()} onSettings={onSettings} />);
    expect(screen.getByRole('alert')).toHaveTextContent(/No connection/);
    expect(mockCamera.props?.torchMode).toBe('off');
    await fireEvent.press(screen.getByLabelText('Light on'));
    expect(screen.getByLabelText('Light off')).toBeSelected();
    expect(mockCamera.props?.torchMode).toBe('on');
    await fireEvent.press(screen.getByLabelText('Settings'));
    expect(onSettings).toHaveBeenCalled();
  });

  it('in Auto, analyses live frames, fits the frame to the artwork and says when it is perfect', async () => {
    photoOf(3024, 4032);
    const onCapture = jest.fn();
    const view = await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(mockCamera.props?.outputs).toEqual([mockPhotoOutput]); // no live analysis outside Auto
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    expect(mockCamera.props?.outputs).toEqual([mockPhotoOutput, mockAuto.output]);
    expect(screen.getByText('Point at the artwork to fit the frame')).toBeTruthy();

    // The detector found the artwork and it has been steady: frame fits it, and it is perfect.
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };
    mockAuto.state = 'perfect';
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    expect(screen.getByText(/The frame is perfect/)).toBeTruthy();
    // The frame glides (about 0.25 s) to the found artwork: 480x640 shown in 400x800, with padding.
    await waitFor(() => expect(screen.getByTestId('frame').props.style).toMatchObject({ left: 13, top: 150 }));

    await fireEvent.press(screen.getByLabelText('Scan'));
    await waitFor(() => expect(onCapture).toHaveBeenCalled());
    // Cropped to the found artwork, not the default portrait frame.
    const viewSize = { width: 400, height: 800 };
    const photo = { uri: 'file:///tmp/p.jpg', width: 3024, height: 4032 };
    const expected = cropForFrame(photo, viewSize, toPreview(mockAuto.detection, mockAuto.frameSize, viewSize));
    expect(onCapture).toHaveBeenCalledWith(photo, expected, false);
    expect(expected).not.toEqual(cropForFrame(photo, viewSize, frameFor(viewSize, 'portrait')));
  });

  it('in Auto, sends a wider area when the frame is not sure yet, so the matcher can find the artwork itself', async () => {
    photoOf(3024, 4032);
    const onCapture = jest.fn();
    const view = await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.3, y: 0.3, width: 0.5, height: 0.5, score: 0.6 };
    mockAuto.state = 'adjusting';
    await view.rerender(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent.press(screen.getByLabelText('Scan'));
    await waitFor(() => expect(onCapture).toHaveBeenCalled());
    const viewSize = { width: 400, height: 800 };
    const photo = { uri: 'file:///tmp/p.jpg', width: 3024, height: 4032 };
    const tight = toPreview(mockAuto.detection, mockAuto.frameSize, viewSize);
    expect(onCapture).toHaveBeenCalledWith(photo, cropForFrame(photo, viewSize, widen(tight, viewSize)), false);
  });

  it('widens a frame on every side but never past the camera view', () => {
    const viewSize = { width: 400, height: 800 };
    expect(widen({ x: 100, y: 200, width: 200, height: 200 }, viewSize)).toEqual({ x: 30, y: 130, width: 340, height: 340 });
    expect(widen({ x: 10, y: 10, width: 380, height: 780 }, viewSize)).toEqual({ x: 0, y: 0, width: 400, height: 800 });
  });

  it('in Hands-free, takes the photo by itself once the shot has been perfect for a moment', async () => {
    jest.useFakeTimers();
    photoOf(3024, 4032);
    mockAuto.state = 'perfect';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    await fireEvent.press(screen.getByRole('radio', { name: 'Hands-free' }));
    expect(screen.getByTestId('capture-ring')).toBeTruthy();
    expect(screen.getByText(/The frame is perfect — hold still/)).toBeTruthy();
    await act(async () => jest.advanceTimersByTime(1000));
    jest.useRealTimers();
    await waitFor(() => expect(onCapture).toHaveBeenCalledTimes(1));
  });

  it('in Hands-free, marks its own photo as automatic and a tap as not', async () => {
    jest.useFakeTimers();
    photoOf(3024, 4032);
    mockAuto.state = 'perfect';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    await fireEvent.press(screen.getByRole('radio', { name: 'Hands-free' }));
    await act(async () => jest.advanceTimersByTime(1000));
    jest.useRealTimers();
    await waitFor(() => expect(onCapture).toHaveBeenCalledTimes(1));
    expect(onCapture.mock.calls[0][2]).toBe(true);
    await fireEvent.press(screen.getByLabelText('Scan'));
    await waitFor(() => expect(onCapture).toHaveBeenCalledTimes(2));
    expect(onCapture.mock.calls[1][2]).toBe(false);
  });

  it.each([
    [false, 'Hands-free: waiting for the next artwork…'],
    [true, 'Same artwork — point at the next one'],
  ])('in Hands-free after a scan (same artwork %s), says it is waiting instead of asking for a tap', async (sameArtwork, hint) => {
    mockAuto.state = 'perfect';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };
    await render(
      <CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} mode="hands-free" onModeChange={jest.fn()} waitForNewArtwork sameArtwork={sameArtwork} />,
    );
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    expect(screen.getByText(new RegExp(hint))).toBeTruthy();
    expect(screen.queryByText(/please scan/)).toBeNull();
    expect(screen.queryByTestId('capture-ring')).toBeNull();
  });

  it('in Auto, waits for a tap even when the shot is perfect', async () => {
    jest.useFakeTimers();
    photoOf(3024, 4032);
    mockAuto.state = 'perfect';
    mockAuto.frameSize = { width: 480, height: 640 };
    mockAuto.detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    expect(screen.queryByTestId('capture-ring')).toBeNull();
    expect(screen.getByText(/The frame is perfect, please scan/)).toBeTruthy();
    await act(async () => jest.advanceTimersByTime(3000));
    jest.useRealTimers();
    expect(onCapture).not.toHaveBeenCalled();
  });

  it('does not take photos by itself outside Auto', async () => {
    jest.useFakeTimers();
    mockAuto.state = 'perfect';
    const onCapture = jest.fn();
    await render(<CameraScreen busy={null} error={null} onCapture={onCapture} onSettings={jest.fn()} />);
    await act(async () => jest.advanceTimersByTime(3000));
    jest.useRealTimers();
    expect(onCapture).not.toHaveBeenCalled();
    expect(screen.queryByTestId('capture-ring')).toBeNull();
  });

  it('in Auto, keeps adjusting while the artwork moves', async () => {
    mockAuto.state = 'adjusting';
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} />);
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } });
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    expect(screen.getByText(/Hold steady/)).toBeTruthy();
  });

  it('shows a banner inside the camera view', async () => {
    const { Text } = jest.requireActual('react-native');
    await render(<CameraScreen busy={null} error={null} onCapture={jest.fn()} onSettings={jest.fn()} banner={<Text>2 waiting</Text>} />);
    expect(screen.getByText('2 waiting')).toBeTruthy();
  });
});

describe('CameraScreen: Sticky Lens (#376)', () => {
  const sticky: StickyArtwork = { id: 'met:1', title: 'Wheat Field with Cypresses', artist: 'Vincent van Gogh' };
  const layout = { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 800 } } };
  type Extra = { sticky?: StickyArtwork | null; onDetails?: () => void; onStickyLost?: () => void; busy?: string | null };
  const camera = ({ busy = null, ...props }: Extra = {}) => (
    <CameraScreen busy={busy} error={null} onCapture={jest.fn()} onSettings={jest.fn()} sticky={sticky} {...props} />
  );
  const tagStyle = () => StyleSheet.flatten(screen.getByTestId('sticky-label').props.style) as { top?: number; bottom?: number };
  const onArtwork = { x: 0.1, y: 0.4, width: 0.8, height: 0.4, score: 1 };
  /** In Auto, with the artwork found, and then a match comes in. */
  async function labelledInAuto(extra: Extra = {}, detection = onArtwork) {
    mockAuto.state = 'perfect';
    mockAuto.frameSize = { width: 400, height: 800 };
    mockAuto.detection = detection;
    const view = await render(camera({ ...extra, sticky: null }));
    await fireEvent.press(screen.getByRole('radio', { name: 'Auto' }));
    await fireEvent(screen.getByTestId('camera-area'), 'layout', layout);
    await view.rerender(camera(extra));
    return view;
  }

  it('labels the matched artwork on the camera, and Details opens the full result', async () => {
    const onDetails = jest.fn();
    await render(camera({ onDetails }));
    await fireEvent(screen.getByTestId('camera-area'), 'layout', layout);
    expect(screen.getByText('Wheat Field with Cypresses')).toBeTruthy();
    expect(screen.getByText('Vincent van Gogh')).toBeTruthy();
    expect(screen.getByLabelText('Wheat Field with Cypresses, Vincent van Gogh')).toBeTruthy();
    await fireEvent.press(screen.getByRole('button', { name: 'Details about Wheat Field with Cypresses' }));
    expect(onDetails).toHaveBeenCalledTimes(1);
  });

  it('without an artist or a Details action, shows the title alone', async () => {
    await render(camera({ sticky: { ...sticky, artist: null } }));
    expect(screen.getByLabelText('Wheat Field with Cypresses')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Details/ })).toBeNull();
  });

  it('outside Auto nothing tracks, so the label sits at the bottom, above the scanning card when there is one', async () => {
    const view = await render(camera());
    expect(tagStyle().bottom).toBe(12);
    await view.rerender(camera({ busy: 'Sending to ArtLens…' }));
    expect(tagStyle().bottom).toBe(76);
  });

  it('outside Auto the label fades after a while, as nothing tells it the phone moved on', async () => {
    jest.useFakeTimers({ doNotFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'nextTick', 'setImmediate', 'queueMicrotask'] });
    try {
      const onStickyLost = jest.fn();
      await render(camera({ onStickyLost }));
      expect(screen.getByTestId('sticky-label')).toBeTruthy();
      await act(async () => {
        jest.advanceTimersByTime(STICKY_UNTRACKED_MS);
      });
      expect(screen.queryByTestId('sticky-label')).toBeNull();
      expect(onStickyLost).toHaveBeenCalledTimes(1);
    } finally {
      jest.useRealTimers();
    }
  });

  it('a new frame shape drops the label', async () => {
    const onStickyLost = jest.fn();
    await render(camera({ onStickyLost }));
    await fireEvent.press(screen.getByRole('radio', { name: 'Landscape' }));
    expect(screen.queryByTestId('sticky-label')).toBeNull();
    expect(onStickyLost).toHaveBeenCalledTimes(1);
  });

  it('in Auto, sits just above the artwork and follows it as the phone moves', async () => {
    const view = await labelledInAuto();
    const first = tagStyle().top!;
    expect(first).toBeLessThan(0.4 * 800);
    mockAuto.detection = { ...onArtwork, y: 0.45 };
    await view.rerender(camera());
    expect(tagStyle().top).toBeGreaterThan(first);
  });

  it('in Auto, goes below an artwork at the top of the view', async () => {
    await labelledInAuto({}, { ...onArtwork, y: 0 });
    expect(tagStyle().top).toBeGreaterThan(0.4 * 800);
  });

  it.each([
    ['leaves the frame', onArtwork, true],
    ['jumps to another view', { x: 0.6, y: 0.0, width: 0.3, height: 0.3, score: 1 }, false],
  ])('in Auto, drops the label once when the artwork %s', async (_case, after, missing) => {
    const onStickyLost = jest.fn();
    const view = await labelledInAuto({ onStickyLost });
    expect(screen.getByTestId('sticky-label')).toBeTruthy();
    mockAuto.detection = after;
    mockAuto.missing = missing;
    await view.rerender(camera({ onStickyLost }));
    await waitFor(() => expect(onStickyLost).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('sticky-label')).toBeNull();
  });

  it('in Auto, does not label an artwork already lost when the match arrives', async () => {
    const onStickyLost = jest.fn();
    mockAuto.missing = true;
    await labelledInAuto({ onStickyLost });
    expect(screen.queryByTestId('sticky-label')).toBeNull();
    await waitFor(() => expect(onStickyLost).toHaveBeenCalledTimes(1));
  });

  it('on iPhone, VoiceOver says the artwork once when its label appears', async () => {
    const announce = jest.spyOn(AccessibilityInfo, 'announceForAccessibility');
    const os = Platform.OS;
    Platform.OS = 'ios';
    try {
      const view = await render(camera());
      await view.rerender(camera());
      expect(announce).toHaveBeenCalledTimes(1);
      expect(announce).toHaveBeenCalledWith('Wheat Field with Cypresses, Vincent van Gogh');
    } finally {
      Platform.OS = os;
    }
  });

  it('shows no label without a match', async () => {
    await render(camera({ sticky: null }));
    expect(screen.queryByTestId('sticky-label')).toBeNull();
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

  it('shows a gallery artwork with its event, price, palette and skeleton', async () => {
    const upload = {
      ...artwork,
      id: 'gallery:abc',
      imageUrl: '/v1/artworks/gallery:abc/image',
      source: 'Gallery ABC',
      sourceUrl: null,
      creditLine: 'Gallery ABC',
      gallery: {
        event: { name: 'Temple Lines', gallery: 'Gallery ABC', city: 'Chennai', startsOn: '2026-11-13', endsOn: '2026-11-15' },
        price: '₹40,000',
        palette: [
          { hex: '#2850c8', share: 0.67 },
          { hex: '#dcdc1e', share: 0.33 },
        ],
        skeletonUrl: '/v1/artworks/gallery:abc/skeleton',
      },
    };
    await show({ status: 'match', artwork: upload, artist: { name: 'R. Kumar', life: null }, duplicates: [] });
    expect(screen.getByText('Temple Lines · Fri 13 – Sun 15 Nov 2026 · Chennai')).toBeTruthy();
    expect(screen.getByText('₹40,000')).toBeTruthy();
    expect(screen.queryByText('View at the museum')).toBeNull();
    expect(screen.getByLabelText('Colour palette: #2850c8 67%, #dcdc1e 33%')).toBeTruthy();
    expect(screen.getByText('#2850C8 · 67%')).toBeTruthy();
    expect(screen.getByTestId('swatch-#2850c8').props.style).toEqual(expect.objectContaining({ flex: 0.67, backgroundColor: '#2850c8' }));
    const image = () => screen.getByLabelText(/Temple at dusk|Wheat Field/);
    expect(image().props.source.uri).toContain('/v1/artworks/gallery:abc/image');
    await fireEvent.press(screen.getByLabelText('Skeleton view'));
    expect(screen.getByLabelText(/^Skeleton drawing of/).props.source).toEqual({
      uri: 'http://192.168.1.20:8000/v1/artworks/gallery:abc/skeleton',
      headers: { 'X-API-Key': settings.apiKey },
    });
    expect(screen.queryByLabelText('View full size')).toBeNull();
    await fireEvent.press(screen.getByText('Show artwork'));
    expect(screen.queryByLabelText(/^Skeleton drawing of/)).toBeNull();
  });

  it('shows no palette or skeleton for a museum work', async () => {
    await show({ status: 'match', artwork, artist: null, duplicates: [] });
    expect(screen.queryByText('Colour palette')).toBeNull();
    expect(screen.queryByLabelText('Skeleton view')).toBeNull();
  });

  it('outlines the part of the artwork a close-up photo matched', async () => {
    const area: [number, number][] = [
      [0.1, 0.2],
      [0.6, 0.2],
      [0.6, 0.7],
      [0.1, 0.7],
    ];
    await show({ status: 'match', artwork, artist: null, duplicates: [], matchArea: area as never });
    expect(screen.queryByTestId('match-outline')).toBeNull(); // sizes not known yet
    const image = screen.getByLabelText('Wheat Field with Cypresses');
    await fireEvent(image, 'layout', { nativeEvent: { layout: { width: 300, height: 300, x: 0, y: 0 } } });
    await fireEvent(image, 'load', { nativeEvent: { source: { width: 600, height: 400 } } });
    expect(screen.getByTestId('match-outline')).toBeTruthy();
    expect(screen.getByText('The outline shows the part your photo matched.')).toBeTruthy();
  });

  it('draws no outline when the photo showed the whole artwork', async () => {
    const wide: [number, number][] = [
      [-0.2, -0.1],
      [1.2, -0.1],
      [1.2, 1.1],
      [-0.2, 1.1],
    ];
    await show({ status: 'match', artwork, artist: null, duplicates: [], matchArea: wide as never });
    const image = screen.getByLabelText('Wheat Field with Cypresses');
    await fireEvent(image, 'layout', { nativeEvent: { layout: { width: 300, height: 300, x: 0, y: 0 } } });
    await fireEvent(image, 'load', { nativeEvent: { source: { width: 600, height: 400 } } });
    expect(screen.queryByTestId('match-outline')).toBeNull();
    expect(screen.queryByText('The outline shows the part your photo matched.')).toBeNull();
  });

  const irises = {
    ...artwork,
    id: 'met:2',
    title: 'Irises',
    imageUrl: '/v1/artworks/met:2/image',
    sourceUrl: null,
    date: null,
    medium: null,
    creditLine: null,
  };
  const notSure: ScanResult = {
    status: 'candidates',
    candidates: [
      { artwork, artist: { name: 'Van Gogh', life: null } },
      { artwork: irises, artist: null },
    ],
  };

  it('offers the candidates as small cards to pick from, with a step-back hint', async () => {
    await show(notSure);
    expect(screen.getByText('Not sure. Is it one of these?')).toBeTruthy();
    expect(screen.getByLabelText('It is Wheat Field with Cypresses, by Van Gogh')).toBeTruthy();
    expect(screen.getByLabelText('It is Irises')).toBeTruthy();
    expect(screen.getByText(/Step back a little so the whole artwork fits in the frame/)).toBeTruthy();
    // Cards load the small image, not the full one.
    expect(screen.getByTestId('choice-image-met:1').props.source.uri).toBe('http://192.168.1.20:8000/v1/artworks/met:1/image?w=600');
    expect(screen.getByTestId('choice-image-met:2').props.source.uri).toBe('http://192.168.1.20:8000/v1/artworks/met:2/image?w=600');
  });

  it('offers at most three choices', async () => {
    const many = Array.from({ length: 5 }, (_, i) => ({ artwork: { ...irises, id: `met:${i + 10}`, title: `Work ${i}` }, artist: null }));
    await show({ status: 'candidates', candidates: many });
    expect(screen.getAllByLabelText(/^It is Work/)).toHaveLength(3);
  });

  it('opens a picked candidate as the result, and goes back to the choices', async () => {
    await show(notSure);
    await fireEvent.press(screen.getByLabelText('It is Irises'));
    expect(screen.getByText('Your pick')).toBeTruthy();
    expect(screen.getByText('Irises')).toBeTruthy();
    expect(screen.queryByText('Not sure. Is it one of these?')).toBeNull();
    await fireEvent.press(screen.getByText('Back to the choices'));
    expect(screen.getByText('Not sure. Is it one of these?')).toBeTruthy();
    expect(screen.queryByText('Your pick')).toBeNull();
  });

  it('scans again when it is none of them', async () => {
    const onDone = await show(notSure);
    await fireEvent.press(screen.getByText('None of these, scan again'));
    expect(onDone).toHaveBeenCalled();
  });

  it('says plainly when there is no match, suggests stepping back, and goes back', async () => {
    const onDone = await show({ status: 'no_match' });
    expect(screen.getByText('No match')).toBeTruthy();
    expect(screen.getByText('Not found. Try stepping back a little.')).toBeTruthy();
    expect(screen.getByText('Step back a little so the whole artwork fits')).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    expect(onDone).toHaveBeenCalled();
    expect(screen.queryByTestId('nearest')).toBeNull();
  });

  it('shows the closest artwork on a no match, saying it is probably a different artwork', async () => {
    await show({ status: 'no_match', nearest: { artwork, artist: { name: 'Vincent van Gogh', life: null } } });
    expect(screen.getByText('No match')).toBeTruthy();
    expect(screen.getByTestId('nearest')).toBeTruthy();
    expect(screen.getByText(/couldn't confirm this artwork/)).toBeTruthy();
    expect(screen.getByText(/probably a different artwork/)).toBeTruthy();
    expect(screen.getByTestId(`nearest-image-${artwork.id}`)).toBeTruthy();
    // Never offered as the answer: nothing to tap that says "this is it", and no match badge.
    expect(screen.queryByRole('button', { name: /It is/ })).toBeNull();
    expect(screen.queryByText('Match')).toBeNull();
  });
});

describe('QueueBanner', () => {
  const window = jest.requireActual('react-native/Libraries/Utilities/Dimensions').default;
  const textSize = (fontScale: number) => jest.spyOn(window, 'get').mockReturnValue({ width: 360, height: 640, scale: 2, fontScale });
  beforeEach(() => void textSize(1)); // Jest's own phone has text at 200%
  afterEach(() => textSize(1).mockRestore());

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

  it('says when saved scans got no answer, until it is tapped', async () => {
    const onLostSeen = jest.fn();
    await render(<QueueBanner waiting={0} ready={[]} lost={1} onLostSeen={onLostSeen} onOpen={jest.fn()} />);
    await fireEvent.press(screen.getByText('1 saved scan got no answer. Please scan it again.'));
    expect(onLostSeen).toHaveBeenCalled();
    await screen.rerender(<QueueBanner waiting={0} ready={[]} lost={2} onLostSeen={onLostSeen} onOpen={jest.fn()} />);
    expect(screen.getByText('2 saved scans got no answer. Please scan them again.')).toBeTruthy();
  });

  it('leaves room for the camera when many answers are ready', async () => {
    const ready = ['a', 'b', 'c', 'd', 'e'].map((id) => ({ id, createdAt: 1, result: { status: 'no_match' as const } }));
    await render(<QueueBanner waiting={0} ready={ready} onOpen={jest.fn()} />);
    expect(screen.getAllByText('Ready: No match')).toHaveLength(MAX_SHOWN);
    expect(screen.getByText('2 more ready')).toBeTruthy();
  });

  it('shows one answer at a time with large text', async () => {
    textSize(2);
    const ready = ['a', 'b'].map((id) => ({ id, result: { status: 'no_match' as const } }));
    await render(<QueueBanner waiting={0} ready={ready} onOpen={jest.fn()} />);
    expect(screen.getAllByText('Ready: No match')).toHaveLength(1);
    expect(screen.getByText('1 more ready')).toBeTruthy();
  });

  it('puts an answer away without opening it', async () => {
    const onOpen = jest.fn();
    const onDismiss = jest.fn();
    await render(<QueueBanner waiting={0} ready={[{ id: 'a', result: { status: 'no_match' } }]} onOpen={onOpen} onDismiss={onDismiss} />);
    await fireEvent.press(screen.getByLabelText('Dismiss No match'));
    expect(onDismiss).toHaveBeenCalledWith('a');
    expect(onOpen).not.toHaveBeenCalled();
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

describe('ResultScreen polish (#27)', () => {
  const match: ScanResult = { status: 'match', artwork, artist: null, duplicates: [] };
  const second = { ...artwork, id: 'aic:2', title: 'A very long second title that would be cut short', source: 'Art Institute of Chicago' };
  const candidates: ScanResult = {
    status: 'candidates',
    candidates: [
      { artwork, artist: { name: 'Vincent van Gogh', life: '1853–1890' } },
      { artwork: second, artist: null },
    ],
  };
  const show = (result: ScanResult) => render(<ResultScreen result={result} settings={settings} onDone={jest.fn()} />);
  const textSize = (fontScale: number) =>
    jest.spyOn(jest.requireActual('react-native/Libraries/Utilities/Dimensions').default, 'get').mockReturnValue({ width: 390, height: 844, scale: 3, fontScale });

  beforeEach(() => textSize(1));
  afterEach(() => jest.restoreAllMocks());

  it('shows a spinner until the artwork image loads', async () => {
    await show(match);
    expect(screen.getByTestId('image-loading')).toBeTruthy();
    await fireEvent(screen.getByLabelText('Wheat Field with Cypresses'), 'load', { nativeEvent: { source: { width: 10, height: 10 } } });
    expect(screen.queryByTestId('image-loading')).toBeNull();
  });

  it('shows "Image unavailable" instead of a blank box when the image fails', async () => {
    await show(match);
    await fireEvent(screen.getByLabelText('Wheat Field with Cypresses'), 'error');
    expect(screen.getByTestId('image-failed')).toBeTruthy();
    expect(screen.getByLabelText('Image of Wheat Field with Cypresses unavailable')).toBeTruthy();
    expect(screen.getByText('Image unavailable')).toBeTruthy();
  });

  it('shows an icon in place of a choice picture that fails', async () => {
    await show(candidates);
    await fireEvent(screen.getByTestId('choice-image-met:1'), 'error');
    expect(screen.getByTestId('choice-image-met:1-failed', { includeHiddenElements: true })).toBeTruthy();
    expect(screen.queryByTestId('choice-image-met:1-failed')).toBeNull(); // hidden from screen readers: the button label says it
    expect(screen.getByTestId('choice-image-aic:2')).toBeTruthy();
  });

  it('offers the artwork again when the full-size image fails', async () => {
    await show(match);
    await fireEvent(screen.getByLabelText('Wheat Field with Cypresses'), 'load', { nativeEvent: { source: { width: 10, height: 10 } } });
    await fireEvent.press(screen.getByText('View full size'));
    await fireEvent(screen.getByLabelText('Wheat Field with Cypresses'), 'error');
    expect(screen.getByTestId('image-failed')).toBeTruthy();
    await fireEvent.press(screen.getByRole('button', { name: 'Show the artwork' }));
    expect(screen.queryByTestId('image-failed')).toBeNull();
    expect(screen.getByLabelText('Wheat Field with Cypresses').props.source.uri).toContain('?w=');
  });

  it('offers the artwork again when the skeleton drawing fails', async () => {
    const upload = { ...artwork, id: 'gallery:abc', imageUrl: '/v1/artworks/gallery:abc/image', gallery: { event: null, price: null, palette: [], skeletonUrl: '/v1/artworks/gallery:abc/skeleton' } };
    await show({ status: 'match', artwork: upload, artist: null, duplicates: [] });
    await fireEvent.press(screen.getByLabelText('Skeleton view'));
    await fireEvent(screen.getByLabelText(/^Skeleton drawing of/), 'error');
    await fireEvent.press(screen.getByRole('button', { name: 'Show the artwork' }));
    expect(screen.queryByLabelText(/^Skeleton drawing of/)).toBeNull();
    expect(screen.getByLabelText('Wheat Field with Cypresses')).toBeTruthy();
  });

  it('says so when the museum page cannot be opened', async () => {
    jest.spyOn(Linking, 'openURL').mockRejectedValue(new Error('no browser'));
    await show(match);
    const link = screen.getByRole('link', { name: 'View at the museum' });
    expect(link.props.accessibilityHint).toBe('Opens in your browser');
    await fireEvent.press(link);
    expect(await screen.findByTestId('link-failed')).toBeTruthy();
  });

  it('marks the result titles as headings', async () => {
    await show(match);
    expect(screen.queryByRole('header', { name: 'Recognised' })).toBeNull(); // a status label, not a heading
    expect(screen.getByRole('header', { name: 'Wheat Field with Cypresses' })).toBeTruthy();
    await show(candidates);
    expect(screen.getByRole('header', { name: 'Not sure. Is it one of these?' })).toBeTruthy();
    await show({ status: 'no_match' });
    expect(screen.getByRole('header', { name: 'No match' })).toBeTruthy();
  });

  it('cuts long choice text at normal text size, and shows it whole at large text sizes', async () => {
    await show(candidates);
    expect(screen.getByText(second.title).props.numberOfLines).toBe(2);
    textSize(2);
    await show(candidates);
    expect(screen.getByText(second.title).props.numberOfLines).toBeUndefined();
    expect(screen.getByText('Art Institute of Chicago').props.numberOfLines).toBeUndefined();
  });

  it('switches to the large-text layout exactly at the threshold', async () => {
    textSize(LARGE_TEXT_SCALE - 0.01);
    await show(candidates);
    expect(screen.getByText(second.title).props.numberOfLines).toBe(2);
    textSize(LARGE_TEXT_SCALE);
    await show(candidates);
    expect(screen.getByText(second.title).props.numberOfLines).toBeUndefined();
  });

  it('stacks the nearest artwork and shows its museum in full at large text sizes', async () => {
    const nearest: ScanResult = { status: 'no_match', nearest: { artwork: second, artist: null } };
    await show(nearest);
    expect(screen.getByText('Art Institute of Chicago').props.numberOfLines).toBe(2);
    textSize(2);
    await show(nearest);
    expect(screen.getByText('Art Institute of Chicago').props.numberOfLines).toBeUndefined();
  });

  it('wraps every tip on the No match page inside its card', async () => {
    await show({ status: 'no_match' });
    for (const tip of [/^Step back a little so/, /^Fill the frame/, /^Step aside/, /^Hold the phone/]) {
      expect(StyleSheet.flatten(screen.getByText(tip).props.style).flex).toBe(1);
    }
  });

  it('tells VoiceOver too, where live regions do nothing', async () => {
    const announce = jest.spyOn(AccessibilityInfo, 'announceForAccessibility');
    jest.spyOn(Linking, 'openURL').mockRejectedValue(new Error('no browser'));
    await show(match);
    expect(announce).toHaveBeenCalledWith('Loading the image');
    await fireEvent.press(screen.getByRole('link', { name: 'View at the museum' }));
    await waitFor(() => expect(announce).toHaveBeenCalledWith("Couldn't open the museum page."));
  });
});

describe('Result screen preview (development builds only)', () => {
  const dev = (globalThis as unknown as { __DEV__: boolean }).__DEV__;
  afterEach(() => {
    (globalThis as unknown as { __DEV__: boolean }).__DEV__ = dev;
  });

  it('offers the preview in a development build and opens it', async () => {
    (globalThis as unknown as { __DEV__: boolean }).__DEV__ = true;
    const onPreview = jest.fn();
    await render(<SettingsScreen initial={settings} onSave={jest.fn()} onPreviewResults={onPreview} />);
    await fireEvent.press(screen.getByText('Preview result screens'));
    expect(onPreview).toHaveBeenCalled();
  });

  it('never shows the preview in a release build', async () => {
    (globalThis as unknown as { __DEV__: boolean }).__DEV__ = false;
    await render(<SettingsScreen initial={settings} onSave={jest.fn()} onPreviewResults={jest.fn()} />);
    expect(screen.queryByText('Preview result screens')).toBeNull();
  });

  it('has a sample for every result state, each rendering on the result screen', async () => {
    const { DEV_SAMPLES } = jest.requireActual('../devSamples') as typeof import('../devSamples');
    expect(DEV_SAMPLES.map((sample) => sample.result.status)).toEqual(['match', 'candidates', 'no_match', 'match']);
    for (const sample of DEV_SAMPLES) {
      await render(<ResultScreen result={sample.result} settings={settings} onDone={jest.fn()} />);
      expect(screen.getByRole('header', { name: sample.expected })).toBeTruthy();
    }
    expect(new Set(DEV_SAMPLES.map((sample) => sample.expected)).size).toBe(DEV_SAMPLES.length);
  });
});
