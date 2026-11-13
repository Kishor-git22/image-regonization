import { BORDER, type Gray, MIN_SCORE, MIN_SPAN, WORK_WIDTH, detectArtwork, sampleLuma } from '../autoFrame/detect';

/** A small deterministic random source, so every test image is the same each run. */
function random(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) % 4294967296;
    return state / 4294967296;
  };
}

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** A grey wall with gentle noise, and optionally an artwork: a textured block with a dark frame. */
function scene(width: number, height: number, art: Box | null, options: { clutter?: boolean; seed?: number; noise?: number } = {}): Gray {
  const rand = random(options.seed ?? 1);
  const noise = options.noise ?? 6;
  const data = new Uint8Array(width * height);
  for (let i = 0; i < data.length; i += 1) data[i] = 170 + Math.round((rand() - 0.5) * noise);
  if (options.clutter) {
    // Small busy shapes around the room: keys, labels, cables.
    for (let n = 0; n < 40; n += 1) {
      const w = 2 + Math.floor(rand() * 6);
      const h = 2 + Math.floor(rand() * 6);
      const x0 = Math.floor(rand() * (width - w));
      const y0 = Math.floor(rand() * (height - h));
      const shade = Math.floor(rand() * 255);
      for (let y = y0; y < y0 + h; y += 1) for (let x = x0; x < x0 + w; x += 1) data[y * width + x] = shade;
    }
  }
  if (art) {
    const left = Math.round(art.x * width);
    const top = Math.round(art.y * height);
    const right = Math.round((art.x + art.width) * width);
    const bottom = Math.round((art.y + art.height) * height);
    for (let y = top; y < bottom; y += 1) {
      for (let x = left; x < right; x += 1) {
        const onFrame = x - left < 2 || right - x <= 2 || y - top < 2 || bottom - y <= 2;
        // Inside: a soft painted texture, darker than the wall.
        data[y * width + x] = onFrame ? 25 : 90 + Math.round(30 * Math.sin(x / 3) * Math.cos(y / 4));
      }
    }
  }
  return { data, width, height };
}

function expectNear(found: Box, art: Box, tolerance = 0.04) {
  expect(Math.abs(found.x - art.x)).toBeLessThan(tolerance);
  expect(Math.abs(found.y - art.y)).toBeLessThan(tolerance);
  expect(Math.abs(found.width - art.width)).toBeLessThan(tolerance * 2);
  expect(Math.abs(found.height - art.height)).toBeLessThan(tolerance * 2);
}

describe('finding the artwork', () => {
  const portrait = { x: 0.2, y: 0.22, width: 0.6, height: 0.55 };

  it('finds a framed artwork on a plain wall', () => {
    const found = detectArtwork(scene(96, 128, portrait));
    expect(found).not.toBeNull();
    expectNear(found!, portrait);
    expect(found!.score).toBeGreaterThan(0.6);
  });

  it('finds it on a busy background as well', () => {
    const found = detectArtwork(scene(96, 128, portrait, { clutter: true, seed: 7 }));
    expect(found).not.toBeNull();
    expectNear(found!, portrait);
  });

  it('finds a wide artwork off centre', () => {
    const landscape = { x: 0.08, y: 0.3, width: 0.7, height: 0.3 };
    const found = detectArtwork(scene(96, 128, landscape));
    expect(found).not.toBeNull();
    expectNear(found!, landscape);
  });

  it.each([
    ['an empty wall', scene(96, 128, null)],
    ['a noisy wall', scene(96, 128, null, { noise: 40, seed: 3 })],
    ['clutter with no artwork', scene(96, 128, null, { clutter: true, seed: 11 })],
    ['an artwork too small to aim at', scene(96, 128, { x: 0.4, y: 0.4, width: MIN_SPAN / 2, height: MIN_SPAN / 2 })],
    ['an image too small to judge', scene(10, 10, null)],
  ])('finds nothing in %s', (_name, gray) => {
    expect(detectArtwork(gray)).toBeNull();
  });
});

describe('reading a camera frame', () => {
  it('shrinks the brightness plane to the working width, skipping row padding', () => {
    const width = 640;
    const height = 480;
    const bytesPerRow = 704; // real camera rows are often padded
    const plane = new Uint8Array(bytesPerRow * height);
    for (let y = 0; y < height; y += 1) for (let x = 0; x < width; x += 1) plane[y * bytesPerRow + x] = x < width / 2 ? 10 : 200;
    // Padding bytes hold junk that must never be read.
    for (let y = 0; y < height; y += 1) for (let x = width; x < bytesPerRow; x += 1) plane[y * bytesPerRow + x] = 255;
    const gray = sampleLuma(plane, width, height, bytesPerRow);
    expect(gray.width).toBe(Math.floor(width / Math.floor(width / WORK_WIDTH)));
    expect(gray.height).toBe(Math.floor(height / Math.floor(width / WORK_WIDTH)));
    expect(gray.data[0]).toBe(10);
    expect(gray.data[gray.width - 1]).toBe(200);
    expect(Array.from(gray.data).includes(255)).toBe(false);
  });

  it('keeps a frame already smaller than the working width', () => {
    const plane = new Uint8Array(50 * 40).fill(9);
    const gray = sampleLuma(plane, 50, 40, 50);
    expect([gray.width, gray.height]).toEqual([50, 40]);
  });

  it('finds the artwork end to end from a camera-sized frame', () => {
    const art = { x: 0.25, y: 0.2, width: 0.5, height: 0.6 };
    const big = scene(480, 640, art);
    const found = detectArtwork(sampleLuma(big.data, big.width, big.height, big.width));
    expect(found).not.toBeNull();
    expectNear(found!, art);
  });
});

describe('values repeated inside the camera-thread functions', () => {
  // The camera thread cannot see this module's constants, so each worklet repeats them.
  it('match the exported constants', () => {
    const detectSource = detectArtwork.toString();
    for (const value of [MIN_SPAN, MIN_SCORE, BORDER]) expect(detectSource).toContain(String(value));
    expect(sampleLuma.toString()).toContain(String(WORK_WIDTH));
  });

  it('use no default parameters, which the camera thread cannot see', () => {
    // A default parameter would make the function report fewer declared parameters.
    expect(sampleLuma.length).toBe(5);
    expect(detectArtwork.length).toBe(1);
  });
});
