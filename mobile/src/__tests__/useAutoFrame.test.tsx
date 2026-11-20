import { act, renderHook } from '@testing-library/react-native';

import type { Detection } from '../autoFrame/detect';
import { STEADY_COUNT } from '../autoFrame/judge';
import { ANALYSE_EVERY, LOST_AFTER, MISSING_AFTER, useAutoFrame } from '../autoFrame/useAutoFrame';

// A stand-in for the camera thread: we hold on to the frame callback and call it ourselves.
const mockCamera: { options: null | { onFrame: (frame: unknown) => void; pixelFormat: string; enablePhysicalBufferRotation: boolean } } = {
  options: null,
};
jest.mock('react-native-vision-camera', () => ({
  useFrameOutput: (options: never) => {
    mockCamera.options = options;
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

/** A 480x640 camera frame showing a dark framed rectangle on a light wall, or nothing. */
function fakeFrame(withArtwork: boolean) {
  const width = 480;
  const height = 640;
  const plane = new Uint8Array(width * height).fill(170);
  if (withArtwork) {
    for (let y = 128; y < 512; y += 1) for (let x = 96; x < 384; x += 1) plane[y * width + x] = 40 + ((x * 7 + y * 3) % 50); // a painting has detail
  }
  const dispose = jest.fn();
  return {
    width,
    height,
    dispose,
    getPlanes: () => [{ width, height, bytesPerRow: width, getPixelBuffer: () => plane.buffer }],
  };
}

const art: Detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.9 };

beforeEach(() => {
  mockCamera.options = null;
});

it('asks the camera for small, upright brightness frames', async () => {
  await renderHook(() => useAutoFrame());
  expect(mockCamera.options).toMatchObject({ pixelFormat: 'yuv', enablePhysicalBufferRotation: true, dropFramesWhileBusy: true });
});

it(`analyses one frame in ${ANALYSE_EVERY}, and always releases every frame`, async () => {
  const { result } = await renderHook(() => useAutoFrame());
  const frames = Array.from({ length: ANALYSE_EVERY * 2 }, () => fakeFrame(true));
  await act(async () => frames.forEach((frame) => mockCamera.options?.onFrame(frame)));
  expect(frames.every((frame) => frame.dispose.mock.calls.length === 1)).toBe(true);
  expect(result.current.frameSize).toEqual({ width: 480, height: 640 });
  expect(result.current.detection).not.toBeNull();
  expect(result.current.detection!.x).toBeCloseTo(0.2, 1);
});

it('becomes perfect once the artwork has been steady', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  expect(result.current.state).toBe('searching');
  await act(async () => result.current.receive(art, 480, 640));
  expect(result.current.state).toBe('adjusting');
  await act(async () => {
    for (let n = 1; n < STEADY_COUNT; n += 1) result.current.receive(art, 480, 640);
  });
  expect(result.current.state).toBe('perfect');
});

it('keeps the last frame briefly when the artwork is lost, then starts searching again', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => {
    for (let n = 0; n < STEADY_COUNT; n += 1) result.current.receive(art, 480, 640);
  });
  await act(async () => result.current.receive(null, 480, 640));
  expect(result.current.state).toBe('perfect'); // one missed reading does not break the lock
  expect(result.current.detection).not.toBeNull();
  await act(async () => {
    for (let n = 1; n < LOST_AFTER; n += 1) result.current.receive(null, 480, 640);
  });
  expect(result.current.state).toBe('searching');
  expect(result.current.detection).toBeNull();
});

it(`says the artwork is missing after ${MISSING_AFTER} empty readings (too close), and clears once it is seen`, async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => result.current.receive(art, 480, 640));
  expect(result.current.missing).toBe(false);
  await act(async () => {
    for (let n = 0; n < MISSING_AFTER - 1; n += 1) result.current.receive(null, 480, 640);
  });
  expect(result.current.missing).toBe(false);
  await act(async () => result.current.receive(null, 480, 640));
  expect(result.current.missing).toBe(true);
  await act(async () => result.current.receive(art, 480, 640));
  expect(result.current.missing).toBe(false);
});

it('moves the shown frame with the zoom at once, instead of waiting for new readings', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => result.current.receive(art, 480, 640));
  const before = result.current.detection!;
  await act(async () => result.current.rescale(1.5));
  const after = result.current.detection!;
  expect(after.width).toBeCloseTo(before.width * 1.5);
  expect(after.x).toBeCloseTo(0.5 + (before.x - 0.5) * 1.5);
  // The next reading at the new zoom agrees with the moved frame, so nothing jumps back.
  const zoomed = { ...art, x: after.x, y: after.y, width: after.width, height: after.height };
  await act(async () => result.current.receive(zoomed, 480, 640));
  expect(result.current.detection!.x).toBeCloseTo(after.x, 2);
});

it('stays searching when nothing has ever been found', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => result.current.receive(null, 480, 640));
  expect(result.current.state).toBe('searching');
});

it('holds the frame still once locked, even if the readings wobble a little', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => {
    for (let n = 0; n < STEADY_COUNT; n += 1) result.current.receive(art, 480, 640);
  });
  const locked = result.current.detection;
  await act(async () => {
    for (let n = 0; n < 6; n += 1) result.current.receive({ ...art, x: art.x + (n % 2 ? 0.05 : -0.05) }, 480, 640);
  });
  expect(result.current.detection).toEqual(locked);
  expect(result.current.state).toBe('perfect');
});

it('lets go of the lock when the artwork really moves', async () => {
  const { result } = await renderHook(() => useAutoFrame());
  await act(async () => {
    for (let n = 0; n < STEADY_COUNT; n += 1) result.current.receive(art, 480, 640);
  });
  await act(async () => {
    // About 1.2 s: the median has to shift, then the move has to last before the frame follows.
    for (let n = 0; n < 12; n += 1) result.current.receive({ ...art, x: 0.05, width: 0.5 }, 480, 640);
  });
  expect(result.current.detection!.x).toBeLessThan(art.x);
  expect(result.current.state).not.toBe('searching');
});
