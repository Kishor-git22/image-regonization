import type { Detection } from './detect';

/**
 * The One Euro filter (Casiez, Roussel and Vogel, CHI 2012; https://cristal.univ-lille.fr/~casiez/1euro):
 * a low-pass filter whose cutoff rises with speed. A still artwork's frame stops shaking; a moving one
 * follows without lag. Each edge of the frame is filtered on its own.
 */

/** Lowest cutoff, in Hz: lower means a steadier frame when the phone is still. */
export const MIN_CUTOFF = 1;
/** How much speed raises the cutoff: higher means less lag when the phone moves. */
export const BETA = 4;
/** Cutoff for the speed estimate itself, in Hz. */
export const SPEED_CUTOFF = 1;

interface Channel {
  value: number;
  speed: number;
}

export interface Smoother {
  channels: Channel[] | null;
  at: number;
}

export const NO_SMOOTHING: Smoother = { channels: null, at: 0 };

function alpha(cutoff: number, seconds: number): number {
  const tau = 1 / (2 * Math.PI * cutoff);
  return 1 / (1 + tau / seconds);
}

function edges(d: Detection): number[] {
  return [d.x, d.y, d.x + d.width, d.y + d.height];
}

/** Filter one reading taken at `now` (ms). Returns the new state and the smoothed detection. */
export function smooth(state: Smoother, reading: Detection, now: number): [Smoother, Detection] {
  const raw = edges(reading);
  const seconds = (now - state.at) / 1000;
  if (!state.channels || !(seconds > 0)) {
    return [{ channels: raw.map((value) => ({ value, speed: 0 })), at: now }, reading];
  }
  const channels = state.channels.map((before, i) => {
    const speed = before.speed + alpha(SPEED_CUTOFF, seconds) * ((raw[i] - before.value) / seconds - before.speed);
    const cutoff = MIN_CUTOFF + BETA * Math.abs(speed);
    return { value: before.value + alpha(cutoff, seconds) * (raw[i] - before.value), speed };
  });
  const [left, top, right, bottom] = channels.map((c) => c.value);
  return [
    { channels, at: now },
    { x: left, y: top, width: right - left, height: bottom - top, score: reading.score },
  ];
}
