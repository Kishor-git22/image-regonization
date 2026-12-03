import { useEffect, useRef, useState } from 'react';
import { Animated, Easing } from 'react-native';

import type { AutoState } from './judge';

/**
 * Auto-capture: in Auto, once the frame has been "perfect" for HOLD_MS, take the photo so the
 * visitor need not tap. Switched by EXPO_PUBLIC_AUTO_CAPTURE.
 *
 * - Moving away from "perfect" cancels the countdown.
 * - It fires once per lock: after a capture it waits until the shot stops being perfect
 *   (the visitor points somewhere new) before it can fire again.
 * - It never fires while a scan is already running.
 * - With waitForNewArtwork (the camera reopened after a scan), it does not fire on the artwork
 *   still in view: it first waits for a lock to be found and lost, as when the visitor moves on.
 *   It cannot tell artworks apart, so a visitor who walked to a new one while the result was
 *   showing must move a little (or tap the shutter) before it captures.
 *   It is read once, when the camera opens; changing it later has no effect, and the usual
 *   once-per-lock rule applies (as after a failed scan, which keeps the camera open).
 */

/** How long the shot must stay perfect before the photo is taken. */
export const HOLD_MS = 1000;

export interface AutoCapture {
  /** True while counting down to a capture. */
  counting: boolean;
  /** 0 → 1 over the countdown, for the ring around the shutter. */
  progress: Animated.Value;
}

export function useAutoCapture(options: {
  enabled: boolean;
  state: AutoState;
  busy: boolean;
  onCapture: () => void;
  waitForNewArtwork?: boolean;
}): AutoCapture {
  const { enabled, state, busy, onCapture, waitForNewArtwork = false } = options;
  const [progress] = useState(() => new Animated.Value(0));
  const [counting, setCounting] = useState(false);
  const waitAtStart = useRef(waitForNewArtwork);
  const armed = useRef(!waitForNewArtwork);
  const locked = useRef(false);
  const fire = useRef(onCapture);

  useEffect(() => {
    fire.current = onCapture;
  }, [onCapture]);

  // Re-arm once the shot is no longer perfect, so each lock captures at most once. When waiting for a
  // new artwork, the shot must first have been perfect (the old artwork) before losing it re-arms.
  useEffect(() => {
    if (state === 'perfect') {
      locked.current = true;
    } else if (!waitAtStart.current || locked.current) {
      armed.current = true;
    }
  }, [state]);

  const active = enabled && state === 'perfect' && !busy;

  useEffect(() => {
    if (!active || !armed.current) {
      setCounting(false);
      progress.setValue(0);
      return undefined;
    }
    setCounting(true);
    progress.setValue(0);
    const ring = Animated.timing(progress, { toValue: 1, duration: HOLD_MS, easing: Easing.linear, useNativeDriver: false });
    ring.start();
    const timer = setTimeout(() => {
      armed.current = false;
      setCounting(false);
      fire.current();
    }, HOLD_MS);
    return () => {
      clearTimeout(timer);
      ring.stop();
    };
  }, [active, progress]);

  return { counting, progress };
}
