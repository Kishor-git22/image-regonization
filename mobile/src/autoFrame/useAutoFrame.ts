import { useCallback, useMemo, useRef, useState } from 'react';
import { Platform } from 'react-native';
import { type CameraFrameOutput, useFrameOutput } from 'react-native-vision-camera';
import { createSynchronizable, scheduleOnRN } from 'react-native-worklets';

import type { Size } from '../photo';
import { type Detection, detectArtwork, pickArtwork, sampleLuma } from './detect';
import { type AutoState, type Hold, LOCK_RELEASE, NO_HOLD, hold, judge, moved, steadyEstimate } from './judge';
import { createNativeFinder, fromTopLeft, fromVision } from './nativeFinder';
import { NO_SMOOTHING, type Smoother, smooth } from './smooth';
import { scaleAboutCentre } from './zoom';

/** Analyse one camera frame in this many (about 10 a second at 30 fps). */
export const ANALYSE_EVERY = 3;
/** Frames analysed with nothing found before the frame falls back (about 2 s). */
export const LOST_AFTER = 20;
const HISTORY = 12;
/** The phone's own rectangle finder (Apple Vision on iOS, OpenCV on Android), made once; null on builds without it. */
const nativeFinder = createNativeFinder();
/** Android's finder reads the brightness plane; iOS's reads the frame's own buffer. */
const findsInLuma = Platform.OS === 'android';
/** Frames analysed with nothing found before the artwork counts as missing (about half a second). */
export const MISSING_AFTER = 5;

export interface AutoFrame {
  output: CameraFrameOutput;
  state: AutoState;
  detection: Detection | null;
  frameSize: Size | null;
  /** True once nothing has been found for about half a second (too close, or the artwork has left the frame). */
  missing: boolean;
  /** The zoom changed by this factor (new / old): move the remembered readings with it, so nothing lags the zoom. */
  rescale: (factor: number) => void;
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
  const smoother = useRef<Smoother>(NO_SMOOTHING);
  const [missing, setMissing] = useState(false);
  const locked = useRef(false);

  const receive = useCallback((found: Detection | null, width: number, height: number) => {
    setFrameSize((before) => (before && before.width === width && before.height === height ? before : { width, height }));
    if (!found) {
      missed.current += 1;
      if (missed.current === MISSING_AFTER) setMissing(true);
      // A missed reading or two is normal; only a real loss (about 2 s) resets everything.
      if (missed.current >= LOST_AFTER) {
        history.current = [];
        shown.current = NO_HOLD;
        smoother.current = NO_SMOOTHING;
        locked.current = false;
        setDetection(null);
        setState('searching');
      }
      return;
    }
    missed.current = 0;
    setMissing(false);
    history.current = [...history.current, found].slice(-HISTORY);
    // The median removes single bad readings; the One Euro filter then removes the remaining shake.
    const [nextSmoother, estimate] = smooth(smoother.current, steadyEstimate(history.current) ?? found, Date.now());
    smoother.current = nextSmoother;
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

  const rescale = useCallback((factor: number) => {
    if (!(factor > 0) || factor === 1) return;
    history.current = history.current.map((d) => scaleAboutCentre(d, factor));
    const held = shown.current.frame;
    shown.current = { ...shown.current, frame: held ? scaleAboutCentre(held, factor) : null };
    // The filter would pull the frame back towards its old place; start it afresh from the scaled readings.
    smoother.current = NO_SMOOTHING;
    setDetection((before) => (before ? scaleAboutCentre(before, factor) : before));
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
      const luma = plane.getPixelBuffer();
      const gray = sampleLuma(new Uint8Array(luma), plane.width, plane.height, plane.bytesPerRow);
      const width = frame.width;
      const height = frame.height;
      // The phone's finder suggests rectangles; our checks pick the artwork among them. Without it, or
      // when none of its suggestions looks like an artwork, our own finder looks instead.
      let suggested: Detection[] = [];
      if (nativeFinder && findsInLuma) {
        try {
          suggested = nativeFinder.findRectanglesInLuma(luma, plane.width, plane.height, plane.bytesPerRow).map(fromTopLeft);
        } catch {
          suggested = []; // the phone's finder failed on this frame: our own finder looks instead
        }
      } else if (nativeFinder) {
        const buffer = frame.getNativeBuffer();
        try {
          // 'up': read the buffer as it is, like the grey copy above, so both see the same picture.
          suggested = nativeFinder.findRectangles(buffer.pointer, 'up').map(fromVision);
        } catch {
          suggested = []; // the phone's finder failed on this frame: our own finder looks instead
        } finally {
          buffer.release();
        }
      }
      // Released before any checks run: they work on the grey copy, so the camera is never held up.
      frame.dispose();
      const picked = suggested.length > 0 ? pickArtwork(gray, suggested) : null;
      scheduleOnRN(receive, picked ?? detectArtwork(gray), width, height);
    },
  });

  return { output, state, detection, frameSize, missing, rescale, receive };
}
