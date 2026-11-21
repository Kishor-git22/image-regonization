import type { FoundRectangle, FrameFinder } from 'artlens-frame-finder';
import { NitroModules } from 'react-native-nitro-modules';

import type { Detection } from './detect';

/**
 * The phone's own rectangle finder (Apple Vision on iOS, OpenCV on Android), or null when this app build does not have it
 * (an older build, or a platform without it): the app then uses its own JavaScript finder.
 */
export function createNativeFinder(): FrameFinder | null {
  try {
    return NitroModules.createHybridObject<FrameFinder>('FrameFinder');
  } catch {
    return null;
  }
}

/** Apple Vision's box (origin at the bottom-left) as our detection (origin at the top-left), clamped to the frame. */
export function fromVision(rect: FoundRectangle): Detection {
  'worklet';
  const left = Math.max(0, Math.min(1, rect.x));
  const right = Math.max(left, Math.min(1, rect.x + rect.width));
  const top = Math.max(0, Math.min(1, 1 - (rect.y + rect.height)));
  const bottom = Math.max(top, Math.min(1, 1 - rect.y));
  return { x: left, y: top, width: right - left, height: bottom - top, score: rect.confidence };
}

/** An OpenCV box (origin at the top-left already) as our detection, clamped to the frame. */
export function fromTopLeft(rect: FoundRectangle): Detection {
  'worklet';
  const left = Math.max(0, Math.min(1, rect.x));
  const top = Math.max(0, Math.min(1, rect.y));
  const right = Math.max(left, Math.min(1, rect.x + rect.width));
  const bottom = Math.max(top, Math.min(1, rect.y + rect.height));
  return { x: left, y: top, width: right - left, height: bottom - top, score: rect.confidence };
}
