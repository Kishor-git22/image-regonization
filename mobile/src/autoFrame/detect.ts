/**
 * Our own artwork finder for the Auto frame: plain geometry, no model.
 *
 * A framed artwork (or a picture on a screen) has four long, straight edges where the image
 * meets the wall, the frame or the screen border. On a small grey copy of the camera frame,
 * this finds the strongest such vertical pair (left, right) and horizontal pair (top, bottom),
 * keeps them only if each runs along most of its side, and reports the rectangle between them.
 *
 * These functions run on the camera thread (`'worklet'`) about five times a second, so they
 * use only plain loops over small typed arrays. That thread is a separate JavaScript runtime
 * which does not see this module's constants, so each worklet repeats the values it needs;
 * the exported constants below are the same values, for the rest of the app and the tests.
 */

export interface Gray {
  data: Uint8Array;
  width: number;
  height: number;
}

/** A found artwork, as fractions (0–1) of the camera frame, plus how sure we are (0–1). */
export interface Detection {
  x: number;
  y: number;
  width: number;
  height: number;
  score: number;
}

/** Width of the grey copy the finder works on: enough for edges, cheap to scan. */
export const WORK_WIDTH = 96;
/** An artwork must span at least this share of the frame in each direction. */
export const MIN_SPAN = 0.25;
/** Each side must be edge along at least this share of its length to count. */
export const MIN_SCORE = 0.32;
/** Edges are ignored this close to the frame border (where the frame itself creates edges). */
export const BORDER = 0.03;

/** Read the brightness plane of a YUV camera frame into a small grey image. */
export function sampleLuma(plane: Uint8Array, width: number, height: number, bytesPerRow: number, target?: number): Gray {
  'worklet';
  const wanted = target ?? 96; // WORK_WIDTH
  const step = Math.max(1, Math.floor(width / wanted));
  const outWidth = Math.floor(width / step);
  const outHeight = Math.floor(height / step);
  const data = new Uint8Array(outWidth * outHeight);
  for (let y = 0; y < outHeight; y += 1) {
    const row = y * step * bytesPerRow;
    for (let x = 0; x < outWidth; x += 1) data[y * outWidth + x] = plane[row + x * step];
  }
  return { data, width: outWidth, height: outHeight };
}

/** For each pixel, whether it lies on a strong vertical edge (bit 1) or horizontal edge (bit 2). */
function edgeMap(gray: Gray): Uint8Array {
  'worklet';
  const { data, width, height } = gray;
  const gx = new Float32Array(width * height);
  const gy = new Float32Array(width * height);
  let total = 0;
  let count = 0;
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const i = y * width + x;
      // Sobel operator.
      const h =
        data[i - width + 1] + 2 * data[i + 1] + data[i + width + 1] - data[i - width - 1] - 2 * data[i - 1] - data[i + width - 1];
      const v =
        data[i + width - 1] + 2 * data[i + width] + data[i + width + 1] - data[i - width - 1] - 2 * data[i - width] - data[i - width + 1];
      gx[i] = Math.abs(h);
      gy[i] = Math.abs(v);
      total += gx[i] + gy[i];
      count += 2;
    }
  }
  // Strong means well above this frame's typical gradient, with a floor for flat scenes.
  const threshold = Math.max(40, (total / Math.max(1, count)) * 2.5);
  const edges = new Uint8Array(width * height);
  for (let i = 0; i < edges.length; i += 1) {
    if (gx[i] > threshold && gx[i] >= gy[i]) edges[i] |= 1;
    if (gy[i] > threshold && gy[i] > gx[i]) edges[i] |= 2;
  }
  return edges;
}

/** Share of rows `[from, to)` in column `x` (±1) that hold a vertical edge. */
function columnCover(edges: Uint8Array, width: number, x: number, from: number, to: number): number {
  'worklet';
  let hit = 0;
  for (let y = from; y < to; y += 1) {
    const i = y * width + x;
    if (edges[i] & 1 || (x > 0 && edges[i - 1] & 1) || (x < width - 1 && edges[i + 1] & 1)) hit += 1;
  }
  return hit / Math.max(1, to - from);
}

/** Share of columns `[from, to)` in row `y` (±1) that hold a horizontal edge. */
function rowCover(edges: Uint8Array, width: number, height: number, y: number, from: number, to: number): number {
  'worklet';
  let hit = 0;
  for (let x = from; x < to; x += 1) {
    const i = y * width + x;
    if (edges[i] & 2 || (y > 0 && edges[i - width] & 2) || (y < height - 1 && edges[i + width] & 2)) hit += 1;
  }
  return hit / Math.max(1, to - from);
}

/**
 * The best pair of lines (low, high) at least `minGap` apart within `[from, to]`, judged by
 * the weaker of the two covers; ties go to the wider pair. Returns [low, high, weaker cover].
 */
function bestPair(covers: Float32Array, from: number, to: number, minGap: number): [number, number, number] {
  'worklet';
  let low = from;
  let high = to;
  let best = -1;
  for (let a = from; a <= to - minGap; a += 1) {
    for (let b = a + minGap; b <= to; b += 1) {
      const weaker = Math.min(covers[a], covers[b]);
      if (weaker > best + 1e-6 || (Math.abs(weaker - best) <= 1e-6 && b - a > high - low)) {
        low = a;
        high = b;
        best = weaker;
      }
    }
  }
  return [low, high, best];
}

/** Find the artwork's rectangle in a grey image, or null when there is no clear one. */
export function detectArtwork(gray: Gray): Detection | null {
  'worklet';
  const { width, height } = gray;
  if (width < 16 || height < 16) return null;
  const border = 0.03; // BORDER
  const minSpan = 0.25; // MIN_SPAN
  const minScore = 0.32; // MIN_SCORE
  const edges = edgeMap(gray);
  const marginX = Math.max(1, Math.round(width * border));
  const marginY = Math.max(1, Math.round(height * border));
  const minW = Math.round(width * minSpan);
  const minH = Math.round(height * minSpan);

  // Start from the whole frame, then let each pair of sides narrow the search for the other:
  // two passes are enough for the lines to settle on the artwork rather than the background.
  let top = marginY;
  let bottom = height - 1 - marginY;
  let left = marginX;
  let right = width - 1 - marginX;
  const columns = new Float32Array(width);
  const rows = new Float32Array(height);
  for (let pass = 0; pass < 2; pass += 1) {
    for (let x = marginX; x < width - marginX; x += 1) columns[x] = columnCover(edges, width, x, top, bottom + 1);
    [left, right] = bestPair(columns, marginX, width - 1 - marginX, minW);
    for (let y = marginY; y < height - marginY; y += 1) rows[y] = rowCover(edges, width, height, y, left, right + 1);
    [top, bottom] = bestPair(rows, marginY, height - 1 - marginY, minH);
  }
  // Re-measure the sides against the final rectangle, so each is judged on its own length.
  const scores = [
    columnCover(edges, width, left, top, bottom + 1),
    columnCover(edges, width, right, top, bottom + 1),
    rowCover(edges, width, height, top, left, right + 1),
    rowCover(edges, width, height, bottom, left, right + 1),
  ];
  const score = Math.min(scores[0], scores[1], scores[2], scores[3]);
  if (score < minScore || right - left < minW || bottom - top < minH) return null;
  return {
    x: left / width,
    y: top / height,
    width: (right - left) / width,
    height: (bottom - top) / height,
    score: Math.min(1, score),
  };
}
