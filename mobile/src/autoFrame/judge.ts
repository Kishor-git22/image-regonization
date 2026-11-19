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
/** Once the shot is good, it stays "perfect" unless the artwork moves more than this. */
export const LOCK_RELEASE = 0.08;
/** Detections the median is taken over (about 0.7 s at 10 a second). */
export const MEDIAN_OF = 7;
/**
 * The frame stays where it is until the artwork has really moved: the edges shifted on
 * average by this much (share of the frame)...
 */
export const MOVE_THRESHOLD = 0.05;
/** ...in this many readings in a row (about 0.4 s). Held still, the detector's own wobble never qualifies. */
export const MOVE_CONFIRM = 4;
/**
 * A move along one side only shifts two of the four edges, so the average misses a small one.
 * It is also followed once any edge is this far off (share of the frame)...
 */
export const EDGE_THRESHOLD = 0.07;
/** ...for this many readings in a row (about 0.8 s). */
export const EDGE_CONFIRM = 8;
/** While following a confirmed move, the share of the remaining distance covered per reading. */
export const FOLLOW_GLIDE = 0.35;
/** Once following, the frame glides until every edge is this close, so it never stops short. */
export const SETTLE_WITHIN = 0.02;

/** What the frame shows, and whether it is currently following a confirmed move. */
export interface Hold {
  frame: Detection | null;
  /** Readings in a row whose average edge shift was past MOVE_THRESHOLD. */
  away: number;
  /** Readings in a row with some edge past EDGE_THRESHOLD. */
  edgeAway: number;
  following: boolean;
}

export const NO_HOLD: Hold = { frame: null, away: 0, edgeAway: 0, following: false };

/**
 * Where the frame sits next. Held still, it does not move at all. It follows a move that is
 * large and lasting (MOVE_THRESHOLD for MOVE_CONFIRM readings, or one edge EDGE_THRESHOLD off
 * for EDGE_CONFIRM readings), then glides until every edge has caught up (SETTLE_WITHIN).
 * Measured 19 Nov 2026 on a still artwork with 3% detector noise: the old smoothing drifted up
 * to 3.9% of the screen; this held it still in 10 runs of 30 s, follows a 10-20% move in about
 * 0.7 s and a 7% one-way move in about 1 s.
 */
export function hold(previous: Hold, estimate: Detection): Hold {
  const { frame } = previous;
  if (!frame) return { frame: estimate, away: 0, edgeAway: 0, following: false };
  if (previous.following) {
    // Every edge must have caught up, not just the average.
    if (moved(frame, estimate) <= SETTLE_WITHIN) return { ...NO_HOLD, frame: { ...frame, score: estimate.score } };
    return { frame: glide(frame, estimate), away: 0, edgeAway: 0, following: true };
  }
  const away = shift(frame, estimate) >= MOVE_THRESHOLD ? previous.away + 1 : 0;
  const edgeAway = moved(frame, estimate) >= EDGE_THRESHOLD ? previous.edgeAway + 1 : 0;
  if (away >= MOVE_CONFIRM || edgeAway >= EDGE_CONFIRM) {
    return { frame: glide(frame, estimate), away: 0, edgeAway: 0, following: true };
  }
  return { frame: { ...frame, score: estimate.score }, away, edgeAway, following: false };
}

function glide(frame: Detection, toward: Detection): Detection {
  const mix = (a: number, b: number) => a + (b - a) * FOLLOW_GLIDE;
  return {
    x: mix(frame.x, toward.x),
    y: mix(frame.y, toward.y),
    width: mix(frame.width, toward.width),
    height: mix(frame.height, toward.height),
    score: toward.score,
  };
}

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
  return {
    x: left,
    y: top,
    width: right - left,
    height: bottom - top,
    score: recent[recent.length - 1].score,
  };
}

/** The average shift of the four edges. */
export function shift(a: Detection, b: Detection): number {
  return (
    (Math.abs(a.x - b.x) + Math.abs(a.y - b.y) + Math.abs(a.x + a.width - (b.x + b.width)) + Math.abs(a.y + a.height - (b.y + b.height))) /
    4
  );
}

/** The largest shift of any edge. */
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
  return {
    x: Math.round(left),
    y: Math.round(top),
    width: Math.round(right - left),
    height: Math.round(bottom - top),
  };
}
