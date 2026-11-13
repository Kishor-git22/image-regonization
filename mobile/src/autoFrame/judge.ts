import type { Rect, Size } from '../photo';
import type { Detection } from './detect';

/**
 * Turns a stream of detections into what the Auto frame shows: where the frame sits, and
 * whether the shot is ready ("perfect"). Pure functions, so they are easy to test.
 */

export type AutoState = 'searching' | 'adjusting' | 'perfect';

/** How many recent detections must agree before the shot counts as steady (~1 s at 5 a second). */
export const STEADY_COUNT = 5;
/** How far (as a share of the frame) the edges may move between detections and still be steady. */
export const STEADY_TOLERANCE = 0.03;
/** The artwork should fill at least this share of the frame area to be "perfect". */
export const MIN_AREA = 0.12;
/** ...and stay this far from the frame's edges, so nothing is cut off. */
export const EDGE_MARGIN = 0.02;
/** Weight of a new detection when smoothing, so the frame glides rather than jumps. */
export const SMOOTHING = 0.2;
/** Changes smaller than this (share of the frame) are ignored, so jitter never moves the frame. */
export const DEADBAND = 0.025;

/** Once the shot is good, the frame holds still unless the artwork moves more than this. */
export const LOCK_RELEASE = 0.08;
/** Detections the median is taken over. */
export const MEDIAN_OF = 5;

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/** The median of the recent detections, edge by edge, so a single odd reading cannot jerk the frame. */
export function steadyEstimate(history: Detection[]): Detection | null {
  const recent = history.slice(-MEDIAN_OF);
  if (!recent.length) return null;
  const left = median(recent.map((d) => d.x));
  const top = median(recent.map((d) => d.y));
  const right = median(recent.map((d) => d.x + d.width));
  const bottom = median(recent.map((d) => d.y + d.height));
  return { x: left, y: top, width: right - left, height: bottom - top, score: recent[recent.length - 1].score };
}

/**
 * Where the frame should be next: like video stabilisation, it ignores small jitter, glides
 * towards real movement, and, once the shot is good ("locked"), holds still unless the
 * artwork moves clearly.
 */
export function stabilise(previous: Detection | null, estimate: Detection, locked: boolean): Detection {
  if (previous && locked && moved(previous, estimate) < LOCK_RELEASE) return { ...previous, score: estimate.score };
  return smooth(previous, estimate);
}

export function smooth(previous: Detection | null, next: Detection): Detection {
  if (!previous) return next;
  if (moved(previous, next) < DEADBAND) return { ...previous, score: next.score };
  const mix = (a: number, b: number) => a + (b - a) * SMOOTHING;
  return {
    x: mix(previous.x, next.x),
    y: mix(previous.y, next.y),
    width: mix(previous.width, next.width),
    height: mix(previous.height, next.height),
    score: next.score,
  };
}

export function moved(a: Detection, b: Detection): number {
  return Math.max(
    Math.abs(a.x - b.x),
    Math.abs(a.y - b.y),
    Math.abs(a.x + a.width - (b.x + b.width)),
    Math.abs(a.y + a.height - (b.y + b.height)),
  );
}

/** Whether the last STEADY_COUNT detections all agree with the newest one. */
export function isSteady(history: Detection[]): boolean {
  if (history.length < STEADY_COUNT) return false;
  const recent = history.slice(-STEADY_COUNT);
  const latest = recent[recent.length - 1];
  return recent.every((d) => moved(d, latest) <= STEADY_TOLERANCE);
}

export function judge(history: Detection[]): AutoState {
  const latest = history[history.length - 1];
  if (!latest) return 'searching';
  const wellPlaced =
    latest.width * latest.height >= MIN_AREA &&
    latest.x >= EDGE_MARGIN &&
    latest.y >= EDGE_MARGIN &&
    latest.x + latest.width <= 1 - EDGE_MARGIN &&
    latest.y + latest.height <= 1 - EDGE_MARGIN;
  return wellPlaced && isSteady(history) ? 'perfect' : 'adjusting';
}

export function hintForAuto(state: AutoState): string {
  if (state === 'perfect') return 'The frame is perfect, please scan';
  if (state === 'adjusting') return 'Hold steady, fitting the frame to the artwork…';
  return 'Point at the artwork to fit the frame';
}

/**
 * Place a detection (fractions of the camera frame) on the preview. The preview shows the
 * camera frame scaled to cover the view, cutting the edges, so the same scale and offset apply.
 * A small padding keeps the artwork's own edges just inside the frame.
 */
export function toPreview(detection: Detection, frame: Size, view: Size, padding = 0.02): Rect {
  const scale = Math.max(view.width / frame.width, view.height / frame.height);
  const offsetX = (frame.width * scale - view.width) / 2;
  const offsetY = (frame.height * scale - view.height) / 2;
  const padX = detection.width * padding;
  const padY = detection.height * padding;
  const left = Math.max(0, (detection.x - padX) * frame.width * scale - offsetX);
  const top = Math.max(0, (detection.y - padY) * frame.height * scale - offsetY);
  const right = Math.min(view.width, (detection.x + detection.width + padX) * frame.width * scale - offsetX);
  const bottom = Math.min(view.height, (detection.y + detection.height + padY) * frame.height * scale - offsetY);
  return { x: Math.round(left), y: Math.round(top), width: Math.round(right - left), height: Math.round(bottom - top) };
}
