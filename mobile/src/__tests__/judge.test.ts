import type { Detection } from '../autoFrame/detect';
import { DEADBAND, LOCK_RELEASE, STEADY_COUNT, hintForAuto, isSteady, judge, smooth, stabilise, steadyEstimate, toPreview } from '../autoFrame/judge';

const art: Detection = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 0.8 };
const shifted = (dx: number): Detection => ({ ...art, x: art.x + dx });

describe('steadiness', () => {
  it('needs enough agreeing detections', () => {
    expect(isSteady(Array(STEADY_COUNT - 1).fill(art))).toBe(false);
    expect(isSteady(Array(STEADY_COUNT).fill(art))).toBe(true);
  });

  it('is not steady while the artwork moves', () => {
    expect(isSteady([art, art, shifted(0.1), art, art])).toBe(false);
    expect(isSteady([shifted(0.2), art, art, art, art, art])).toBe(true); // older movement is forgotten
  });

  it('tolerates tiny wobble', () => {
    expect(isSteady([art, shifted(0.01), art, shifted(-0.01), art])).toBe(true);
  });
});

describe('judging the shot', () => {
  it('searches when nothing is found', () => {
    expect(judge([])).toBe('searching');
  });

  it('is perfect when steady, big enough and not cut off', () => {
    expect(judge(Array(STEADY_COUNT).fill(art))).toBe('perfect');
  });

  it.each([
    ['moving', [art, art, art, art, shifted(0.1)]],
    ['too small', Array(STEADY_COUNT).fill({ ...art, width: 0.2, height: 0.2 })],
    ['cut off on the left', Array(STEADY_COUNT).fill({ ...art, x: 0 })],
    ['cut off at the bottom', Array(STEADY_COUNT).fill({ ...art, height: 0.8 })],
  ])('keeps adjusting when %s', (_why, history) => {
    expect(judge(history as Detection[])).toBe('adjusting');
  });

  it('tells the visitor what to do in each state', () => {
    expect(hintForAuto('perfect')).toBe('The frame is perfect, please scan');
    expect(hintForAuto('adjusting')).toMatch(/Hold steady/);
    expect(hintForAuto('searching')).toMatch(/Point at the artwork/);
  });
});

describe('smoothing', () => {
  it('starts at the first detection', () => {
    expect(smooth(null, art)).toEqual(art);
  });

  it('ignores jitter smaller than the dead band, so the frame stays still', () => {
    const wobble = shifted(DEADBAND / 2);
    expect(smooth(art, wobble)).toEqual({ ...art, score: wobble.score });
  });

  it('follows a real move, but only part of the way at a time', () => {
    const once = smooth(art, shifted(0.2));
    expect(once.x - art.x).toBeLessThan(0.1); // well under half the move per detection
    let frame = art;
    for (let n = 0; n < 15; n += 1) frame = smooth(frame, shifted(0.2));
    expect(frame.x).toBeCloseTo(art.x + 0.2, 1); // but it does get there
  });

  it('glides part of the way towards the next one', () => {
    const next = smooth(art, shifted(0.2));
    expect(next.x).toBeGreaterThan(art.x);
    expect(next.x).toBeLessThan(art.x + 0.2);
  });
});

describe('placing the frame on the preview', () => {
  it('maps exactly when frame and preview have the same shape', () => {
    expect(toPreview(art, { width: 480, height: 640 }, { width: 300, height: 400 }, 0)).toEqual({ x: 60, y: 80, width: 180, height: 240 });
  });

  it('accounts for the preview cutting the camera image to fill a tall screen', () => {
    // 480x640 frame shown in 400x800: scaled by 1.25, 100 px cut from each side.
    expect(toPreview(art, { width: 480, height: 640 }, { width: 400, height: 800 }, 0)).toEqual({ x: 20, y: 160, width: 360, height: 480 });
  });

  it('adds a little padding, but never leaves the preview', () => {
    const edge: Detection = { x: 0, y: 0, width: 1, height: 1, score: 1 };
    expect(toPreview(edge, { width: 480, height: 640 }, { width: 300, height: 400 })).toEqual({ x: 0, y: 0, width: 300, height: 400 });
    const padded = toPreview(art, { width: 480, height: 640 }, { width: 300, height: 400 });
    expect(padded.width).toBeGreaterThan(180);
  });
});

describe('stabilising like video', () => {
  it('takes the median, so one odd reading does not move the frame', () => {
    const outlier = { ...art, x: 0.6, width: 0.3 };
    const estimate = steadyEstimate([art, art, outlier, art, art])!;
    for (const key of ['x', 'y', 'width', 'height'] as const) expect(estimate[key]).toBeCloseTo(art[key], 10);
  });

  it('has nothing to estimate from an empty history', () => {
    expect(steadyEstimate([])).toBeNull();
  });

  it('holds still while locked, unless the artwork moves clearly', () => {
    expect(stabilise(art, shifted(LOCK_RELEASE / 2), true)).toEqual({ ...art, score: art.score });
    expect(stabilise(art, shifted(LOCK_RELEASE * 2), true).x).toBeGreaterThan(art.x);
  });

  it('glides normally when not locked', () => {
    expect(stabilise(art, shifted(0.2), false).x).toBeGreaterThan(art.x);
    expect(stabilise(null, art, false)).toEqual(art);
  });
});
