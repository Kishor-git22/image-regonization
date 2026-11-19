import type { Detection } from '../autoFrame/detect';
import {
  type Hold,
  EDGE_CONFIRM,
  EDGE_THRESHOLD,
  MOVE_CONFIRM,
  MOVE_THRESHOLD,
  NO_HOLD,
  SETTLE_WITHIN,
  STEADY_COUNT,
  hintForAuto,
  hold,
  isSteady,
  judge,
  moved,
  steadyEstimate,
  toPreview,
} from '../autoFrame/judge';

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

/** Feed readings through the hold, returning every frame shown. */
function run(readings: Detection[], start: Hold = NO_HOLD): Detection[] {
  let state = start;
  return readings.map((reading) => {
    state = hold(state, reading);
    return state.frame!;
  });
}

/** Repeatable noise, so the measurements below are the same on every run. */
function noise(seed: number, size: number) {
  let value = seed;
  const uniform = () => {
    value = (value * 1664525 + 1013904223) % 4294967296;
    return value / 4294967296;
  };
  return () => {
    let sum = 0;
    for (let n = 0; n < 6; n += 1) sum += uniform();
    return ((sum - 3) / Math.sqrt(0.5)) * size;
  };
}

describe('holding the frame still', () => {
  it('starts at the first reading', () => {
    expect(hold(NO_HOLD, art)).toEqual({ frame: art, away: 0, edgeAway: 0, following: false });
  });

  it('does not move for wobble below the threshold, however long it lasts', () => {
    // Below both gates: the average edge shift and the largest edge shift.
    const wobble = Math.min(MOVE_THRESHOLD * 1.8, EDGE_THRESHOLD * 0.9);
    const frames = run([art, ...Array(20).fill(shifted(wobble))]);
    for (const frame of frames) expect(frame.x).toBe(art.x);
  });

  it('does not move for a brief jump that comes straight back', () => {
    const blip = Array(MOVE_CONFIRM - 1).fill(shifted(0.2));
    for (const frame of run([art, ...blip, art, art])) expect(frame.x).toBe(art.x);
  });

  it('follows a real move once it has lasted, and catches up fully', () => {
    const frames = run([art, ...Array(40).fill(shifted(0.2))]);
    expect(frames[MOVE_CONFIRM - 1].x).toBe(art.x); // not yet confirmed
    expect(frames[MOVE_CONFIRM].x).toBeGreaterThan(art.x); // confirmed: starts gliding
    expect(Math.abs(frames[frames.length - 1].x - (art.x + 0.2))).toBeLessThanOrEqual(SETTLE_WITHIN); // never stops short
  });

  it('reaches a moved artwork within about half a second (10 readings a second)', () => {
    const frames = run([art, ...Array(30).fill(shifted(0.2))]);
    const caughtUp = frames.findIndex((frame) => Math.abs(frame.x - (art.x + 0.2)) < 0.05);
    expect(caughtUp).toBeGreaterThan(0);
    expect(caughtUp).toBeLessThanOrEqual(10);
  });

  it.each([7, 11, 23, 42, 99, 123, 5, 77, 201, 314])(
    'measured: a still artwork with 3%% detector noise never moves the frame (noise pattern %i, 30 s)',
    (seed) => {
      // 19 Nov 2026. With the same noise the old smoothing drifted up to 3.9% of the screen.
      const wobble = noise(seed, 0.03);
      const still: Detection = {
        x: 0.3,
        y: 0.3,
        width: 0.25,
        height: 0.25,
        score: 0.8,
      };
      let history: Detection[] = [];
      const readings = Array.from({ length: 300 }, () => {
        history = [
          ...history,
          {
            x: still.x + wobble(),
            y: still.y + wobble(),
            width: still.width + wobble(),
            height: still.height + wobble(),
            score: 0.8,
          },
        ].slice(-12);
        return steadyEstimate(history)!;
      });
      const frames = run(readings);
      // After the first two seconds, while the median fills and the first placement settles.
      const settled = frames[20];
      expect(Math.max(...frames.slice(20).map((frame) => moved(settled, frame)))).toBe(0);
    },
  );

  it('follows a small move along one side (7%), which the average alone would miss', () => {
    const frames = run([art, ...Array(30).fill(shifted(0.07))]);
    expect(frames[EDGE_CONFIRM - 1].x).toBe(art.x); // not before it has lasted
    expect(Math.abs(frames[frames.length - 1].x - (art.x + 0.07))).toBeLessThanOrEqual(SETTLE_WITHIN);
  });

  it('follows a smaller real move (10%) too', () => {
    const frames = run([art, ...Array(30).fill(shifted(0.1))]);
    expect(Math.abs(frames[frames.length - 1].x - (art.x + 0.1))).toBeLessThanOrEqual(SETTLE_WITHIN);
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

});
