import { act, renderHook } from '@testing-library/react-native';

import type { AutoState } from '../autoFrame/judge';
import { HOLD_MS, useAutoCapture } from '../autoFrame/useAutoCapture';

type Props = { enabled: boolean; state: AutoState; busy: boolean; onCapture: () => void; waitForNewArtwork?: boolean };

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
});
