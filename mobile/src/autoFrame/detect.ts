/**
 * Our own artwork finder for the Auto frame: plain geometry, no model.
 *
 * A framed artwork (or a picture on a screen) has four long, straight edges where the image
 * meets the wall, the frame or the screen border. On a small grey copy of the camera frame,
 * this lists the strongest vertical and horizontal lines, scores every rectangle they form, and
 * keeps the largest one that looks like an artwork (not a keyboard, a browser or a plain wall).
 *
 * These functions run on the camera thread (`'worklet'`) about ten times a second, so they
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
export const MIN_SPAN = 0.15;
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
      const h = data[i - width + 1] + 2 * data[i + 1] + data[i + width + 1] - data[i - width - 1] - 2 * data[i - 1] - data[i + width - 1];
      const v = data[i + width - 1] + 2 * data[i + width] + data[i + width + 1] - data[i - width - 1] - 2 * data[i - width] - data[i - width + 1];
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

/** At most this many candidate lines are kept in each direction (keeps the search cheap on the camera thread). */
export const MAX_LINES = 12;
/** A rectangle's sides must each be edge along at least this share of their length to be a candidate. */
export const MIN_SIDE = 0.6;
/** Brightness spread (0–255) below which a rectangle is plain: a wall, a black screen border. */
export const MIN_DETAIL = 12;
/** A rectangle crossed by this many long horizontal lines inside is a grid (a keyboard, a browser, blinds), not an artwork. */
export const MAX_INNER_LINES = 3;
/** The band between a rectangle and one inside it is plain (a screen border, a mat) when one shade covers this share of it. */
export const MIN_BAND_SHARE = 0.75;
/** A rectangle inside a plain border must cover at least this share of it to be stepped into (not a detail of a painting). */
export const MIN_INNER_AREA = 0.25;
/** At most this many rectangles are judged for artwork-likeness per frame (keeps a cluttered scene cheap). */
export const MAX_JUDGED = 40;
/** A rectangle inside a plain border must have sides at least this clear to be stepped into. */
export const MIN_INNER_SIDE = 0.75;

/**
 * Candidate line positions: where the longest unbroken edge run (in a column, or a row) steps up,
 * strongest first, at most `keep` of them, each run at least `minRun` long.
 */
function candidateLines(
  edges: Uint8Array,
  width: number,
  height: number,
  vertical: boolean,
  from: number,
  to: number,
  minRun: number,
  keep: number,
): number[] {
  'worklet';
  const length = vertical ? height : width;
  const runs = new Float32Array(to + 1);
  for (let p = from; p <= to; p += 1) {
    let run = 0;
    let longest = 0;
    let gap = 0;
    for (let q = 0; q < length; q += 1) {
      const x = vertical ? p : q;
      const y = vertical ? q : p;
      const i = y * width + x;
      const bit = vertical ? 1 : 2;
      const near = vertical
        ? edges[i] & bit || (x > 0 && edges[i - 1] & bit) || (x < width - 1 && edges[i + 1] & bit)
        : edges[i] & bit || (y > 0 && edges[i - width] & bit) || (y < height - 1 && edges[i + width] & bit);
      if (near) {
        run += 1 + gap;
        gap = 0;
        if (run > longest) longest = run;
      } else if (gap < 1 && run > 0) {
        gap += 1; // one missing pixel does not break a line
      } else {
        run = 0;
        gap = 0;
      }
    }
    runs[p] = longest;
  }
  // Where the run steps up or down: a line's edges, even right beside a stronger line (a screen inside a laptop).
  const steps: number[] = [];
  for (let p = from; p <= to; p += 1) {
    if (runs[p] >= minRun && (p === from || p === to || runs[p] > runs[p - 1] || runs[p] > runs[p + 1])) steps.push(p);
  }
  // Strongest first; a weaker step within two pixels of a kept line is the same line.
  steps.sort((a, b) => runs[b] - runs[a]);
  const kept: number[] = [];
  for (let n = 0; n < steps.length && kept.length < keep; n += 1) {
    let near = false;
    for (let k = 0; k < kept.length; k += 1) if (Math.abs(kept[k] - steps[n]) <= 2) near = true;
    if (!near) kept.push(steps[n]);
  }
  return kept;
}

/**
 * How clear one side of a rectangle is (its share of edge), or 0 when it does not reach both corners.
 * A real side reaches both corners; a side borrowed from a shorter line (a screen's top joined to
 * the laptop's sides) stops short of one.
 */
function sideCover(edges: Uint8Array, width: number, height: number, vertical: boolean, at: number, from: number, to: number): number {
  'worklet';
  const end = Math.max(2, Math.round((to - from) / 5));
  const cover = (a: number, b: number) => (vertical ? columnCover(edges, width, at, a, b) : rowCover(edges, width, height, at, a, b));
  // Corners are a little blurred, so an end only has to be mostly clear (real corners measure above 0.8).
  if (cover(from, from + end) < 0.65 || cover(to + 1 - end, to + 1) < 0.65) return 0;
  return cover(from, to + 1);
}

/**
 * How many of a rectangle's sides run on past both of their ends. A real rectangle's sides stop at its
 * corners; one pieced together from different objects (a laptop's sides with its screen's top and bottom)
 * has sides that carry on. One end alone can touch clutter by chance, so both must carry on.
 */
function openSides(edges: Uint8Array, width: number, height: number, left: number, top: number, right: number, bottom: number): number {
  'worklet';
  const reach = 5;
  const longer = 0.8;
  const up = top - reach >= 0;
  const down = bottom + reach < height;
  const back = left - reach >= 0;
  const on = right + reach < width;
  let open = 0;
  for (const x of [left, right]) {
    if (
      up &&
      down &&
      columnCover(edges, width, x, top - reach, top - 1) >= longer &&
      columnCover(edges, width, x, bottom + 2, bottom + reach + 1) >= longer
    ) {
      open += 1;
    }
  }
  for (const y of [top, bottom]) {
    if (
      back &&
      on &&
      rowCover(edges, width, height, y, left - reach, left - 1) >= longer &&
      rowCover(edges, width, height, y, right + 2, right + reach + 1) >= longer
    ) {
      open += 1;
    }
  }
  return open;
}

/**
 * Share of the band between a box and a hole inside it that has one shade (within about 12 levels): near 1 for a
 * screen's black border or a mat, even with a few bars or buttons on it; low for a painting's own colours.
 */
function bandShare(gray: Gray, box: [number, number, number, number], hole: [number, number, number, number]): number {
  'worklet';
  const { data, width } = gray;
  const [left, top, right, bottom] = box;
  const bins = new Uint32Array(32);
  let count = 0;
  for (let y = top + 2; y < bottom - 1; y += 1) {
    for (let x = left + 2; x < right - 1; x += 1) {
      if (x >= hole[0] - 1 && x <= hole[2] + 1 && y >= hole[1] - 1 && y <= hole[3] + 1) continue;
      bins[data[y * width + x] >> 3] += 1;
      count += 1;
    }
  }
  if (count === 0) return 0;
  let best = 0;
  for (let b = 0; b < 32; b += 1) {
    const near = bins[b] + (b > 0 ? bins[b - 1] : 0) + (b < 31 ? bins[b + 1] : 0);
    if (near > best) best = near;
  }
  return best / count;
}

/** Brightness spread (standard deviation) inside a box, skipping an optional hole. */
function spread(gray: Gray, box: [number, number, number, number], hole: [number, number, number, number] | null): number {
  'worklet';
  const { data, width } = gray;
  const [left, top, right, bottom] = box;
  let sum = 0;
  let squares = 0;
  let count = 0;
  for (let y = top + 2; y < bottom - 1; y += 1) {
    for (let x = left + 2; x < right - 1; x += 1) {
      if (hole && x >= hole[0] - 1 && x <= hole[2] + 1 && y >= hole[1] - 1 && y <= hole[3] + 1) continue;
      const v = data[y * width + x];
      sum += v;
      squares += v * v;
      count += 1;
    }
  }
  if (count === 0) return 0;
  const mean = sum / count;
  return Math.sqrt(Math.max(0, squares / count - mean * mean));
}

/**
 * Whether a rectangle looks like an artwork: detailed inside (not a plain wall or a black border),
 * and not crossed by several long horizontal lines (a keyboard's rows, a browser's bars, blinds).
 */
function looksLikeArt(gray: Gray, edges: Uint8Array, box: [number, number, number, number]): boolean {
  'worklet';
  const minDetail = 12; // MIN_DETAIL
  const maxLines = 3; // MAX_INNER_LINES
  if (spread(gray, box, null) < minDetail) return false;
  const [left, top, right, bottom] = box;
  let lines = 0;
  for (let y = top + 3; y < bottom - 2; y += 1) {
    if (rowCover(edges, gray.width, gray.height, y, left, right + 1) > 0.8) {
      lines += 1;
      y += 2; // one thick line counts once
    }
  }
  return lines < maxLines;
}

/**
 * Find the artwork's rectangle in a grey image, or null when there is no clear one.
 *
 * Every rectangle formed by the strongest vertical and horizontal lines is scored. Of those whose four
 * sides are clear and that look like an artwork (not a keyboard, a browser or a plain wall), the largest
 * wins (when none does, there is no frame); when it is only a plain border around another such rectangle (a screen around a picture, a mat
 * around a print), the inner one wins instead. A painted window inside a painting is not set apart by a
 * plain band, so the painting is kept.
 */
export function detectArtwork(gray: Gray): Detection | null {
  'worklet';
  const { width, height } = gray;
  if (width < 16 || height < 16) return null;
  const border = 0.03; // BORDER
  const minSpan = 0.15; // MIN_SPAN
  const minScore = 0.32; // MIN_SCORE
  const maxLines = 12; // MAX_LINES
  const minSide = 0.6; // MIN_SIDE
  const minBandShare = 0.75; // MIN_BAND_SHARE
  const minInnerSide = 0.75; // MIN_INNER_SIDE
  const minInnerArea = 0.25; // MIN_INNER_AREA
  const maxJudged = 40; // MAX_JUDGED
  const edges = edgeMap(gray);
  const marginX = Math.max(1, Math.round(width * border));
  const marginY = Math.max(1, Math.round(height * border));
  const minW = Math.round(width * minSpan);
  const minH = Math.round(height * minSpan);
  const columns = candidateLines(edges, width, height, true, marginX, width - 1 - marginX, Math.round(minH * minSide), maxLines);
  const rows = candidateLines(edges, width, height, false, marginY, height - 1 - marginY, Math.round(minW * minSide), maxLines);
  columns.sort((a, b) => a - b);
  rows.sort((a, b) => a - b);

  // Every rectangle with four clear sides: [left, top, right, bottom, side score, artwork-like (1/0)].
  const found: number[][] = [];
  for (let a = 0; a < columns.length; a += 1) {
    for (let b = a + 1; b < columns.length; b += 1) {
      const left = columns[a];
      const right = columns[b];
      if (right - left < minW) continue;
      for (let c = 0; c < rows.length; c += 1) {
        for (let d = c + 1; d < rows.length; d += 1) {
          const top = rows[c];
          const bottom = rows[d];
          if (bottom - top < minH) continue;
          const score = Math.min(
            sideCover(edges, width, height, true, left, top, bottom),
            sideCover(edges, width, height, true, right, top, bottom),
            sideCover(edges, width, height, false, top, left, right),
            sideCover(edges, width, height, false, bottom, left, right),
          );
          if (score < minSide) continue;
          if (openSides(edges, width, height, left, top, right, bottom) >= 2) continue;
          found.push([left, top, right, bottom, score, 0]);
        }
      }
    }
  }
  if (found.length === 0) return null;
  // Largest first, so the search can stop at the first artwork-like rectangle; each is judged at most once.
  const area = (r: number[]) => (r[2] - r[0]) * (r[3] - r[1]);
  found.sort((a, b) => area(b) - area(a) || b[4] - a[4]);
  // Nearly the same rectangle (every side within 3 px) shares a verdict, so near-copies cost nothing.
  const judged: number[][] = [];
  const artLike = (r: number[]) => {
    if (r[5] !== 0) return r[5] === 1;
    for (let k = 0; k < judged.length; k += 1) {
      const j = judged[k];
      if (Math.abs(j[0] - r[0]) <= 3 && Math.abs(j[1] - r[1]) <= 3 && Math.abs(j[2] - r[2]) <= 3 && Math.abs(j[3] - r[3]) <= 3) {
        r[5] = j[5];
        return r[5] === 1;
      }
    }
    if (judged.length >= maxJudged) return false;
    r[5] = looksLikeArt(gray, edges, [r[0], r[1], r[2], r[3]]) ? 1 : 2;
    judged.push(r);
    return r[5] === 1;
  };
  let best: number[] | null = null;
  for (let n = 0; n < found.length && !best; n += 1) if (artLike(found[n])) best = found[n];
  // Nothing looks like an artwork (a keyboard, a browser, a wall): no frame, rather than a wrong one.
  if (!best) return null;
  // Step inside while the chosen rectangle is only a plain border around a large artwork-like one.
  for (let step = 0; step < 3; step += 1) {
    const outer: number[] = best;
    let inner: number[] | null = null;
    for (let n = 0; n < found.length && !inner; n += 1) {
      const r = found[n];
      const inside = r[0] > outer[0] + 1 && r[1] > outer[1] + 1 && r[2] < outer[2] - 1 && r[3] < outer[3] - 1;
      if (!inside || r[4] < minInnerSide || area(r) < area(outer) * minInnerArea) continue;
      if (!artLike(r)) continue;
      if (bandShare(gray, [outer[0], outer[1], outer[2], outer[3]], [r[0], r[1], r[2], r[3]]) >= minBandShare) inner = r;
    }
    if (!inner) break;
    best = inner;
  }
  if (!best || best[4] < minScore) return null;
  return {
    x: best[0] / width,
    y: best[1] / height,
    width: (best[2] - best[0]) / width,
    height: (best[3] - best[1]) / height,
    score: Math.min(1, best[4]),
  };
}
