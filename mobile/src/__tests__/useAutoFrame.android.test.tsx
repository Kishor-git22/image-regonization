import { act, renderHook } from '@testing-library/react-native';

import { ANALYSE_EVERY, useAutoFrame } from '../autoFrame/useAutoFrame';

// This test file runs as an Android phone.
jest.mock('react-native', () => {
  const rn = jest.requireActual('react-native');
  rn.Platform.OS = 'android';
  return rn;
});
const mockCamera: { onFrame: null | ((frame: unknown) => void) } = { onFrame: null };
jest.mock('react-native-vision-camera', () => ({
  useFrameOutput: (options: { onFrame: (frame: unknown) => void }) => {
    mockCamera.onFrame = options.onFrame;
    return { kind: 'frames' };
  },
}));
jest.mock('react-native-worklets', () => ({
  createSynchronizable: (initial: number) => {
    let value = initial;
    return { getDirty: () => value, setDirty: (next: number) => (value = next) };
  },
  scheduleOnRN: (fn: (...args: unknown[]) => void, ...args: unknown[]) => fn(...args),
}));
// This app build has the phone's own finder (OpenCV on Android); each test says what it suggests.
const mockFinder = { findRectangles: jest.fn(), findRectanglesInLuma: jest.fn() };
jest.mock('../autoFrame/nativeFinder', () => ({
  ...jest.requireActual('../autoFrame/nativeFinder'),
  // The hook makes its finder when it loads, before this file's variables exist: look the mock up when called.
  createNativeFinder: () => ({
    findRectangles: (...args: unknown[]) => mockFinder.findRectangles(...args),
    findRectanglesInLuma: (...args: unknown[]) => mockFinder.findRectanglesInLuma(...args),
  }),
}));

/** A 480x640 frame: a detailed painting at 20–80% across and down, on a light wall. */
function fakeFrame() {
  const width = 480;
  const height = 640;
  const plane = new Uint8Array(width * height).fill(170);
  for (let y = 128; y < 512; y += 1) for (let x = 96; x < 384; x += 1) plane[y * width + x] = 40 + ((x * 7 + y * 3) % 50);
  return {
    width,
    height,
    plane,
    orientation: 'up',
    dispose: jest.fn(),
    getNativeBuffer: jest.fn(),
    getPlanes: () => [{ width, height, bytesPerRow: width, getPixelBuffer: () => plane.buffer }],
  };
}

async function analyse(frame: ReturnType<typeof fakeFrame>) {
  await act(async () => mockCamera.onFrame!(frame));
  for (let n = 1; n < ANALYSE_EVERY; n += 1) await act(async () => mockCamera.onFrame!(fakeFrame()));
}

beforeEach(() => {
  mockFinder.findRectangles.mockReset();
  mockFinder.findRectanglesInLuma.mockReset();
});

it('gives the brightness plane to OpenCV and takes its boxes as they are (origin top-left)', async () => {
  mockFinder.findRectanglesInLuma.mockReturnValue([{ x: 0.2, y: 0.2, width: 0.6, height: 0.6, confidence: 0.9 }]);
  const { result } = await renderHook(() => useAutoFrame());
  const frame = fakeFrame();
  await analyse(frame);
  expect(mockFinder.findRectanglesInLuma).toHaveBeenCalledWith(frame.plane.buffer, 480, 640, 480);
  // Not the iOS path: the frame's own buffer is never asked for.
  expect(mockFinder.findRectangles).not.toHaveBeenCalled();
  expect(frame.getNativeBuffer).not.toHaveBeenCalled();
  expect(frame.dispose).toHaveBeenCalledTimes(1);
  const found = result.current.detection!;
  expect(found.x).toBeCloseTo(0.2, 1);
  expect(found.y).toBeCloseTo(0.2, 1);
});

it('falls back to its own finder when OpenCV fails on a frame', async () => {
  mockFinder.findRectanglesInLuma.mockImplementation(() => {
    throw new Error('OpenCV could not read this frame');
  });
  const { result } = await renderHook(() => useAutoFrame());
  const frame = fakeFrame();
  await analyse(frame);
  expect(frame.dispose).toHaveBeenCalledTimes(1);
  expect(result.current.detection!.x).toBeCloseTo(0.2, 1);
});
