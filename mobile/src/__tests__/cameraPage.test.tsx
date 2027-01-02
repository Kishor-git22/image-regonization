import type { ReactNode } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { AppState, Dimensions, Linking, Platform, StatusBar, StyleSheet, Text } from 'react-native';

import type { StickyArtwork } from '../autoFrame/sticky';
import { features } from '../features';
import { CAMERA_WAIT_MS, CameraScreen } from '../screens/CameraScreen';
import { CONTENT_MAX } from '../theme';

/** What the phone answers; the library's own permission hook runs on top of it. */
const mockPhone = {
  cameraPermissionStatus: 'not-determined',
  requestCameraPermission: jest.fn(async () => false),
  createDeviceFactory: jest.fn(),
};
const mockCamera = { device: undefined as object | undefined };

jest.mock('react-native-vision-camera/src/VisionCamera', () => ({
  get VisionCamera() {
    return mockPhone;
  },
}));
jest.mock('react-native-vision-camera', () => {
  const { View } = jest.requireActual('react-native');
  return {
    useCameraPermission: jest.requireActual('react-native-vision-camera/src/hooks/usePermission').useCameraPermission,
    useCameraDevice: () => mockCamera.device,
    usePhotoOutput: () => ({}),
    get VisionCamera() {
      return mockPhone;
    },
    Camera: () => <View testID="camera" />,
  };
});
jest.mock('../autoFrame/useAutoFrame', () => ({
  useAutoFrame: () => ({ output: {}, state: 'searching', detection: null, frameSize: null, missing: false, rescale: jest.fn(), receive: jest.fn() }),
}));
jest.mock('../features', () => {
  const actual = jest.requireActual('../features');
  return { ...actual, features: { ...actual.features } };
});

const onSettings = jest.fn();
const onGalleries = jest.fn();
const page = (props: { busy?: string; error?: string; banner?: ReactNode; sticky?: StickyArtwork } = {}) => (
  <CameraScreen banner={props.banner} sticky={props.sticky} busy={props.busy ?? null} error={props.error ?? null} onCapture={jest.fn()} onSettings={onSettings} onGalleries={onGalleries} />
);
const barStyle = () => (StatusBar as unknown as { _propsStack: { barStyle?: { value: string } }[] })._propsStack.at(-1)?.barStyle?.value;

let comeBack: (state: string) => void = () => undefined;

beforeEach(() => {
  jest.clearAllMocks();
  mockPhone.cameraPermissionStatus = 'authorized';
  mockPhone.createDeviceFactory.mockResolvedValue({ cameraDevices: [{ position: 'back' }] });
  mockCamera.device = { id: 'back', minZoom: 1, maxZoom: 10 };
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_, listener) => {
    comeBack = listener as (state: string) => void;
    return { remove: jest.fn() };
  });
  jest.spyOn(Linking, 'openSettings').mockResolvedValue(undefined);
  (features as { galleries: boolean }).galleries = true;
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
});

describe('without camera access', () => {
  beforeEach(() => {
    mockPhone.cameraPermissionStatus = 'not-determined';
  });

  it('asks again after a first refusal, and opens the phone settings after a final one', async () => {
    await render(page());
    // Android still allows one more question.
    await fireEvent.press(screen.getByText('Allow camera'));
    expect(mockPhone.requestCameraPermission).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Allow camera')).toBeTruthy();

    mockPhone.requestCameraPermission.mockImplementationOnce(async () => {
      mockPhone.cameraPermissionStatus = 'denied';
      return false;
    });
    await fireEvent.press(screen.getByText('Allow camera'));
    await fireEvent.press(await screen.findByText('Open phone settings'));
    expect(Linking.openSettings).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/camera is blocked for ArtLens/)).toBeTruthy();
    expect(screen.queryByText('Allow camera')).toBeNull();
  });

  it.each([
    ['the phone does not ask any more', async () => false, 1],
    ['there is no screen to ask on', async () => Promise.reject(new Error('No Activity!')), 1],
    [
      'the phone does ask and the visitor agrees',
      async () => {
        mockPhone.cameraPermissionStatus = 'authorized';
        return true;
      },
      0,
    ],
  ])('on Android asks first after a refusal, and opens the settings only if needed: %s', async (_, answer, opened) => {
    jest.replaceProperty(Platform, 'OS', 'android');
    mockPhone.cameraPermissionStatus = 'denied';
    mockPhone.requestCameraPermission.mockImplementationOnce(answer);
    await render(page());
    await fireEvent.press(screen.getByText('Allow camera'));
    await waitFor(() => expect(mockPhone.requestCameraPermission).toHaveBeenCalledTimes(1));
    expect(Linking.openSettings).toHaveBeenCalledTimes(opened);
    expect(!!screen.queryByLabelText('Scan')).toBe(!opened);
  });

  it('does not send visitors to settings that cannot lift a phone rule', async () => {
    mockPhone.cameraPermissionStatus = 'restricted';
    await render(page());
    expect(screen.getByText(/switched off on this phone/)).toBeTruthy();
    expect(screen.queryByText('Open phone settings')).toBeNull();
    expect(screen.queryByText('Allow camera')).toBeNull();
  });

  it('opens the camera by itself when the visitor comes back with it allowed', async () => {
    mockPhone.cameraPermissionStatus = 'denied';
    await render(page());
    mockPhone.cameraPermissionStatus = 'authorized';
    await act(async () => comeBack('active'));
    expect(screen.getByLabelText('Scan')).toBeTruthy();
  });

  it('still leads to the galleries and Settings', async () => {
    await render(page());
    await fireEvent.press(screen.getByText('Gallery'));
    await fireEvent.press(screen.getByText('Settings'));
    expect(onGalleries).toHaveBeenCalledTimes(1);
    expect(onSettings).toHaveBeenCalledTimes(1);
  });

  it('has no Gallery button when galleries are switched off', async () => {
    (features as { galleries: boolean }).galleries = false;
    await render(page());
    expect(screen.queryByText('Gallery')).toBeNull();
    expect(screen.getByText('Settings')).toBeTruthy();
  });

  it('shows dark clock and icons on its light page, and gives them back to the camera', async () => {
    await render(
      <>
        <StatusBar barStyle="light-content" />
        {page()}
      </>,
    );
    expect(barStyle()).toBe('dark-content');
    mockPhone.cameraPermissionStatus = 'authorized';
    await act(async () => comeBack('active'));
    expect(barStyle()).toBe('light-content');
  });
});

describe('while the phone reads its list of cameras', () => {
  beforeEach(() => {
    mockCamera.device = undefined;
  });

  it('waits without an error, then shows the camera', async () => {
    const view = await render(page());
    expect(screen.getByLabelText('Starting the camera')).toBeTruthy();
    expect(screen.queryByText('No camera found')).toBeNull();
    mockCamera.device = { id: 'back' };
    await view.rerender(page());
    expect(screen.getByLabelText('Scan')).toBeTruthy();
  });

  it.each([
    ['only holds a front camera', async () => ({ cameraDevices: [{ position: 'front' }] }), 'No camera found'],
    ['cannot be read', async () => Promise.reject(new Error('no camera service')), 'The camera did not start'],
  ])('says what is wrong when the list %s, and still leads on', async (_, answer, title) => {
    mockPhone.createDeviceFactory.mockImplementation(answer);
    await render(page());
    expect(await screen.findByText(title)).toBeTruthy();
    await fireEvent.press(screen.getByText('Gallery'));
    expect(onGalleries).toHaveBeenCalled();
  });

  it('keeps saying that there is no back camera after the wait is over', async () => {
    jest.useFakeTimers();
    mockPhone.createDeviceFactory.mockResolvedValue({ cameraDevices: [{ position: 'front' }] });
    await render(page());
    await act(async () => jest.advanceTimersByTime(CAMERA_WAIT_MS));
    expect(screen.getByText('No camera found')).toBeTruthy();
  });

  it('never waits for ever', async () => {
    jest.useFakeTimers();
    mockPhone.createDeviceFactory.mockReturnValue(new Promise(() => undefined));
    await render(page());
    await act(async () => jest.advanceTimersByTime(CAMERA_WAIT_MS - 1));
    expect(screen.queryByText('The camera did not start')).toBeNull();
    await act(async () => jest.advanceTimersByTime(1));
    expect(screen.getByText('The camera did not start')).toBeTruthy();
  });
});

describe('the hint and the messages', () => {
  const measure = () =>
    fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 344, height: 408 } } });
  const HINT = 'Fit the tall artwork inside the frame';

  it('keeps the hint in one column with the error, where the space above gives way, so neither is cut or covered', async () => {
    jest.spyOn(Dimensions, 'get').mockReturnValue({ width: 360, height: 640, scale: 2, fontScale: 1 });
    await render(page({ error: 'No signal.' }));
    await measure();
    const column = screen.getByTestId('status-area');
    expect(column).toContainElement(screen.getByText(HINT));
    expect(column).toContainElement(screen.getByRole('alert'));
    expect(screen.getByTestId('hint-space')).toHaveStyle({ flexShrink: 1 });
  });

  it('keeps the hint and the zoom below the banner of saved scans', async () => {
    await render(page({ banner: <Text>1 scan is waiting</Text> }));
    await measure();
    await fireEvent(screen.getByTestId('banner'), 'layout', { nativeEvent: { layout: { x: 12, y: 12, width: 320, height: 70 } } });
    expect(screen.getByTestId('hint-space')).toHaveStyle({ minHeight: 82 });
    expect(screen.getByTestId('zoom-level').parent).toHaveStyle({ top: 90 });
  });

  it('on a tablet, keeps its cards in a centred column and the picture at full width', async () => {
    const column = { width: '100%', maxWidth: CONTENT_MAX, alignSelf: 'center' } as const;
    const view = await render(page({ error: 'No signal.' }));
    await measure();
    expect(screen.getByRole('alert')).toHaveStyle(column);
    await view.rerender(page({ busy: 'Preparing the photo…' }));
    expect(screen.getByTestId('status-card')).toHaveStyle(column);
    await view.rerender(page({ sticky: { id: 'met:1', title: 'Dusk', artist: null } }));
    expect(screen.getByTestId('sticky-card')).toHaveStyle(column);
    expect(StyleSheet.flatten(screen.getByTestId('camera-area').props.style)).not.toHaveProperty('maxWidth');
    // Beside the card of waiting scans the picture shows, and takes touches such as a pinch.
    await view.rerender(page({ banner: <Text>1 scan is waiting</Text> }));
    expect(screen.getByTestId('banner').props.pointerEvents).toBe('box-none');
    mockPhone.cameraPermissionStatus = 'not-determined';
    await view.unmount();
    await render(page());
    expect(StyleSheet.flatten(screen.getByTestId('no-camera').props.contentContainerStyle)).toMatchObject(column);
  });

  // Sizes as measured on a 360 x 640 dp phone. The app always passes a banner, which is empty while no scan waits.
  it.each([
    ['large text, portrait', 2, 'Portrait', 353, { width: 69.5, height: 41.5 }, 0, 50 + 28 + 4],
    ['large text, landscape', 2, 'Landscape', 353, { width: 69.5, height: 41.5 }, 0, 61 + 28 + 4],
    ['large text, already below the corner', 2, 'Portrait', 353, { width: 69.5, height: 41.5 }, 90, 12 + 90 + 8],
    ['large text, room above the frame', 2, 'Landscape', 500, { width: 69.5, height: 41.5 }, 0, 20],
    ['normal text', 1, 'Portrait', 408, { width: 45, height: 25 }, 0, 20],
    ['normal text with a saved scan', 1, 'Portrait', 408, { width: 45, height: 25 }, 48, 68],
  ] as const)('keeps the zoom number off the corner of the frame: %s', async (_what, fontScale, shape, height, badge, bannerHeight, top) => {
    jest.spyOn(Dimensions, 'get').mockReturnValue({ width: 360, height: 640, scale: 2, fontScale });
    await render(page({ banner: <Text>1 scan is waiting</Text> }));
    await fireEvent.press(screen.getByRole('radio', { name: shape }));
    await fireEvent(screen.getByTestId('camera-area'), 'layout', { nativeEvent: { layout: { x: 0, y: 0, width: 344, height } } });
    await fireEvent(screen.getByTestId('banner'), 'layout', { nativeEvent: { layout: { x: 12, y: 12, width: 320, height: bannerHeight } } });
    const number = () => screen.getByTestId('zoom-level').parent!;
    await fireEvent(number(), 'layout', { nativeEvent: { layout: { x: 0, y: 20, ...badge } } });
    expect(number()).toHaveStyle({ top });
  });

  it('with large text, an error takes the place of the hint', async () => {
    jest.spyOn(Dimensions, 'get').mockReturnValue({ width: 360, height: 640, scale: 2, fontScale: 2 });
    const view = await render(page({ error: 'No signal.' }));
    await measure();
    expect(screen.queryByText(HINT)).toBeNull();
    // Still mounted, so TalkBack reads the hint when it comes back.
    expect(screen.getByTestId('hint', { includeHiddenElements: true })).toBeTruthy();
    await view.rerender(page());
    expect(screen.getByText(HINT)).toBeTruthy();
  });

  it('shows the waiting message instead of the hint', async () => {
    const view = await render(page({ busy: 'Preparing the photo…' }));
    await measure();
    expect(screen.getByText('Preparing the photo…')).toBeTruthy();
    expect(screen.queryByText(HINT)).toBeNull();
    await view.rerender(page());
    await waitFor(() => expect(screen.getByText(HINT)).toBeTruthy());
  });

  it.each([
    [1, undefined, 1],
    [2, 'wrap', 0],
  ] as const)('at text size %i, the top bar may wrap: %s', async (fontScale, flexWrap, flexShrink) => {
    jest.spyOn(Dimensions, 'get').mockReturnValue({ width: 360, height: 640, scale: 2, fontScale });
    await render(page());
    expect(screen.getByTestId('top-bar')).toHaveStyle({ flexWrap });
    // React Native wraps the row only when the frame shapes keep their width.
    expect(screen.getByLabelText('Frame shape')).toHaveStyle({ flexShrink });
  });
});
