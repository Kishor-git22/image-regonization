import type { Detection } from '../autoFrame/detect';
import { NO_SMOOTHING, smooth } from '../autoFrame/smooth';

const box = (x: number): Detection => ({ x, y: 0.2, width: 0.5, height: 0.6, score: 0.8 });

describe('smoothing the frame (One Euro filter)', () => {
  it('passes the first reading through unchanged', () => {
    const [, out] = smooth(NO_SMOOTHING, box(0.3), 1000);
    expect(out).toEqual(box(0.3));
  });

  it('calms a shaking frame while the phone is still', () => {
    let state = NO_SMOOTHING;
    let out = box(0.3);
    const shown: number[] = [];
    for (let n = 0; n < 40; n += 1) {
      // The reading jitters by ±1% around 0.3, ten times a second.
      [state, out] = smooth(state, box(0.3 + (n % 2 ? 0.01 : -0.01)), 1000 + n * 100);
      if (n > 20) shown.push(out.x);
    }
    const spread = Math.max(...shown) - Math.min(...shown);
    expect(spread).toBeLessThan(0.01);
  });

  it('follows a real move without lagging far behind', () => {
    let state = NO_SMOOTHING;
    let out = box(0.3);
    [state, out] = smooth(state, box(0.3), 1000);
    for (let n = 1; n <= 10; n += 1) [state, out] = smooth(state, box(0.5), 1000 + n * 100);
    expect(out.x).toBeGreaterThan(0.47);
  });

  it('keeps the size consistent with the edges and the reading’s score', () => {
    let state = NO_SMOOTHING;
    [state] = smooth(state, box(0.3), 1000);
    const [, out] = smooth(state, { x: 0.32, y: 0.22, width: 0.4, height: 0.5, score: 0.5 }, 1100);
    expect(out.width).toBeGreaterThan(0);
    expect(out.height).toBeGreaterThan(0);
    expect(out.score).toBe(0.5);
  });

  it('ignores a reading with no time step', () => {
    let state = NO_SMOOTHING;
    [state] = smooth(state, box(0.3), 1000);
    const [, out] = smooth(state, box(0.6), 1000);
    expect(out).toEqual(box(0.6));
  });
});
