import type { Detection } from './detect';

/** Auto zoom stops here (as a multiple of the normal 1× lens): past it the picture is too soft to match. */
export const AUTO_ZOOM_LIMIT = 4;
/** Auto zoom aims for the artwork to fill this share of the frame's width or height. */
export const AUTO_FILL_GOAL = 0.65;
/** Smaller than this, the artwork is far away: zoom in. */
export const ZOOM_IN_BELOW = 0.45;
/** Larger than this, the artwork is cut off or nearly so: zoom out. */
export const ZOOM_OUT_ABOVE = 0.9;
/** Within this share of the frame's edge, the artwork counts as touching it (the finder ignores the outer 3%). */
export const EDGE_MARGIN = 0.05;
/** A cut-off artwork makes Auto zoom out to at least this share of the current zoom. */
export const EDGE_STEP_OUT = 0.8;
/** One auto zoom decision changes the zoom by at most this factor. */
export const MAX_STEP = 2;
/** Each glide step covers this share of the remaining distance. */
export const GLIDE_STEP = 0.35;
/** Closer than this (as a share of the target), the glide stops. */
export const GLIDE_DONE = 0.02;

export interface ZoomRange {
  min: number;
  max: number;
  /** The zoom value of the normal 1× lens. */
  neutral: number;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/**
 * The zoom range of a camera. On a phone with several lenses, the first lens switch is the normal 1× lens,
 * so lower values (the ultra-wide) show as 0.5× and so on.
 */
export function zoomRange(device: { minZoom: number; maxZoom: number; zoomLensSwitchFactors?: number[] }): ZoomRange {
  const firstSwitch = device.zoomLensSwitchFactors?.[0];
  const neutral = firstSwitch && firstSwitch > device.minZoom ? firstSwitch : device.minZoom;
  return { min: device.minZoom, max: Math.max(device.minZoom, device.maxZoom), neutral };
}

/** The zoom after a two-finger pinch: the zoom at the start of the pinch times how far the fingers spread. */
export function pinchZoom(start: number, scale: number, range: ZoomRange): number {
  if (!Number.isFinite(scale) || scale <= 0) return start;
  return clamp(start * scale, range.min, range.max);
}

/** How much of the frame the artwork fills: the larger of its width share and its height share. Detections are already shares (0–1). */
export function fillOf(detection: Detection): number {
  return Math.max(detection.width, detection.height);
}

function touchesEdge(detection: Detection): boolean {
  return (
    detection.x <= EDGE_MARGIN ||
    detection.y <= EDGE_MARGIN ||
    detection.x + detection.width >= 1 - EDGE_MARGIN ||
    detection.y + detection.height >= 1 - EDGE_MARGIN
  );
}

/**
 * The zoom Auto should move to, or the current zoom when no change is needed.
 * Between the two thresholds it holds still, so the zoom does not pump in and out. With `limit`, it never
 * zooms in past it.
 */
export function autoZoomTarget(current: number, detection: Detection, range: ZoomRange, limit?: number): number {
  const fill = fillOf(detection);
  if (!(fill > 0)) return current;
  const tooSmall = fill < ZOOM_IN_BELOW;
  const tooLarge = fill > ZOOM_OUT_ABOVE || touchesEdge(detection);
  if (!tooSmall && !tooLarge) return current;
  // `limit`: a zoom the artwork recently overflowed at, so zooming back in stays clear of it (no in-out loop).
  const ceiling = Math.max(range.min, Math.min(range.max, range.neutral * AUTO_ZOOM_LIMIT, limit ?? Infinity));
  // Down to the widest lens (0.5× on a multi-lens phone), for an artwork held close or a very large one.
  const floor = Math.min(ceiling, range.min);
  // At most double (or halve) the zoom in one decision, then look again: no overshoot on a rough reading.
  const fillWanted = clamp((current * AUTO_FILL_GOAL) / fill, current / MAX_STEP, current * MAX_STEP);
  // A cut-off artwork looks smaller than it is, so step out by at least this much to see all of it.
  const wanted = tooLarge ? Math.min(fillWanted, current * EDGE_STEP_OUT) : fillWanted;
  const target = clamp(wanted, floor, ceiling);
  // Only zoom in the direction asked for; a clamp must never flip it.
  if (tooSmall) return Math.max(current, target);
  return Math.min(current, target);
}

/** One smooth step from the current zoom toward the target; lands on the target once close. */
export function glideZoom(current: number, target: number): number {
  if (Math.abs(target - current) <= Math.abs(target) * GLIDE_DONE) return target;
  return current + (target - current) * GLIDE_STEP;
}

/** The zoom as people read it: 0.5×, 1.0×, 1.1×, 2.0×. */
export function zoomLabel(zoom: number, range: ZoomRange): string {
  const shown = range.neutral > 0 ? zoom / range.neutral : zoom;
  return `${(Math.round(shown * 10) / 10).toFixed(1)}×`;
}

/**
 * Where a detection lands after the zoom changes by `factor` (new zoom / old zoom): zooming scales the
 * picture about its centre, so the artwork grows (or shrinks) about the centre by the same factor.
 */
export function scaleAboutCentre(detection: Detection, factor: number): Detection {
  if (!(factor > 0) || factor === 1) return detection;
  return {
    x: 0.5 + (detection.x - 0.5) * factor,
    y: 0.5 + (detection.y - 0.5) * factor,
    width: detection.width * factor,
    height: detection.height * factor,
    score: detection.score,
  };
}
