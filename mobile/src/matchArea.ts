/**
 * The part of the artwork the photo showed, as four corners in fractions of the artwork
 * image (0 to 1 across and down). Used to outline it on the result image.
 */

export type Point = [number, number];
export type Area = [Point, Point, Point, Point];
export type Rect = { x: number; y: number; width: number; height: number };

/** Corners further outside the artwork than this are a broken answer, not a wide shot. */
const LIMIT = 3;
/** A corner this far inside an edge means the photo cut that part of the artwork off. */
const MARGIN = 0.03;

/** Four finite corners, or null. Nothing from the network is trusted. */
export function readArea(value: unknown): Area | null {
  if (!Array.isArray(value) || value.length !== 4) return null;
  const points = value.map((point) =>
    Array.isArray(point) && point.length === 2 && point.every((n) => typeof n === 'number' && Number.isFinite(n) && Math.abs(n) <= LIMIT)
      ? ([point[0], point[1]] as Point)
      : null,
  );
  return points.every((point) => point !== null) ? (points as Area) : null;
}

/** True when the photo showed only part of the artwork, so an outline tells the visitor something. */
export function isPartial(area: Area): boolean {
  return area.some(([x, y]) => x > MARGIN && x < 1 - MARGIN && y > MARGIN && y < 1 - MARGIN);
}

/** Where an image of the given size sits in a box with resizeMode "contain". */
export function containedRect(box: { width: number; height: number }, image: { width: number; height: number }): Rect {
  if (box.width <= 0 || box.height <= 0 || image.width <= 0 || image.height <= 0) return { x: 0, y: 0, width: 0, height: 0 };
  const scale = Math.min(box.width / image.width, box.height / image.height);
  const width = image.width * scale;
  const height = image.height * scale;
  return { x: (box.width - width) / 2, y: (box.height - height) / 2, width, height };
}

/** The area's corners in screen points over the shown image, as an SVG points string. */
export function polygonPoints(area: Area, rect: Rect): string {
  return area.map(([x, y]) => `${(rect.x + x * rect.width).toFixed(1)},${(rect.y + y * rect.height).toFixed(1)}`).join(' ');
}
