import { useEffect, useState } from 'react';
import { Animated, Easing } from 'react-native';

import type { Rect } from '../photo';

/** How long the frame takes to glide to a new position. */
export const GLIDE_MS = 250;

export interface GlidingRect {
  left: Animated.Value;
  top: Animated.Value;
  width: Animated.Value;
  height: Animated.Value;
}

/**
 * Animated edges that glide (ease out) to each new rectangle instead of jumping, so the frame
 * moves like a stabilised video rather than ticking from one reading to the next.
 */
export function useGlide(rect: Rect): GlidingRect {
  // Created once, starting where the frame first appears.
  const [glide] = useState<GlidingRect>(() => ({
    left: new Animated.Value(rect.x),
    top: new Animated.Value(rect.y),
    width: new Animated.Value(rect.width),
    height: new Animated.Value(rect.height),
  }));

  useEffect(() => {
    const to = (value: Animated.Value, target: number) =>
      Animated.timing(value, { toValue: target, duration: GLIDE_MS, easing: Easing.out(Easing.cubic), useNativeDriver: false });
    const animation = Animated.parallel([
      to(glide.left, rect.x),
      to(glide.top, rect.y),
      to(glide.width, rect.width),
      to(glide.height, rect.height),
    ]);
    animation.start();
    return () => animation.stop();
  }, [glide, rect.x, rect.y, rect.width, rect.height]);

  return glide;
}
