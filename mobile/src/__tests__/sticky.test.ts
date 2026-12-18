import type { Detection } from '../autoFrame/detect';
import { JUMP, type StickyLabel, follow } from '../autoFrame/sticky';

const artwork = { id: 'met:1', title: 'Wheat Field', artist: 'Vincent van Gogh' };
const box = (x: number, y = 0.2, size = 0.5): Detection => ({ x, y, width: size, height: size, score: 0.9 });
const label = (at: Detection | null): StickyLabel => ({ artwork, at });

describe('Sticky Lens: the label follows the artwork', () => {
  it('moves with the artwork as the phone moves a little', () => {
    const next = follow(label(box(0.2)), box(0.25), false);
    expect(next).toEqual({ artwork, at: box(0.25) });
  });

  it('takes its first place from the first reading', () => {
    expect(follow(label(null), box(0.2), false)).toEqual({ artwork, at: box(0.2) });
  });

  it('keeps its place through a missed reading', () => {
    const before = label(box(0.2));
    expect(follow(before, null, false)).toBe(before);
  });

  it('is unchanged by the same reading again, so nothing redraws', () => {
    const at = box(0.2);
    const before = label(at);
    expect(follow(before, at, false)).toBe(before);
  });

  it('is lost once the artwork has been missing for a while', () => {
    expect(follow(label(box(0.2)), null, true)).toBeNull();
    expect(follow(label(box(0.2)), box(0.2), true)).toBeNull();
  });

  it('is lost when the view jumps to somewhere else', () => {
    expect(follow(label(box(0.1)), box(0.1 + JUMP + 0.01), false)).toBeNull();
  });

  it('follows a move just under the jump', () => {
    expect(follow(label(box(0.1)), box(0.1 + JUMP - 0.01), false)).not.toBeNull();
  });

  it('costs far less than 1 ms per reading', () => {
    let current: StickyLabel | null = label(box(0.2));
    const readings = 20000;
    const started = performance.now();
    for (let i = 0; i < readings && current; i += 1) current = follow(current, box(0.2 + (i % 10) * 0.001), false);
    const perReading = (performance.now() - started) / readings;
    expect(current).not.toBeNull();
    expect(perReading).toBeLessThan(1); // the #301 target; typically a few microseconds
  });
});
