import { containedRect, isPartial, polygonPoints, readArea } from '../matchArea';

const corner = [
  [0.1, 0.2],
  [0.6, 0.2],
  [0.6, 0.7],
  [0.1, 0.7],
];

describe('reading the area', () => {
  it('keeps four finite corners', () => {
    expect(readArea(corner)).toEqual(corner);
  });

  it.each([
    ['nothing', null],
    ['three corners', corner.slice(0, 3)],
    ['a corner that is text', [['0.1', 0.2], ...corner.slice(1)]],
    ['a corner with three numbers', [[0.1, 0.2, 0.3], ...corner.slice(1)]],
    ['an infinite corner', [[Infinity, 0.2], ...corner.slice(1)]],
    ['a corner far off the artwork', [[10, 0.2], ...corner.slice(1)]],
  ])('refuses %s', (_why, value) => {
    expect(readArea(value)).toBeNull();
  });
});

describe('when to outline', () => {
  it('outlines a photo that showed part of the artwork', () => {
    expect(isPartial(readArea(corner)!)).toBe(true);
  });

  it('does not outline a photo that showed the whole artwork', () => {
    const wide = readArea([
      [-0.2, -0.1],
      [1.2, -0.1],
      [1.2, 1.1],
      [-0.2, 1.1],
    ])!;
    expect(isPartial(wide)).toBe(false);
  });
});

describe('placing it on screen', () => {
  it('finds a wide image letterboxed in a square', () => {
    expect(containedRect({ width: 300, height: 300 }, { width: 600, height: 400 })).toEqual({ x: 0, y: 50, width: 300, height: 200 });
  });

  it('finds a tall image pillarboxed in a square', () => {
    expect(containedRect({ width: 300, height: 300 }, { width: 400, height: 600 })).toEqual({ x: 50, y: 0, width: 200, height: 300 });
  });

  it('gives nothing before the sizes are known', () => {
    expect(containedRect({ width: 0, height: 300 }, { width: 400, height: 600 }).width).toBe(0);
  });

  it('turns fractions into screen points', () => {
    expect(polygonPoints(readArea(corner)!, { x: 0, y: 50, width: 300, height: 200 })).toBe('30.0,90.0 180.0,90.0 180.0,190.0 30.0,190.0');
  });
});
