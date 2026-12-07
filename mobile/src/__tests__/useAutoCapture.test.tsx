import { act, renderHook } from '@testing-library/react-native';

import type { AutoState } from '../autoFrame/judge';
import { HOLD_MS, SAME_ARTWORK_RETRIES, SAME_ARTWORK_WAIT_MS, useAutoCapture } from '../autoFrame/useAutoCapture';

type Props = { enabled: boolean; state: AutoState; busy: boolean; onCapture: () => void; waitForNewArtwork?: boolean; keepWatching?: boolean };

// The first render loads React Native's animation code; on a busy CI machine that alone can pass Jest's 5 s default.
jest.setTimeout(15_000);

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

async function setup(initial: Partial<Props> = {}) {
  const onCapture = jest.fn();
  const props: Props = { enabled: true, state: 'perfect', busy: false, onCapture, ...initial };
  const hook = await renderHook((p: Props) => useAutoCapture(p), { initialProps: props });
  return { ...hook, onCapture, props };
}

it(`takes the photo after the shot has been perfect for ${HOLD_MS} ms`, async () => {
  const { result, onCapture } = await setup();
  expect(result.current.counting).toBe(true);
  await act(async () => jest.advanceTimersByTime(HOLD_MS - 1));
  expect(onCapture).not.toHaveBeenCalled();
  await act(async () => jest.advanceTimersByTime(1));
  expect(onCapture).toHaveBeenCalledTimes(1);
  expect(result.current.counting).toBe(false);
});

it('cancels the countdown when the shot stops being perfect', async () => {
  const { result, rerender, onCapture, props } = await setup();
  await act(async () => jest.advanceTimersByTime(HOLD_MS / 2));
  await rerender({ ...props, state: 'adjusting' });
  expect(result.current.counting).toBe(false);
  await act(async () => jest.advanceTimersByTime(HOLD_MS * 2));
  expect(onCapture).not.toHaveBeenCalled();
});

it('captures once per lock, and again only after pointing somewhere new', async () => {
  const { rerender, onCapture, props } = await setup();
  await act(async () => jest.advanceTimersByTime(HOLD_MS));
  expect(onCapture).toHaveBeenCalledTimes(1);
  // Still perfect on the same artwork: no second photo.
  await rerender({ ...props });
  await act(async () => jest.advanceTimersByTime(HOLD_MS * 3));
  expect(onCapture).toHaveBeenCalledTimes(1);
  // The visitor moves on, then locks onto something again.
  await rerender({ ...props, state: 'searching' });
  await rerender({ ...props, state: 'perfect' });
  await act(async () => jest.advanceTimersByTime(HOLD_MS));
  expect(onCapture).toHaveBeenCalledTimes(2);
});

it.each([
  ['switched off', { enabled: false }],
  ['a scan is already running', { busy: true }],
  ['still adjusting', { state: 'adjusting' as const }],
  ['searching', { state: 'searching' as const }],
])('never fires when %s', async (_why, override) => {
  const { result, onCapture } = await setup(override);
  expect(result.current.counting).toBe(false);
  await act(async () => jest.advanceTimersByTime(HOLD_MS * 3));
  expect(onCapture).not.toHaveBeenCalled();
});

it('uses the latest capture function', async () => {
  const { rerender, props } = await setup();
  const later = jest.fn();
  await rerender({ ...props, onCapture: later });
  await act(async () => jest.advanceTimersByTime(HOLD_MS));
  expect(later).toHaveBeenCalledTimes(1);
});

describe('after a scan (waitForNewArtwork)', () => {
  it('does not capture the artwork still in view when the camera reopens', async () => {
    const { onCapture } = await setup({ waitForNewArtwork: true });
    await act(async () => jest.advanceTimersByTime(HOLD_MS * 3));
    expect(onCapture).not.toHaveBeenCalled();
  });

  it('does not capture after the camera starts up searching and locks onto the same artwork', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true, state: 'searching' });
    await rerender({ ...props, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS * 3));
    expect(onCapture).not.toHaveBeenCalled();
  });

  it('captures once the visitor moves from that artwork to a new one', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true });
    await rerender({ ...props, state: 'searching' });
    await rerender({ ...props, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });

  it('still captures only once per lock after the wait is over', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true });
    await rerender({ ...props, state: 'searching' });
    await rerender({ ...props, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
    await rerender({ ...props });
    await act(async () => jest.advanceTimersByTime(HOLD_MS * 3));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['switched off', { enabled: false }],
    ['busy', { busy: true }],
  ])('counts a lock found and lost while %s as moving on', async (_why, override) => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true, ...override });
    await rerender({ ...props, state: 'searching' });
    await rerender({ ...props, state: 'perfect', enabled: true, busy: false });
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });

  it('is read when the camera opens: switching it on later changes nothing', async () => {
    const { rerender, onCapture, props } = await setup();
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
    // A failed scan keeps the camera open; App then sets waitForNewArtwork. The usual rule still applies.
    await rerender({ ...props, waitForNewArtwork: true, state: 'searching' });
    await rerender({ ...props, waitForNewArtwork: true, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(2);
  });

  it('captures anyway, once, when the shot stays perfect (a screen where the next artwork appears in place)', async () => {
    const { result, onCapture } = await setup({ waitForNewArtwork: true });
    expect(result.current.waiting).toBe(true);
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS - 1));
    expect(onCapture).not.toHaveBeenCalled();
    await act(async () => jest.advanceTimersByTime(1));
    expect(result.current.waiting).toBe(false);
    expect(result.current.counting).toBe(true);
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
    for (let step = 0; step < 6; step += 1) await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });

  it('restarts the wait when the shot moves before it ends', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true, state: 'searching' });
    await rerender({ ...props, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS - 500));
    await rerender({ ...props, state: 'adjusting' });
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS * 2));
    expect(onCapture).not.toHaveBeenCalled();
  });

  it('does not wait-and-capture while a scan is running', async () => {
    const { onCapture } = await setup({ waitForNewArtwork: true, busy: true });
    for (let step = 0; step < 6; step += 1) await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    expect(onCapture).not.toHaveBeenCalled();
  });

  it('with keepWatching, keeps trying every wait while the same artwork stays in view', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true });
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
    // The parent found it was the artwork just shown.
    await rerender({ ...props, busy: true, keepWatching: true });
    await rerender({ ...props, keepWatching: true });
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(2);
  });

  it('is not waiting when the camera opens fresh', async () => {
    const { result } = await setup();
    expect(result.current.waiting).toBe(false);
  });

  it(`stops after ${SAME_ARTWORK_RETRIES} retries of the same artwork, until the shot is lost and found again`, async () => {
    const { rerender, onCapture, props, result } = await setup({ waitForNewArtwork: true });
    const cycle = async () => {
      expect(result.current.waiting).toBe(true); // held by the wait, not counting down
      await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
      await act(async () => jest.advanceTimersByTime(HOLD_MS));
      // The scan runs, comes back the same artwork, and the camera keeps watching.
      await rerender({ ...props, busy: true, keepWatching: true });
      await rerender({ ...props, keepWatching: true });
    };
    for (let step = 0; step < SAME_ARTWORK_RETRIES + 3; step += 1) await cycle();
    expect(onCapture).toHaveBeenCalledTimes(1 + SAME_ARTWORK_RETRIES);
    // The visitor moves on and locks onto something: it captures again.
    await rerender({ ...props, keepWatching: true, state: 'searching' });
    await rerender({ ...props, keepWatching: true, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(2 + SAME_ARTWORK_RETRIES);
  });

  it('starts the retry count again when the shot is lost before the cap', async () => {
    const { rerender, onCapture, props } = await setup({ waitForNewArtwork: true });
    const sameAgain = async () => {
      await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
      await act(async () => jest.advanceTimersByTime(HOLD_MS));
      await rerender({ ...props, busy: true, keepWatching: true });
      await rerender({ ...props, keepWatching: true });
    };
    await sameAgain(); // the capture-anyway
    await sameAgain(); // retry 1
    expect(onCapture).toHaveBeenCalledTimes(2);
    await rerender({ ...props, keepWatching: true, state: 'adjusting' });
    await rerender({ ...props, keepWatching: true, state: 'perfect' });
    await act(async () => jest.advanceTimersByTime(HOLD_MS)); // a new lock captures at once
    await rerender({ ...props, busy: true, keepWatching: true });
    await rerender({ ...props, keepWatching: true });
    for (let step = 0; step < SAME_ARTWORK_RETRIES; step += 1) await sameAgain();
    expect(onCapture).toHaveBeenCalledTimes(3 + SAME_ARTWORK_RETRIES);
  });

  it('with keepWatching on a fresh camera, retries the same artwork after the wait', async () => {
    const { rerender, onCapture, props, result } = await setup();
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
    await rerender({ ...props, busy: true, keepWatching: true });
    await rerender({ ...props, keepWatching: true });
    expect(result.current.waiting).toBe(true);
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    expect(onCapture).toHaveBeenCalledTimes(2);
  });

  it('drops a pending retry when keepWatching is switched off', async () => {
    const { rerender, onCapture, props } = await setup();
    await act(async () => jest.advanceTimersByTime(HOLD_MS));
    await rerender({ ...props, busy: true, keepWatching: true });
    await rerender({ ...props, keepWatching: true });
    await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS - 1));
    await rerender({ ...props, keepWatching: false });
    for (let step = 0; step < 4; step += 1) await act(async () => jest.advanceTimersByTime(SAME_ARTWORK_WAIT_MS));
    expect(onCapture).toHaveBeenCalledTimes(1);
  });
});
