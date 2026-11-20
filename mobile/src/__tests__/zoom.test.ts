import type { Detection } from '../autoFrame/detect';
import { AUTO_ZOOM_LIMIT, autoZoomTarget, fillOf, glideZoom, pinchZoom, scaleAboutCentre, zoomLabel, zoomRange } from '../autoFrame/zoom';

const single = zoomRange({ minZoom: 1, maxZoom: 10 });
/** A phone with ultra-wide, wide and tele lenses: zoom 2 is the normal 1× lens. */
const triple = zoomRange({ minZoom: 1, maxZoom: 30, zoomLensSwitchFactors: [2, 6] });

function centred(share: number): Detection {
  // Detections are shares of the frame (0–1), as the finder reports them.
  return { x: (1 - share) / 2, y: (1 - share) / 2, width: share, height: share, score: 1 };
}

describe('zoomRange', () => {
  it('uses the lowest zoom as 1× on a single-lens camera', () => {
    expect(single).toEqual({ min: 1, max: 10, neutral: 1 });
  });

  it('uses the first lens switch as 1× on a multi-lens camera', () => {
    expect(triple.neutral).toBe(2);
  });
});

describe('pinchZoom', () => {
  it('multiplies the starting zoom by the pinch', () => {
    expect(pinchZoom(2, 1.5, single)).toBe(3);
  });

  it('stays within what the lens can do', () => {
    expect(pinchZoom(2, 100, single)).toBe(10);
    expect(pinchZoom(2, 0.01, single)).toBe(1);
  });

  it('ignores a broken pinch reading', () => {
    expect(pinchZoom(2, 0, single)).toBe(2);
    expect(pinchZoom(2, Number.NaN, single)).toBe(2);
  });
});

describe('autoZoomTarget', () => {
  it('zooms in on a small, far-away artwork', () => {
    // Fills 20%: filling 65% needs 3.25×, but one decision at most doubles; the next look goes the rest of the way.
    expect(autoZoomTarget(1, centred(0.2), single)).toBe(2);
    expect(autoZoomTarget(2, centred(0.4), single)).toBeCloseTo(3.25);
  });

  it('stops at the auto limit for an artwork very far away (about 20 m)', () => {
    expect(autoZoomTarget(2, centred(0.06), single)).toBe(AUTO_ZOOM_LIMIT);
    expect(autoZoomTarget(4, centred(0.06), triple)).toBe(2 * AUTO_ZOOM_LIMIT);
  });

  it('zooms out when the artwork is cut off at an edge', () => {
    const cut: Detection = { x: 0.03, y: 0.3, width: 0.6, height: 0.3, score: 1 };
    expect(autoZoomTarget(3, cut, single)).toBeLessThan(3);
  });

  it('zooms out when the artwork fills almost all of the frame', () => {
    expect(autoZoomTarget(3, centred(0.95), single)).toBeLessThan(3);
  });

  it('holds still in the middle band, so the zoom does not pump', () => {
    expect(autoZoomTarget(2, centred(0.5), single)).toBe(2);
    expect(autoZoomTarget(2, centred(0.85), single)).toBe(2);
  });

  it('zooms out down to the widest lens (0.5×) when the artwork is held close, never further, nor flips direction', () => {
    // At 1× on a multi-lens phone (zoom 2), an artwork filling 95%: out to fit, at most to the ultra-wide (zoom 1).
    expect(autoZoomTarget(2, centred(0.95), triple)).toBeLessThan(2);
    expect(autoZoomTarget(1.1, centred(0.99), triple)).toBe(1);
    // Already past the auto limit after a manual pinch: a small artwork does not pull the zoom back out.
    expect(autoZoomTarget(6, centred(0.2), single)).toBe(6);
  });

  it('measures fill by the longer side', () => {
    expect(fillOf({ x: 0.1, y: 0.1, width: 0.3, height: 0.8, score: 1 })).toBe(0.8);
  });
});

describe('autoZoomTarget with a limit (the artwork overflowed there)', () => {
  it('zooms in only up to the limit', () => {
    expect(autoZoomTarget(1, centred(0.2), single, 1.6)).toBe(1.6);
  });

  it('does not zoom in at all when already at the limit', () => {
    expect(autoZoomTarget(1.6, centred(0.2), single, 1.6)).toBe(1.6);
  });

  it('still zooms out freely', () => {
    expect(autoZoomTarget(1.6, centred(0.95), single, 1.6)).toBeLessThan(1.6);
  });
});

describe('glideZoom', () => {
  it('moves part of the way each step', () => {
    expect(glideZoom(1, 3)).toBeCloseTo(1.7);
  });

  it('lands on the target once close', () => {
    expect(glideZoom(2.99, 3)).toBe(3);
  });
});

describe('zoomLabel', () => {
  it.each([
    [1, single, '1.0×'],
    [1.1, single, '1.1×'],
    [2, single, '2.0×'],
    [1, triple, '0.5×'],
    [3, triple, '1.5×'],
  ])('shows zoom %s as the level people read', (zoom, range, label) => {
    expect(zoomLabel(zoom, range)).toBe(label);
  });
});

describe('scaleAboutCentre', () => {
  it('moves a reading with the zoom: twice the zoom, twice the size about the centre', () => {
    const out = scaleAboutCentre({ x: 0.4, y: 0.3, width: 0.2, height: 0.2, score: 0.7 }, 2);
    expect(out.x).toBeCloseTo(0.3);
    expect(out.y).toBeCloseTo(0.1);
    expect(out.width).toBeCloseTo(0.4);
    expect(out.height).toBeCloseTo(0.4);
    expect(out.score).toBe(0.7);
  });

  it('shrinks it when zooming out, and leaves it alone for no change or a broken factor', () => {
    const d = { x: 0.2, y: 0.2, width: 0.6, height: 0.6, score: 1 };
    expect(scaleAboutCentre(d, 0.5)).toEqual({ x: 0.35, y: 0.35, width: 0.3, height: 0.3, score: 1 });
    expect(scaleAboutCentre(d, 1)).toBe(d);
    expect(scaleAboutCentre(d, 0)).toBe(d);
  });
});
