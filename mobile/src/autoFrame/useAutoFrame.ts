import { useCallback, useMemo, useRef, useState } from 'react';
import { type CameraFrameOutput, useFrameOutput } from 'react-native-vision-camera';
import { createSynchronizable, scheduleOnRN } from 'react-native-worklets';

import type { Size } from '../photo';
import { type Detection, detectArtwork, sampleLuma } from './detect';
import { type AutoState, type Hold, LOCK_RELEASE, NO_HOLD, hold, judge, moved, steadyEstimate } from './judge';

/** Analyse one camera frame in this many (about 10 a second at 30 fps). */
export const ANALYSE_EVERY = 3;
/** Frames analysed with nothing found before the frame falls back (about 2 s). */
export const LOST_AFTER = 20;
const HISTORY = 12;

export interface AutoFrame {
  output: CameraFrameOutput;
  state: AutoState;
  detection: Detection | null;
  frameSize: Size | null;
  /** For tests and the hook: feed one analysed result. */
  receive: (found: Detection | null, width: number, height: number) => void;
}

/**
 * Watches the live camera, finds the artwork on the camera thread with our own detector,
 * and reports a smoothed rectangle and whether the shot is ready. Frames are analysed on the
 * phone and never stored or sent.
 */
export function useAutoFrame(): AutoFrame {
  const [state, setState] = useState<AutoState>('searching');
  const [detection, setDetection] = useState<Detection | null>(null);
  const [frameSize, setFrameSize] = useState<Size | null>(null);
  const history = useRef<Detection[]>([]);
  const shown = useRef<Hold>(NO_HOLD);
  const missed = useRef(0);
  const locked = useRef(false);

  const receive = useCallback((found: Detection | null, width: number, height: number) => {
    setFrameSize((before) => (before && before.width === width && before.height === height ? before : { width, height }));
    if (!found) {
      missed.current += 1;
      // A missed reading or two is normal; only a real loss (about 2 s) resets everything.
      if (missed.current >= LOST_AFTER) {
        history.current = [];
        shown.current = NO_HOLD;
        locked.current = false;
        setDetection(null);
        setState('searching');
      }
      return;
    }
    missed.current = 0;
    history.current = [...history.current, found].slice(-HISTORY);
    const estimate = steadyEstimate(history.current) ?? found;
    const before = shown.current.frame;
    shown.current = hold(shown.current, estimate);
    const next = shown.current.frame ?? estimate;
    if (!before || moved(before, next) > 0) setDetection(next);
    // Hysteresis: once locked, stay locked until the artwork clearly moves.
    const stillThere = locked.current && moved(next, estimate) < LOCK_RELEASE;
    // "Perfect" only while the drawn frame is actually on the artwork.
    const onArtwork = moved(next, estimate) < LOCK_RELEASE;
    const verdict = stillThere ? 'perfect' : onArtwork ? judge(history.current) : 'adjusting';
    locked.current = verdict === 'perfect';
    setState(verdict);
  }, []);

  const counter = useMemo(() => createSynchronizable(0, { fixedType: true }), []);

  const output = useFrameOutput({
    pixelFormat: 'yuv',
    targetResolution: { width: 640, height: 480 },
    enablePhysicalBufferRotation: true,
    dropFramesWhileBusy: true,
    onFrame(frame) {
      'worklet';
      const n = counter.getDirty();
      counter.setDirty(n + 1);
      if (n % ANALYSE_EVERY !== 0) {
        frame.dispose();
        return;
      }
      const plane = frame.getPlanes()[0];
      const gray = sampleLuma(new Uint8Array(plane.getPixelBuffer()), plane.width, plane.height, plane.bytesPerRow);
      const width = frame.width;
      const height = frame.height;
      frame.dispose();
      scheduleOnRN(receive, detectArtwork(gray), width, height);
    },
  });

  return { output, state, detection, frameSize, receive };
}
