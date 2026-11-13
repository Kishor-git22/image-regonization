import { features } from './features';
import { type Rect, type Size, frameIn } from './photo';

/**
 * Frame shapes the visitor can pick, so the guide matches the artwork: tall for a portrait,
 * wide for a landscape. Switched by EXPO_PUBLIC_FRAME_MODES; off, the single default frame
 * from photo.ts is used. "Auto" fits the frame to the artwork found in the live camera view
 * (see autoFrame/); it is switched separately by EXPO_PUBLIC_AUTO_FRAME.
 */

/** Auto fits the frame and waits for a tap; hands-free also takes the photo by itself. */
export type FrameMode = 'portrait' | 'landscape' | 'auto' | 'hands-free';

export function isAuto(mode: FrameMode): mode is 'auto' | 'hands-free' {
  return mode === 'auto' || mode === 'hands-free';
}

export const FRAME_MODES: { mode: FrameMode; label: string }[] = [
  { mode: 'portrait', label: 'Portrait' },
  { mode: 'landscape', label: 'Landscape' },
  { mode: 'auto', label: 'Auto' },
  { mode: 'hands-free', label: 'Hands-free' },
];

/** The shapes on offer: Auto only when its switch is on. */
export function frameModeOptions(): { mode: FrameMode; label: string }[] {
  return FRAME_MODES.filter((option) => {
    if (option.mode === 'auto') return features.autoFrame;
    if (option.mode === 'hands-free') return features.autoFrame && features.autoCapture;
    return true;
  });
}

/** Width over height of each frame shape: the common proportions of paintings. */
const ASPECT: Record<'portrait' | 'landscape', number> = { portrait: 3 / 4, landscape: 4 / 3 };
/** Most of the preview a frame may use, leaving room for the buttons and the hint. */
const MAX_WIDTH = 0.9;
const MAX_HEIGHT = 0.72;

/** The largest frame of the chosen shape that fits the preview, centred. */
export function frameFor(view: Size, mode: 'portrait' | 'landscape'): Rect {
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

/**
 * The frame the camera shows: the chosen shape, or the default one when switched off. In Auto,
 * the frame found around the artwork, or the portrait frame until something is found.
 */
export function currentFrame(view: Size, mode: FrameMode, auto: Rect | null = null): Rect {
  if (!features.frameModes) return frameIn(view);
  if (isAuto(mode)) return auto ?? frameFor(view, 'portrait');
  return frameFor(view, mode);
}

export function hintFor(mode: FrameMode): string {
  if (!features.frameModes) return 'Fit the artwork inside the frame';
  if (isAuto(mode)) return 'Point at the artwork to fit the frame';
  return mode === 'portrait' ? 'Fit the tall artwork inside the frame' : 'Fit the wide artwork inside the frame';
}
