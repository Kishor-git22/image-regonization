import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { BackHandler, Image } from 'react-native';

import App from '../../App';
import { HOLD_MS, SAME_ARTWORK_WAIT_MS } from '../autoFrame/useAutoCapture';
import { ScanError, type ScanResult, scan } from '../api';
import { photosWanted } from '../contributions';
import { DEV_SAMPLES } from '../devSamples';
import { features } from '../features';
import { uploadArtworks } from '../uploads';
import { prepareForUpload } from '../photo';
import { builtInApiUrl, register } from '../register';
import { FORMER_SERVERS, loadSettings, saveSettings } from '../settings';

jest.mock('../settings', () => ({
  ...jest.requireActual('../settings'),
  loadSettings: jest.fn(),
  saveSettings: jest.fn(async () => undefined),
}));
jest.mock('../photo', () => ({ prepareForUpload: jest.fn(async () => ({ uri: 'file:///small.jpg', width: 1024, height: 768 })) }));
jest.mock('../uploads', () => ({ ...jest.requireActual('../uploads'), uploadArtworks: jest.fn(async () => 1) }));
jest.mock('expo-image-picker', () => ({
  launchImageLibraryAsync: jest.fn(async () => ({ canceled: false, assets: [{ uri: 'file:///art.jpg', width: 3000, height: 2000 }] })),
}));
// No built-in server unless a test sets one: the app then asks for settings, as before.
jest.mock('../register', () => ({ builtInApiUrl: jest.fn(() => null), register: jest.fn() }));
jest.mock('../api', () => ({ ...jest.requireActual('../api'), scan: jest.fn() }));
// The server takes no photos unless a test says so (#494).
jest.mock('../contributions', () => ({ ...jest.requireActual('../contributions'), photosWanted: jest.fn(async () => null) }));
jest.mock('expo-network', () => ({ addNetworkStateListener: () => ({ remove: () => undefined }) }));
jest.mock('../device', () => ({ deviceHeaders: jest.fn(async () => ({ 'X-Install-Id': 'id-1' })) }));
type QueueSend = (photo: { uri: string; width: number; height: number }, settings: unknown, device: Record<string, string>) => Promise<unknown>;
const mockQueue = {
  send: null as QueueSend | null,
  enabled: true,
  waiting: 0,
  ready: [] as { id: string; createdAt: number; result: { status: 'no_match' } }[],
  keep: jest.fn(async () => {
    mockQueue.waiting += 1;
  }),
  dismiss: jest.fn(),
  clearLost: jest.fn(),
  lost: 0,
};
jest.mock('../useScanQueue', () => ({
  useScanQueue: (_settings: unknown, _device: unknown, send: QueueSend) => {
    mockQueue.send = send;
    return mockQueue;
  },
}));

const mockCapture = jest.fn(async () => ({ filePath: '/tmp/p.jpg' }));
jest.mock('react-native-vision-camera', () => {
  const { View } = jest.requireActual('react-native');
  return {
    useCameraPermission: () => ({ hasPermission: true, requestPermission: jest.fn(), status: 'x' }),
    useCameraDevice: () => ({ id: 'back' }),
    usePhotoOutput: () => ({ capturePhotoToFile: mockCapture }),
    Camera: () => <View />,
  };
});
type MockDetection = { x: number; y: number; width: number; height: number; score: number } | null;
const mockAuto = { state: 'searching' as 'searching' | 'perfect', detection: null as MockDetection, missing: false };
jest.mock('../autoFrame/useAutoFrame', () => ({
  useAutoFrame: () => ({
    output: {},
    state: mockAuto.state,
    detection: mockAuto.detection,
    frameSize: mockAuto.detection ? { width: 400, height: 800 } : null,
    missing: mockAuto.missing,
    rescale: jest.fn(),
    receive: jest.fn(),
  }),
}));
// Sticky Lens is off for the tests written for the result-screen flow; its own tests switch it on.
jest.mock('../features', () => {
  const actual = jest.requireActual('../features');
  return { ...actual, features: { ...actual.features, stickyLens: false } };
});
const mockFeatures = features as { stickyLens: boolean };
const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const settings = { apiUrl: 'http://192.168.1.20:8000', apiKey: 'k'.repeat(32) };

beforeEach(() => {
  jest.clearAllMocks();
  (jest.spyOn(Image, 'getSize') as unknown as jest.Mock).mockResolvedValue({ width: 4032, height: 3024 });
  mockQueue.enabled = true;
  mockQueue.waiting = 0;
  mockQueue.ready = [];
  mockQueue.lost = 0;
  mockAuto.state = 'searching';
  mockAuto.detection = null;
  mockAuto.missing = false;
  mockFeatures.stickyLens = false;
  // Settings asks the server for the galleries to see whether the app is connected.
  globalThis.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({ galleries: [] }) })) as unknown as typeof fetch;
});

it('asks for settings on first use, then opens the camera', async () => {
  jest.mocked(loadSettings).mockResolvedValue(null);
  await render(<App />);
  await fireEvent.changeText(await screen.findByLabelText('API address'), settings.apiUrl);
  await fireEvent.changeText(screen.getByLabelText('API key'), settings.apiKey);
  await fireEvent.press(screen.getByText('Save'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
  expect(saveSettings).toHaveBeenCalledWith(settings);
});

it('falls back to settings when they cannot be read', async () => {
  jest.mocked(loadSettings).mockRejectedValue(new Error('keychain locked'));
  await render(<App />);
  expect(await screen.findByLabelText('API address')).toBeTruthy();
});

it('scans a shrunken photo and shows the result, then scans again', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByText('No match')).toBeTruthy();
  expect(prepareForUpload).toHaveBeenCalledWith({ uri: 'file:///tmp/p.jpg', width: 4032, height: 3024 }, null);
  expect(scan).toHaveBeenCalledWith({ uri: 'file:///small.jpg', width: 1024, height: 768 }, settings, {
    device: { 'X-Install-Id': 'id-1' },
  });
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
});

it('keeps the camera open and explains a failed scan', async () => {
  mockQueue.enabled = false;
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens. Check your signal or Wi-Fi.', true));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No connection/);
});

it('gives a general message for an unexpected failure', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(prepareForUpload).mockRejectedValueOnce(new Error('disk full'));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/Something went wrong/));
});

it('opens settings from the camera, and its arrow goes back there', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Settings'));
  expect(await screen.findByText('Connected to ArtLens.')).toBeTruthy();
  await fireEvent.press(screen.getByLabelText('Back to the camera'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
  expect(saveSettings).not.toHaveBeenCalled();
});

it('keeps a scan that failed for lack of signal and says so', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens at x.', true));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No signal. Saved/);
  expect(mockQueue.keep).toHaveBeenCalledWith({ uri: 'file:///small.jpg', width: 1024, height: 768 });
});

it('takes the "No signal" message away once the saved scan has been sent', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens at x.', true));
  const view = await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No signal. Saved/);
  mockQueue.waiting = 0;
  mockQueue.ready = [{ id: 'a', createdAt: 1, result: { status: 'no_match' } }];
  await view.rerender(<App />);
  expect(screen.getByText('Ready: No match')).toBeTruthy();
  expect(screen.queryByText(/No signal/)).toBeNull();
});

it('keeps any other error on the camera although nothing waits for a signal', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('The API key was refused. Check it in Settings.', false));
  const view = await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  await screen.findByText(/API key was refused/);
  await view.rerender(<App />);
  expect(screen.getByText(/API key was refused/)).toBeTruthy();
});

it('does not keep a scan that was refused', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('The API key was refused. Check it in Settings.', false));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/API key was refused/);
  expect(mockQueue.keep).not.toHaveBeenCalled();
});

it('says on the camera when a saved scan got no answer, until it is tapped', async () => {
  mockQueue.lost = 1;
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByText('1 saved scan got no answer. Please scan it again.'));
  expect(mockQueue.clearLost).toHaveBeenCalled();
});

it('puts a saved answer away from the camera, without opening it', async () => {
  mockQueue.ready = [{ id: 'q1', createdAt: 1, result: { status: 'no_match' } }];
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Dismiss No match'));
  expect(mockQueue.dismiss).toHaveBeenCalledWith('q1');
  expect(screen.getByLabelText('Scan')).toBeTruthy();
});

it('with the queue switched off, a failed scan only shows the error', async () => {
  mockQueue.enabled = false;
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens at x.', true));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No connection/);
  expect(mockQueue.keep).not.toHaveBeenCalled();
});

it('shows the error if the photo cannot be kept', async () => {
  mockQueue.keep.mockRejectedValueOnce(new Error('disk full'));
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens at x.', true));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No connection/);
});

it('opens a saved scan once it has finished', async () => {
  mockQueue.ready = [{ id: 'q1', createdAt: 1, result: { status: 'no_match' } }];
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByText('Ready: No match'));
  expect(await screen.findByText('Scan another')).toBeTruthy();
  expect(mockQueue.dismiss).toHaveBeenCalledWith('q1');
});

it('goes from the camera to the galleries map, into a gallery, and back', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.08, longitude: 80.27, has_events: true };
  const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
  globalThis.fetch = jest
    .fn()
    .mockResolvedValueOnce(reply({ galleries: [abc] }))
    .mockResolvedValueOnce(reply({ gallery: abc, events: [] }))
    .mockResolvedValueOnce(reply({ galleries: [abc] })) as unknown as typeof fetch;
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Galleries'));
  await fireEvent.press(await screen.findByLabelText('Gallery ABC, Chennai, has events'));
  expect(await screen.findByText('No events yet. Check back for the next weekend show.')).toBeTruthy();
  await fireEvent.press(screen.getByLabelText('Back to the map'));
  await fireEvent.press(await screen.findByLabelText('Back to the camera'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
});


it('uploads artworks to an event picked from a gallery, then shows the gallery again', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.08, longitude: 80.27, has_events: true };
  const show = { id: 7, name: 'Kolam and Form', description: null, starts_on: '2099-11-20', ends_on: '2099-11-22', artwork_count: 0 };
  const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
  globalThis.fetch = jest.fn(async (url: string) => reply(url.endsWith('/events') ? { gallery: abc, events: [show] } : { galleries: [abc] })) as unknown as typeof fetch;
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Galleries'));
  await fireEvent.press(await screen.findByLabelText('Gallery ABC, Chennai, has events'));
  await fireEvent.press(await screen.findByText('Add artworks'));
  await fireEvent.press(await screen.findByText('Choose photos'));
  await fireEvent.changeText(await screen.findByLabelText('Title for photo 1'), 'Dusk');
  await fireEvent.changeText(screen.getByLabelText('Artist for photo 1'), 'R. Kumar');
  await fireEvent.changeText(screen.getByLabelText('Medium for photo 1'), 'Oil');
  await fireEvent.press(screen.getByRole('checkbox'));
  await fireEvent.press(screen.getByRole('button', { name: 'Save' }));
  expect(await screen.findByText('Kolam and Form')).toBeTruthy();
  expect(uploadArtworks).toHaveBeenCalledWith(settings, 7, [expect.objectContaining({ title: 'Dusk' })], true);
  await fireEvent.press(screen.getByText('Add artworks'));
  await fireEvent.press(await screen.findByLabelText('Back to the gallery'));
  expect(await screen.findByText('Kolam and Form')).toBeTruthy();
});

it('previews every sample result screen in a development build, then returns to settings', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Settings'));
  await fireEvent.press(await screen.findByText('Preview result screens'));
  expect(await screen.findByText('Recognised')).toBeTruthy();
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByText('Not sure. Is it one of these?')).toBeTruthy();
  await fireEvent.press(screen.getByText('None of these, scan again'));
  expect(await screen.findByText('No match')).toBeTruthy();
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByText('Sample with a missing image')).toBeTruthy(); // the 4th sample, not the 1st again
  await fireEvent(screen.getByLabelText('Sample with a missing image'), 'error');
  expect(screen.getByText('Image unavailable')).toBeTruthy();
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByText('Preview result screens')).toBeTruthy();
  expect(scan).not.toHaveBeenCalled();
});

describe('the chosen frame mode', () => {
  it('starts in Portrait', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    await render(<App />);
    expect(await screen.findByRole('radio', { name: 'Portrait' })).toBeChecked();
  });

  it.each(['Landscape', 'Auto', 'Hands-free'])('stays %s after a scan and its result', async (mode) => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: mode }));
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByText('No match')).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    expect(await screen.findByRole('radio', { name: mode })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Portrait' })).not.toBeChecked();
  });

  it('stays after a visit to Settings', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Landscape' }));
    await fireEvent.press(screen.getByLabelText('Settings'));
    await fireEvent.press(await screen.findByLabelText('Advanced'));
    await fireEvent.press(screen.getByText('Save'));
    expect(await screen.findByRole('radio', { name: 'Landscape' })).toBeChecked();
  });

  it('stays after a visit to the galleries map', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    globalThis.fetch = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ galleries: [] }) }) as unknown as typeof fetch;
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Auto' }));
    await fireEvent.press(screen.getByLabelText('Galleries'));
    await fireEvent.press(await screen.findByLabelText('Back to the camera'));
    expect(await screen.findByRole('radio', { name: 'Auto' })).toBeChecked();
  });
});

describe('Hands-free after a scan', () => {
  // A capture only ever follows the hold countdown, which shows a ring around the shutter. The ring's
  // absence once the camera has settled proves no capture is coming, without waiting on real time.
  const ring = () => screen.queryByTestId('capture-ring');

  it('captures by itself the first time the frame is perfect', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    mockAuto.state = 'perfect';
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Hands-free' }));
    expect(ring()).not.toBeNull();
    expect(await screen.findByText('No match', {}, { timeout: HOLD_MS * 5 })).toBeTruthy();
    expect(scan).toHaveBeenCalledTimes(1);
  });

  it('does not scan the same artwork again after "Scan another"', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Hands-free' }));
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByText('No match')).toBeTruthy();
    mockAuto.state = 'perfect'; // the camera reopens still facing the same artwork
    await fireEvent.press(screen.getByText('Scan another'));
    expect(await screen.findByRole('radio', { name: 'Hands-free' })).toBeChecked();
    expect(ring()).toBeNull();
    expect(scan).toHaveBeenCalledTimes(1);
  });

  it('switched on after a scan, waits for a new artwork, then captures it', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    const view = await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    await fireEvent.press(await screen.findByText('Scan another'));
    mockAuto.state = 'perfect'; // the artwork just scanned
    await fireEvent.press(await screen.findByRole('radio', { name: 'Hands-free' }));
    expect(ring()).toBeNull();
    mockAuto.state = 'searching'; // the visitor moves on
    await view.rerender(<App />);
    mockAuto.state = 'perfect'; // and locks onto a new artwork
    await view.rerender(<App />);
    expect(ring()).not.toBeNull();
    expect(await screen.findByText('No match', {}, { timeout: HOLD_MS * 5 })).toBeTruthy();
    expect(scan).toHaveBeenCalledTimes(2);
  });
});

describe('Hands-free in front of a screen that does not move', () => {
  const sample = DEV_SAMPLES.find((one) => one.name === 'Match')!.result as Extract<ScanResult, { status: 'match' }>;
  const artwork = (id: string, title: string) => ({ ...sample.artwork, id, title });
  const shown: ScanResult = { status: 'match', artwork: artwork('aic:1', 'The artwork on screen'), artist: null, duplicates: [] };
  const next: ScanResult = { status: 'match', artwork: artwork('aic:2', 'The next artwork'), artist: null, duplicates: [] };
  beforeEach(() => jest.mocked(scan).mockReset());
  afterEach(() => jest.useRealTimers());
  // The same-artwork wait and the hold run on a fake clock. Animation frames stay real, or the
  // camera's animations never settle.
  const waitOut = () =>
    act(async () => {
      jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS + HOLD_MS);
    });

  async function scanThenReopen(firstTitle = 'The artwork on screen') {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Hands-free' }));
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByText(firstTitle)).toBeTruthy();
    mockAuto.state = 'perfect'; // the camera reopens facing the screen, which never moves
    jest.useFakeTimers({ doNotFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'nextTick', 'setImmediate', 'queueMicrotask'] });
    await fireEvent.press(screen.getByText('Scan another'));
    expect(await screen.findByRole('radio', { name: 'Hands-free' })).toBeChecked();
    expect(screen.queryByTestId('capture-ring')).toBeNull();
  }

  it('captures the next artwork shown in the same place, without a tap', async () => {
    jest.mocked(scan).mockResolvedValueOnce(shown).mockResolvedValueOnce(next);
    await scanThenReopen();
    await waitOut();
    expect(await screen.findByText('The next artwork')).toBeTruthy();
    expect(scan).toHaveBeenCalledTimes(2);
  });

  it('stays on the camera when the capture is the artwork just shown', async () => {
    jest.mocked(scan).mockResolvedValue(shown);
    await scanThenReopen();
    await waitOut();
    await waitFor(() => expect(scan).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('radio', { name: 'Hands-free' })).toBeChecked();
    expect(screen.queryByText('The artwork on screen')).toBeNull();
    expect(screen.queryByText('Scan another')).toBeNull();
  });

  it('shows a miss that follows a match', async () => {
    jest.mocked(scan).mockResolvedValueOnce(shown).mockResolvedValueOnce({ status: 'no_match' });
    await scanThenReopen();
    await waitOut();
    expect(await screen.findByText('No match')).toBeTruthy();
  });

  it('shows a match that follows a miss', async () => {
    jest.mocked(scan).mockResolvedValueOnce({ status: 'no_match' }).mockResolvedValueOnce(shown);
    await scanThenReopen('No match');
    await waitOut();
    expect(await screen.findByText('The artwork on screen')).toBeTruthy();
  });

  it('after the same artwork, keeps watching and explains a failed scan', async () => {
    mockQueue.enabled = false;
    jest
      .mocked(scan)
      .mockResolvedValueOnce(shown)
      .mockResolvedValueOnce(shown)
      .mockRejectedValueOnce(new ScanError('No connection to ArtLens at x.', true));
    await scanThenReopen();
    await waitOut();
    await waitFor(() => expect(scan).toHaveBeenCalledTimes(2));
    await waitOut();
    expect(await screen.findByText('No connection to ArtLens at x.')).toBeTruthy();
    expect(scan).toHaveBeenCalledTimes(3);
    expect(screen.queryByText('The artwork on screen')).toBeNull();
  });

  it('shows the result of a tap even when it is the artwork just shown', async () => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue(shown);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('The artwork on screen')).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('The artwork on screen')).toBeTruthy();
    expect(scan).toHaveBeenCalledTimes(2);
  });
});

const nextFrame = () =>
  act(async () => {
    await new Promise((done) => requestAnimationFrame(() => done(null)));
  });

it('logs the phone-side timing of a missed scan once the result is shown', async () => {
  const log = jest.spyOn(console, 'log').mockImplementation(() => {});
  try {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('No match')).toBeTruthy();
    await waitFor(() =>
      expect(log).toHaveBeenCalledWith(expect.stringMatching(/^scan timing result=no_match prepare=\d+ms request=\d+ms shown=\d+ms total=\d+ms$/)),
    );
  } finally {
    log.mockRestore();
  }
});

it('logs one timing line with the artwork for a match', async () => {
  const log = jest.spyOn(console, 'log').mockImplementation(() => {});
  try {
    const match = DEV_SAMPLES.find((sample) => sample.name === 'Match')!.result;
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue(match);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    await waitFor(() => expect(log).toHaveBeenCalledWith(expect.stringMatching(/^scan timing result=match artwork=\S+ prepare=/)));
    await nextFrame();
    expect(log.mock.calls.filter(([line]) => String(line).startsWith('scan timing'))).toHaveLength(1);
  } finally {
    log.mockRestore();
  }
});

it('logs no timing when a scan fails', async () => {
  mockQueue.enabled = false;
  const log = jest.spyOn(console, 'log').mockImplementation(() => {});
  try {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockRejectedValue(new ScanError('No connection to ArtLens at x.', true));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('No connection to ArtLens at x.')).toBeTruthy();
    await nextFrame();
    expect(log).not.toHaveBeenCalledWith(expect.stringContaining('scan timing'));
  } finally {
    log.mockRestore();
  }
});

it('does no timing in a release build', async () => {
  const log = jest.spyOn(console, 'log').mockImplementation(() => {});
  const frame = jest.spyOn(globalThis, 'requestAnimationFrame');
  const dev = (globalThis as { __DEV__?: boolean }).__DEV__;
  (globalThis as { __DEV__?: boolean }).__DEV__ = false;
  try {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockResolvedValue(DEV_SAMPLES.find((sample) => sample.name === 'Match')!.result);
    await render(<App />);
    frame.mockClear();
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('Scan another')).toBeTruthy();
    await nextFrame();
    expect(log).not.toHaveBeenCalledWith(expect.stringContaining('scan timing'));
    expect(frame).toHaveBeenCalledTimes(1); // only nextFrame's own
  } finally {
    (globalThis as { __DEV__?: boolean }).__DEV__ = dev;
    frame.mockRestore();
    log.mockRestore();
  }
});

describe('with a built-in server (#272)', () => {
  const BUILT_IN = 'https://box.example';
  const own = { apiUrl: BUILT_IN, apiKey: 'a'.repeat(43) };
  const renewed = { apiUrl: BUILT_IN, apiKey: 'b'.repeat(43) };

  beforeEach(() => {
    mockQueue.enabled = false;
    jest.mocked(builtInApiUrl).mockReturnValue(BUILT_IN);
  });
  afterEach(() => jest.mocked(builtInApiUrl).mockReturnValue(null));

  it('signs up on first launch and opens the camera, with nothing to type', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    jest.mocked(register).mockResolvedValue(own);
    await render(<App />);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(register).toHaveBeenCalledWith(BUILT_IN, { 'X-Install-Id': 'id-1' });
    expect(saveSettings).toHaveBeenCalledWith(own);
    expect(screen.queryByText('Settings')).toBeNull();
  });

  it('does not sign up again when a key is already saved', async () => {
    jest.mocked(loadSettings).mockResolvedValue(own);
    await render(<App />);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(register).not.toHaveBeenCalled();
  });

  it.each([
    ['saves the new address', null],
    ['still works when it cannot be saved', new Error('keychain locked')],
  ])('follows the move to a new server with the same key, and %s (#531)', async (_, failure) => {
    jest.mocked(loadSettings).mockResolvedValue({ ...own, apiUrl: FORMER_SERVERS[0] });
    if (failure) jest.mocked(saveSettings).mockRejectedValueOnce(failure);
    await render(<App />);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(saveSettings).toHaveBeenCalledWith(own);
    expect(register).not.toHaveBeenCalled();
  });

  it('explains a failed sign-up and tries again on request', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    jest.mocked(register).mockRejectedValueOnce(new ScanError('No connection to ArtLens. Check your signal or Wi-Fi, then try again.', true));
    jest.mocked(register).mockResolvedValueOnce(own);
    await render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/No connection to ArtLens/);
    expect(saveSettings).not.toHaveBeenCalled();
    await fireEvent.press(screen.getByText('Try again'));
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(register).toHaveBeenCalledTimes(2);
    expect(saveSettings).toHaveBeenCalledWith(own);
  });

  it('gives a general message for an unexpected sign-up failure', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    jest.mocked(register).mockRejectedValueOnce(new Error('keychain'));
    await render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not set up ArtLens/);
  });

  it('explains when the new key cannot be saved on the phone', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    jest.mocked(register).mockResolvedValue(own);
    jest.mocked(saveSettings).mockRejectedValueOnce(new Error('keychain locked'));
    await render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not set up ArtLens/);
    expect(screen.queryByLabelText('Scan')).toBeNull();
  });

  it('shows a cut-off install why, without asking for a new key again', async () => {
    jest.mocked(loadSettings).mockResolvedValue(own);
    jest.mocked(register).mockRejectedValue(new ScanError('This phone can no longer use ArtLens. Contact the ArtLens team.', false, 403));
    jest.mocked(scan).mockRejectedValue(new ScanError('The API key was refused. Check it in Settings.', false, 401));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/no longer use ArtLens/);
    expect(register).toHaveBeenCalledTimes(1);
    expect(scan).toHaveBeenCalledTimes(1);
  });

  it('lets the user enter a server by hand instead', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    jest.mocked(register).mockRejectedValueOnce(new ScanError('ArtLens could not set up this phone. Try again shortly.', true, 503));
    await render(<App />);
    await fireEvent.press(await screen.findByText('Enter a server by hand'));
    expect(await screen.findByLabelText('API address')).toBeTruthy();
  });

  it('gets a new key once when the saved one is refused, and finishes the scan', async () => {
    jest.mocked(loadSettings).mockResolvedValue(own);
    jest.mocked(register).mockResolvedValue(renewed);
    jest.mocked(scan)
      .mockRejectedValueOnce(new ScanError('The API key was refused. Check it in Settings.', false, 401))
      .mockResolvedValueOnce({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('No match')).toBeTruthy();
    expect(register).toHaveBeenCalledTimes(1);
    expect(saveSettings).toHaveBeenCalledWith(renewed);
    expect(jest.mocked(scan).mock.calls[1][1]).toEqual(renewed);
  });

  it('renews only once: a second refusal is shown', async () => {
    jest.mocked(loadSettings).mockResolvedValue(own);
    jest.mocked(register).mockResolvedValue(renewed);
    jest.mocked(scan).mockRejectedValue(new ScanError('The API key was refused. Check it in Settings.', false, 401));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/API key was refused/);
    expect(register).toHaveBeenCalledTimes(1);
    expect(scan).toHaveBeenCalledTimes(2);
  });

  it('never renews a key for a server typed in by hand', async () => {
    const typed = { apiUrl: 'https://other.example', apiKey: 'c'.repeat(43) };
    jest.mocked(loadSettings).mockResolvedValue(typed);
    jest.mocked(scan).mockRejectedValue(new ScanError('The API key was refused. Check it in Settings.', false, 401));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/API key was refused/);
    expect(register).not.toHaveBeenCalled();
  });

  it('does not renew on other refusals', async () => {
    jest.mocked(loadSettings).mockResolvedValue(own);
    jest.mocked(scan).mockRejectedValue(new ScanError('Too many scans in a minute. Wait a moment and try again.', false, 429));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Too many scans/);
    expect(register).not.toHaveBeenCalled();
  });
});

describe('renewing a refused key (#272 review)', () => {
  const BUILT_IN = 'https://box.example';
  const own = { apiUrl: BUILT_IN, apiKey: 'a'.repeat(43) };
  const renewed = { apiUrl: BUILT_IN, apiKey: 'b'.repeat(43) };
  const PHOTO = { uri: 'file:///q.jpg', width: 1, height: 1 };
  const refused = () => new ScanError('The API key was refused. Check it in Settings.', false, 401);

  beforeEach(() => {
    mockQueue.enabled = false;
    jest.mocked(builtInApiUrl).mockReturnValue(BUILT_IN);
    jest.mocked(loadSettings).mockResolvedValue(own);
  });
  afterEach(() => jest.mocked(builtInApiUrl).mockReturnValue(null));

  /** Runs `work` inside act and waits for it to finish, passing its result or error through. */
  async function settle<T>(work: () => Promise<T>): Promise<T> {
    type Outcome = { ok: true; value: T } | { ok: false; error: unknown };
    const box: { outcome: Outcome } = { outcome: { ok: false, error: new Error('not run') } };
    await act(async () => {
      box.outcome = await work().then(
        (value): Outcome => ({ ok: true, value }),
        (error: unknown): Outcome => ({ ok: false, error }),
      );
    });
    if (box.outcome.ok) return box.outcome.value;
    throw box.outcome.error;
  }

  async function opened() {
    await render(<App />);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    return mockQueue.send as QueueSend;
  }

  it('queued scans renew a refused key too', async () => {
    jest.mocked(register).mockResolvedValue(renewed);
    jest.mocked(scan).mockRejectedValueOnce(refused()).mockResolvedValueOnce({ status: 'no_match' });
    const send = await opened();
    await expect(settle(() => send(PHOTO, own, {}))).resolves.toEqual({ status: 'no_match' });
    expect(register).toHaveBeenCalledTimes(1);
    expect(jest.mocked(scan).mock.calls[1][1]).toEqual(renewed);
  });

  it('two scans refused together share one renewal and both retry with the new key', async () => {
    let finish: (value: typeof renewed) => void = () => undefined;
    jest.mocked(register).mockImplementation(() => new Promise((resolve) => (finish = resolve)));
    jest.mocked(scan)
      .mockRejectedValueOnce(refused())
      .mockRejectedValueOnce(refused())
      .mockResolvedValue({ status: 'no_match' });
    const send = await opened();
    let both: Promise<unknown[]> = Promise.resolve([]);
    await act(async () => {
      both = Promise.all([send(PHOTO, own, {}), send(PHOTO, own, {})]);
      await Promise.resolve();
    });
    await act(async () => {
      finish(renewed);
      await both;
    });
    await expect(both).resolves.toEqual([{ status: 'no_match' }, { status: 'no_match' }]);
    expect(register).toHaveBeenCalledTimes(1);
    expect(jest.mocked(scan).mock.calls.slice(2).map((call) => call[1])).toEqual([renewed, renewed]);
  });

  it.each([403, 409, 429])('after the server refuses to renew (%i), it does not ask again this session', async (status) => {
    jest.mocked(register).mockRejectedValue(new ScanError('refused', false, status));
    jest.mocked(scan).mockRejectedValue(refused());
    const send = await opened();
    await expect(settle(() => send(PHOTO, own, {}))).rejects.toThrow('refused');
    await expect(settle(() => send(PHOTO, own, {}))).rejects.toThrow('API key was refused');
    expect(register).toHaveBeenCalledTimes(1);
  });

  it('a renewal that failed for another reason (no signal) may be tried again later', async () => {
    jest.mocked(register).mockRejectedValueOnce(new ScanError('No connection to ArtLens.', true)).mockResolvedValueOnce(renewed);
    jest.mocked(scan).mockRejectedValueOnce(refused()).mockRejectedValueOnce(refused()).mockResolvedValueOnce({ status: 'no_match' });
    const send = await opened();
    await expect(settle(() => send(PHOTO, own, {}))).rejects.toThrow('No connection');
    await expect(settle(() => send(PHOTO, own, {}))).resolves.toEqual({ status: 'no_match' });
    expect(register).toHaveBeenCalledTimes(2);
  });

  it('a failed save during renewal is reported, and a later refusal can renew again', async () => {
    jest.mocked(register).mockResolvedValue(renewed);
    jest.mocked(saveSettings).mockRejectedValueOnce(new Error('keychain locked'));
    jest.mocked(scan).mockRejectedValueOnce(refused()).mockRejectedValueOnce(refused()).mockResolvedValueOnce({ status: 'no_match' });
    const send = await opened();
    await expect(settle(() => send(PHOTO, own, {}))).rejects.toThrow('keychain locked');
    await expect(settle(() => send(PHOTO, own, {}))).resolves.toEqual({ status: 'no_match' });
    expect(register).toHaveBeenCalledTimes(2);
  });
});


it('a match opens the detail page straight away by default, and leaves no label when back on the camera', async () => {
  mockFeatures.stickyLens = jest.requireActual<typeof import('../features')>('../features').features.stickyLens;
  const sample = DEV_SAMPLES.find((one) => one.name === 'Match')!.result as Extract<ScanResult, { status: 'match' }>;
  jest.mocked(loadSettings).mockResolvedValue(settings);
  jest.mocked(scan).mockResolvedValue({ ...sample, artwork: { ...sample.artwork, id: 'aic:1', title: 'The scanned artwork' } });
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  expect(await screen.findByText('Recognised')).toBeTruthy();
  expect(screen.getByRole('header', { name: 'The scanned artwork' })).toBeTruthy();
  expect(screen.queryByLabelText('Scan')).toBeNull();
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy();
  expect(screen.queryByTestId('sticky-label')).toBeNull();
});

it('an answer that arrives while Galleries is open waits there, and opens its page back on the camera', async () => {
  jest.mocked(loadSettings).mockResolvedValue(settings);
  let answer: (result: ScanResult) => void = () => undefined;
  jest.mocked(scan).mockReturnValue(new Promise<ScanResult>((resolve) => (answer = resolve)));
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Scan'));
  await waitFor(() => expect(scan).toHaveBeenCalled());
  await fireEvent.press(screen.getByLabelText('Galleries'));
  await screen.findByLabelText('Back to the camera');
  await act(async () => answer({ status: 'no_match' }));
  expect(screen.queryByText('No match')).toBeNull();
  await fireEvent.press(screen.getByLabelText('Back to the camera'));
  expect(await screen.findByText('No match')).toBeTruthy();
  await fireEvent.press(screen.getByText('Scan another'));
  expect(await screen.findByLabelText('Scan')).toBeTruthy(); // shown once, not again
});

describe("Android's Back button", () => {
  type BackListener = Parameters<typeof BackHandler.addEventListener>[1];
  let handlers: BackListener[] = [];
  /** Press Back; true when the app went back a page, false when Android would leave the app. */
  const pressBack = async () => {
    let handled = false;
    await act(async () => {
      // As Android does: the newest listener first, until one handles it.
      handled = [...handlers].reverse().some((handler) => handler({} as Parameters<BackListener>[0]));
    });
    return handled;
  };

  beforeEach(() => {
    handlers = [];
    jest.spyOn(BackHandler, 'addEventListener').mockImplementation((_event, handler) => {
      handlers.push(handler);
      return {
        remove: () => {
          handlers = handlers.filter((other) => other !== handler);
        },
      };
    });
    jest.mocked(loadSettings).mockResolvedValue(settings);
  });
  afterEach(() => jest.mocked(BackHandler.addEventListener).mockRestore());

  it('goes from an upload back through the gallery and the map to the camera, then leaves the app', async () => {
    const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.08, longitude: 80.27, has_events: true };
    const show = { id: 7, name: 'Kolam and Form', description: null, starts_on: '2099-11-20', ends_on: '2099-11-22', artwork_count: 0 };
    const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
    globalThis.fetch = jest.fn(async (url: string) => reply(url.endsWith('/events') ? { gallery: abc, events: [show] } : { galleries: [abc] })) as unknown as typeof fetch;
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Galleries'));
    await fireEvent.press(await screen.findByLabelText('Gallery ABC, Chennai, has events'));
    await fireEvent.press(await screen.findByText('Add artworks'));
    expect(await screen.findByLabelText('Back to the gallery')).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Back to the map')).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Back to the camera')).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(await pressBack()).toBe(false);
  });

  it('goes from a result back to the camera', async () => {
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    await waitFor(() => expect(screen.queryByLabelText('Scan')).toBeNull());
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
  });

  it('goes from a picked artwork back to the choices, then to the camera', async () => {
    const sample = DEV_SAMPLES.map((one) => one.result).find((one) => one.status === 'candidates');
    if (sample?.status !== 'candidates') throw new Error('no sample with choices');
    jest.mocked(scan).mockResolvedValue(sample);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    await fireEvent.press((await screen.findAllByText(sample.candidates[0].artwork.title))[0]);
    expect(await screen.findByText('Back to the choices')).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(screen.queryByText('Back to the choices')).toBeNull();
    expect(screen.getByText(sample.candidates[1].artwork.title)).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
  });

  it('an upload that finishes after going back does not change the page', async () => {
    const abc = { id: 1, name: 'Gallery ABC', city: 'Chennai', latitude: 13.08, longitude: 80.27, has_events: true };
    const show = { id: 7, name: 'Kolam and Form', description: null, starts_on: '2099-11-20', ends_on: '2099-11-22', artwork_count: 0 };
    const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
    globalThis.fetch = jest.fn(async (url: string) => reply(url.endsWith('/events') ? { gallery: abc, events: [show] } : { galleries: [abc] })) as unknown as typeof fetch;
    let finish: (saved: number) => void = () => undefined;
    jest.mocked(uploadArtworks).mockClear();
    jest.mocked(uploadArtworks).mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Galleries'));
    await fireEvent.press(await screen.findByLabelText('Gallery ABC, Chennai, has events'));
    await fireEvent.press(await screen.findByText('Add artworks'));
    await fireEvent.press(await screen.findByText('Choose photos'));
    await fireEvent.changeText(await screen.findByLabelText('Title for photo 1'), 'Dusk');
    await fireEvent.changeText(screen.getByLabelText('Artist for photo 1'), 'R. Kumar');
    await fireEvent.changeText(screen.getByLabelText('Medium for photo 1'), 'Oil');
    await fireEvent.press(screen.getByRole('checkbox'));
    // Not awaited here: the press ends only when the upload does.
    const saving = fireEvent.press(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(uploadArtworks).toHaveBeenCalled());
    for (let page = 0; page < 3; page++) await pressBack(); // the gallery, the map, the camera
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    await act(async () => {
      finish(1);
      await saving;
    });
    expect(screen.getByLabelText('Scan')).toBeTruthy();
  });

  it('goes from Settings back to the camera without saving', async () => {
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Settings'));
    expect(await screen.findByText('Connected to ArtLens.')).toBeTruthy();
    expect(await pressBack()).toBe(true);
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(saveSettings).not.toHaveBeenCalled();
  });

  it('leaves the app from Settings on first use, when there is no camera to go back to', async () => {
    jest.mocked(loadSettings).mockResolvedValue(null);
    await render(<App />);
    expect(await screen.findByLabelText('API address')).toBeTruthy();
    expect(screen.queryByLabelText('Back to the camera')).toBeNull();
    expect(await pressBack()).toBe(false);
  });

  it('listens once, and stops when the app closes', async () => {
    const app = await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Settings'));
    expect(handlers).toHaveLength(1);
    await app.unmount();
    expect(handlers).toHaveLength(0);
  });
});

describe('Sticky Lens (#376)', () => {
  const sample = DEV_SAMPLES.find((one) => one.name === 'Match')!.result as Extract<ScanResult, { status: 'match' }>;
  const shown: ScanResult = { ...sample, artwork: { ...sample.artwork, id: 'aic:1', title: 'The labelled artwork' } };
  beforeEach(() => {
    mockFeatures.stickyLens = true;
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(scan).mockReset();
  });

  it('after a match, stays on the camera with the label; Details opens the result, and back to scanning drops it', async () => {
    jest.mocked(scan).mockResolvedValue(shown);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
    expect(screen.getByText('The labelled artwork')).toBeTruthy();
    expect(screen.queryByText('Scan another')).toBeNull();
    await fireEvent.press(screen.getByRole('button', { name: 'Details about The labelled artwork' }));
    expect(await screen.findByText('Scan another')).toBeTruthy();
    await fireEvent.press(screen.getByText('Scan another'));
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(screen.queryByTestId('sticky-label')).toBeNull();
  });

  it('a miss still opens the result screen, with no label', async () => {
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('No match')).toBeTruthy();
    expect(screen.queryByTestId('sticky-label')).toBeNull();
  });

  it('a new match replaces the label', async () => {
    jest
      .mocked(scan)
      .mockResolvedValueOnce(shown)
      .mockResolvedValueOnce({ ...shown, artwork: { ...shown.artwork, id: 'aic:2', title: 'The next artwork' } });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('The labelled artwork')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByText('The next artwork')).toBeTruthy();
    expect(screen.queryByText('The labelled artwork')).toBeNull();
  });

  it('in Auto, the label goes once the artwork leaves the frame, and scanning carries on', async () => {
    jest.mocked(scan).mockResolvedValue(shown);
    mockAuto.detection = { x: 0.1, y: 0.4, width: 0.8, height: 0.4, score: 1 };
    const view = await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Auto' }));
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
    mockAuto.missing = true;
    await view.rerender(<App />);
    await waitFor(() => expect(screen.queryByTestId('sticky-label')).toBeNull());
    expect(screen.getByLabelText('Scan')).toBeTruthy();
    // Cleared in the app too: the next match of the same artwork labels it again.
    mockAuto.missing = false;
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
  });

  it('a failed scan drops the old label, so the error is not read as its answer', async () => {
    mockQueue.enabled = false;
    jest.mocked(scan).mockResolvedValueOnce(shown).mockRejectedValueOnce(new ScanError('No connection to ArtLens.', true));
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByText('No connection to ArtLens.')).toBeTruthy();
    expect(screen.queryByTestId('sticky-label')).toBeNull();
  });

  it('leaving the camera for Settings drops the label', async () => {
    jest.mocked(scan).mockResolvedValue(shown);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Settings'));
    await fireEvent.press(await screen.findByLabelText('Advanced'));
    await fireEvent.press(screen.getByText('Save'));
    expect(await screen.findByLabelText('Scan')).toBeTruthy();
    expect(screen.queryByTestId('sticky-label')).toBeNull();
  });

  it('Hands-free re-checking the labelled artwork keeps its label', async () => {
    jest.mocked(scan).mockResolvedValue(shown);
    const view = await render(<App />);
    await fireEvent.press(await screen.findByRole('radio', { name: 'Hands-free' }));
    await fireEvent.press(screen.getByLabelText('Scan'));
    expect(await screen.findByTestId('sticky-label')).toBeTruthy();
    jest.useFakeTimers({ doNotFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'nextTick', 'setImmediate', 'queueMicrotask'] });
    try {
      mockAuto.state = 'perfect'; // still facing the artwork, which never moves
      await view.rerender(<App />);
      await act(async () => {
        jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS + HOLD_MS);
      });
      await waitFor(() => expect(scan).toHaveBeenCalledTimes(2));
      expect(screen.getByTestId('sticky-label')).toBeTruthy();
      expect(screen.getByText('The labelled artwork')).toBeTruthy();
    } finally {
      jest.useRealTimers();
    }
  });
});

describe('Help improve ArtLens (#494)', () => {
  const HELP = 'Help improve ArtLens';
  beforeEach(() => {
    jest.mocked(loadSettings).mockResolvedValue(settings);
    jest.mocked(photosWanted).mockResolvedValue(90);
  });
  afterEach(() => {
    jest.mocked(photosWanted).mockResolvedValue(null);
  });

  it('is offered after a scan without a match', async () => {
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText(HELP)).toBeTruthy();
  });

  it('is not offered for a match', async () => {
    jest.mocked(scan).mockResolvedValue(DEV_SAMPLES[0].result);
    await render(<App />);
    await fireEvent.press(await screen.findByLabelText('Scan'));
    expect(await screen.findByText('Scan another')).toBeTruthy();
    expect(photosWanted).not.toHaveBeenCalled();
  });

  it('is not offered for a scan that waited for signal, as its photo is already deleted', async () => {
    mockQueue.ready = [{ id: 'q1', createdAt: 1, result: { status: 'no_match' } }];
    jest.mocked(scan).mockResolvedValue({ status: 'no_match' });
    await render(<App />);
    // Even right after a scan whose photo could be sent.
    await fireEvent.press(await screen.findByLabelText('Scan'));
    await screen.findByText(HELP);
    await fireEvent.press(screen.getByText('Scan another'));
    await fireEvent.press(await screen.findByText('Ready: No match'));
    expect(await screen.findByText('Scan another')).toBeTruthy();
    expect(screen.queryByText(HELP)).toBeNull();
    expect(photosWanted).toHaveBeenCalledTimes(1);
  });
});
