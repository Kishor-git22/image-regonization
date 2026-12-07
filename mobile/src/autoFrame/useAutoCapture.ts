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
 *   It cannot tell artworks apart, so if the shot stays perfect for SAME_ARTWORK_WAIT_MS (a screen
 *   or a wall that does not move, where the next artwork appears in the same place) it captures
 *   anyway, once; the parent decides whether that was the same artwork.
 *   It is read once, when the camera opens; changing it later has no effect, and the usual
 *   once-per-lock rule applies (as after a failed scan, which keeps the camera open).
 * - With keepWatching (the parent found the last automatic capture was the artwork just shown),
 *   it keeps trying every SAME_ARTWORK_WAIT_MS while the shot stays perfect, so the next artwork
 *   on a screen is still caught; at most SAME_ARTWORK_RETRIES times, then it waits for the
 *   shot to be lost and found again, so a phone left facing one artwork does not scan forever.
 */

/** How long the shot must stay perfect before the photo is taken. */
export const HOLD_MS = 1000;

/** While waiting for a new artwork, how long a steady perfect shot is held before capturing anyway. */
export const SAME_ARTWORK_WAIT_MS = 3000;

/** How many times in a row it re-tries an artwork that keeps coming back the same. */
export const SAME_ARTWORK_RETRIES = 3;

export interface AutoCapture {
  /** True while counting down to a capture. */
  counting: boolean;
  /** 0 → 1 over the countdown, for the ring around the shutter. */
  progress: Animated.Value;
  /** True while the shot is perfect but it is waiting for a new artwork before capturing. */
  waiting: boolean;
}

export function useAutoCapture(options: {
  enabled: boolean;
  state: AutoState;
  busy: boolean;
  onCapture: () => void;
  waitForNewArtwork?: boolean;
  keepWatching?: boolean;
}): AutoCapture {
  const { enabled, state, busy, onCapture, waitForNewArtwork = false, keepWatching = false } = options;
  const [progress] = useState(() => new Animated.Value(0));
  const [counting, setCounting] = useState(false);
  const waitAtStart = useRef(waitForNewArtwork);
  const armed = useRef(!waitForNewArtwork);
  const locked = useRef(false);
  const fire = useRef(onCapture);
  // The one capture-anyway allowed when the camera opens waiting for a new artwork.
  const waitUsed = useRef(false);
  const retries = useRef(0);
  const [rearmed, setRearmed] = useState(0);
  const [waiting, setWaiting] = useState(false);

  useEffect(() => {
    fire.current = onCapture;
  }, [onCapture]);

  // Re-arm once the shot is no longer perfect, so each lock captures at most once. When waiting for a
  // new artwork, the shot must first have been perfect (the old artwork) before losing it re-arms.
  useEffect(() => {
    if (state === 'perfect') {
      locked.current = true;
      return;
    }
    retries.current = 0;
    if (!waitAtStart.current || locked.current) armed.current = true;
  }, [state]);

  const active = enabled && state === 'perfect' && !busy;

  useEffect(() => {
    if (!active || !armed.current) {
      setCounting(false);
      progress.setValue(0);
      const retry = keepWatching && retries.current < SAME_ARTWORK_RETRIES;
      const mayWait = active && ((waitAtStart.current && !waitUsed.current) || retry);
      setWaiting(active);
      if (!mayWait) return undefined;
      const wait = setTimeout(() => {
        if (waitUsed.current) retries.current += 1;
        waitUsed.current = true;
        armed.current = true;
        setWaiting(false);
        setRearmed((count) => count + 1);
      }, SAME_ARTWORK_WAIT_MS);
      return () => clearTimeout(wait);
    }
    setWaiting(false);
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
  }, [active, progress, keepWatching, rearmed]);

  return { counting, progress, waiting };
}
