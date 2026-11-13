import { features } from './features';
import { type Rect, type Size, frameIn } from './photo';

/**
 * Frame shapes the visitor can pick, so the guide matches the artwork: tall for a portrait,
 * wide for a landscape. Switched by EXPO_PUBLIC_FRAME_MODES; off, the single default frame
 * from photo.ts is used. "Auto" (fitting the frame to the artwork) is planned for #51 once
 * the app has a development build that can analyse the live camera view.
 */

export type FrameMode = 'portrait' | 'landscape';

export const FRAME_MODES: { mode: FrameMode; label: string }[] = [
  { mode: 'portrait', label: 'Portrait' },
  { mode: 'landscape', label: 'Landscape' },
];

/** Width over height of each frame shape: the common proportions of paintings. */
const ASPECT: Record<FrameMode, number> = { portrait: 3 / 4, landscape: 4 / 3 };
/** Most of the preview a frame may use, leaving room for the buttons and the hint. */
const MAX_WIDTH = 0.9;
const MAX_HEIGHT = 0.72;

/** The largest frame of the chosen shape that fits the preview, centred. */
export function frameFor(view: Size, mode: FrameMode): Rect {
  const aspect = ASPECT[mode];
  let width = view.width * MAX_WIDTH;
  let height = width / aspect;
  if (height > view.height * MAX_HEIGHT) {
    height = view.height * MAX_HEIGHT;
    width = height * aspect;
  }
  width = Math.round(width);
  height = Math.round(height);
  return { x: Math.round((view.width - width) / 2), y: Math.round((view.height - height) / 2), width, height };
}

/** The frame the camera shows: the chosen shape, or the default one when switched off. */
export function currentFrame(view: Size, mode: FrameMode): Rect {
  return features.frameModes ? frameFor(view, mode) : frameIn(view);
}

export function hintFor(mode: FrameMode): string {
  if (!features.frameModes) return 'Fit the artwork inside the frame';
  return mode === 'portrait' ? 'Fit the tall artwork inside the frame' : 'Fit the wide artwork inside the frame';
}
