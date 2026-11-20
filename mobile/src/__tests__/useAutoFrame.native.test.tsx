import { act, renderHook } from '@testing-library/react-native';

import { ANALYSE_EVERY, useAutoFrame } from '../autoFrame/useAutoFrame';

// A stand-in for the camera thread: we hold on to the frame callback and call it ourselves.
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
// This app build has the phone's own finder (Apple Vision); each test says what it suggests.
const mockFinder = { findRectangles: jest.fn() };
jest.mock('../autoFrame/nativeFinder', () => ({
  ...jest.requireActual('../autoFrame/nativeFinder'),
  // The hook makes its finder when it loads, before this file's variables exist: look the mock up when called.
  createNativeFinder: () => ({ findRectangles: (...args: unknown[]) => mockFinder.findRectangles(...args) }),
}));

/** A 480x640 frame: a detailed painting at 20–80% across and down, on a light wall. */
function fakeFrame() {
  const width = 480;
  const height = 640;
  const plane = new Uint8Array(width * height).fill(170);
  for (let y = 128; y < 512; y += 1) for (let x = 96; x < 384; x += 1) plane[y * width + x] = 40 + ((x * 7 + y * 3) % 50);
  const release = jest.fn();
  return {
    width,
    height,
    orientation: 'right',
    dispose: jest.fn(),
    release,
    getNativeBuffer: () => ({ pointer: BigInt(1234), release }),
    getPlanes: () => [{ width, height, bytesPerRow: width, getPixelBuffer: () => plane.buffer }],
  };
}

async function analyse(frame: ReturnType<typeof fakeFrame>) {
  // The hook looks at one frame in ANALYSE_EVERY; the first one is analysed.
  await act(async () => mockCamera.onFrame!(frame));
  for (let n = 1; n < ANALYSE_EVERY; n += 1) await act(async () => mockCamera.onFrame!(fakeFrame()));
}

beforeEach(() => {
  mockFinder.findRectangles.mockReset();
});

it("uses the phone's suggestion (Apple Vision, origin bottom-left) and always releases the frame's buffer", async () => {
  // Vision's box for the painting: x 0.2–0.8, and from the bottom 0.2–0.8 (the same, flipped).
  mockFinder.findRectangles.mockReturnValue([{ x: 0.2, y: 0.2, width: 0.6, height: 0.6, confidence: 0.95 }]);
  const { result } = await renderHook(() => useAutoFrame());
  const frame = fakeFrame();
  await analyse(frame);
  // Read as the buffer is ('up'), like the grey copy the checks use, whatever the camera's orientation.
  expect(mockFinder.findRectangles).toHaveBeenCalledWith(BigInt(1234), 'up');
  expect(frame.release).toHaveBeenCalledTimes(1);
  expect(frame.dispose).toHaveBeenCalledTimes(1);
  const found = result.current.detection!;
  expect(found.x).toBeCloseTo(0.2, 1);
  expect(found.y).toBeCloseTo(0.2, 1);
  expect(found.width).toBeCloseTo(0.6, 1);
});

it('falls back to its own finder when none of the suggestions looks like an artwork', async () => {
  // A box on the plain wall below the painting: no detail inside, so not an artwork.
  mockFinder.findRectangles.mockReturnValue([{ x: 0.1, y: 0.0, width: 0.8, height: 0.15, confidence: 0.9 }]);
  const { result } = await renderHook(() => useAutoFrame());
  await analyse(fakeFrame());
  expect(result.current.detection).not.toBeNull();
  expect(result.current.detection!.x).toBeCloseTo(0.2, 1);
});

it("falls back to its own finder, and still releases the buffer, when the phone's finder fails", async () => {
  mockFinder.findRectangles.mockImplementation(() => {
    throw new Error('Vision could not read this frame');
  });
  const { result } = await renderHook(() => useAutoFrame());
  const frame = fakeFrame();
  await analyse(frame);
  expect(frame.release).toHaveBeenCalledTimes(1);
  expect(frame.dispose).toHaveBeenCalledTimes(1);
  expect(result.current.detection!.x).toBeCloseTo(0.2, 1);
});
