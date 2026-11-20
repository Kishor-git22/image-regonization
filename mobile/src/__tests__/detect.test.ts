import {
  BORDER,
  type Gray,
  MAX_INNER_LINES,
  MIN_BAND_SHARE,
  RING_SHARE,
  SAME_DETAIL,
  SAME_MEAN,
  MAX_LINES,
  MIN_INNER_AREA,
  MIN_INNER_SIDE,
  MAX_JUDGED,
  MIN_DETAIL,
  MIN_SIDE,
  MIN_SCORE,
  MIN_SPAN,
  WORK_WIDTH,
  chooseArtwork,
  continuesOutside,
  detectArtwork,
  pickArtwork,
  sampleLuma,
} from '../autoFrame/detect';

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

/** Fill a box of a grey image with one shade, outlined by a darker line, like a laptop body or a screen bezel. */
function block(gray: Gray, box: Box, shade: number, outline: number) {
  const left = Math.round(box.x * gray.width);
  const top = Math.round(box.y * gray.height);
  const right = Math.round((box.x + box.width) * gray.width);
  const bottom = Math.round((box.y + box.height) * gray.height);
  for (let y = top; y < bottom; y += 1) {
    for (let x = left; x < right; x += 1) {
      const edge = x - left < 2 || right - x <= 2 || y - top < 2 || bottom - y <= 2;
      gray.data[y * gray.width + x] = edge ? outline : shade;
    }
  }
}

describe('a far-away artwork', () => {
  it('is still found when small (about 20% of the frame), so Auto can zoom in on it', () => {
    const art = { x: 0.4, y: 0.42, width: 0.2, height: 0.17 };
    const found = detectArtwork(scene(96, 128, art, { clutter: true, seed: 7 }));
    expect(found).not.toBeNull();
    expectNear(found!, art);
  });
});

describe('a picture inside another rectangle', () => {
  it('finds the painting on a laptop screen, not the laptop', () => {
    // The laptop: a light body (lid and keyboard), a black screen, and the painting shown on it.
    const painting = { x: 0.3, y: 0.24, width: 0.4, height: 0.26 };
    const gray = scene(96, 128, painting);
    const withLaptop = scene(96, 128, null);
    block(withLaptop, { x: 0.1, y: 0.12, width: 0.8, height: 0.76 }, 200, 120);
    block(withLaptop, { x: 0.16, y: 0.16, width: 0.68, height: 0.42 }, 15, 5);
    // Copy the painting (from the scene above) onto the screen.
    for (let y = 0; y < gray.height; y += 1) {
      for (let x = 0; x < gray.width; x += 1) {
        const fx = x / gray.width;
        const fy = y / gray.height;
        const inside = fx >= painting.x && fx < painting.x + painting.width && fy >= painting.y && fy < painting.y + painting.height;
        if (inside) withLaptop.data[y * gray.width + x] = gray.data[y * gray.width + x];
      }
    }
    const found = detectArtwork(withLaptop);
    expect(found).not.toBeNull();
    expectNear(found!, painting);
  });

  it('finds the painting on a laptop seen from a few metres, not its keyboard or browser bars', () => {
    const painting = { x: 0.36, y: 0.2, width: 0.3, height: 0.17 };
    const art = scene(96, 128, painting, { seed: 3 });
    const gray = scene(96, 128, null, { clutter: true, seed: 3 });
    // The laptop: a light body, a black screen at the top and the keyboard below it.
    block(gray, { x: 0.22, y: 0.1, width: 0.58, height: 0.62 }, 200, 120);
    block(gray, { x: 0.26, y: 0.12, width: 0.5, height: 0.3 }, 15, 5);
    // Browser bars across the top of the screen.
    for (const y of [0.14, 0.16]) block(gray, { x: 0.27, y, width: 0.48, height: 0.01 }, 230, 230);
    // Keyboard rows: long dark lines across the lower part of the body.
    for (let row = 0; row < 6; row += 1) block(gray, { x: 0.26, y: 0.47 + row * 0.035, width: 0.5, height: 0.012 }, 40, 40);
    for (let y = 0; y < gray.height; y += 1) {
      for (let x = 0; x < gray.width; x += 1) {
        const fx = x / gray.width;
        const fy = y / gray.height;
        const inside = fx >= painting.x && fx < painting.x + painting.width && fy >= painting.y && fy < painting.y + painting.height;
        if (inside) gray.data[y * gray.width + x] = art.data[y * gray.width + x];
      }
    }
    const found = detectArtwork(gray);
    expect(found).not.toBeNull();
    // On the screen, above the keyboard: never the keyboard rows.
    expect(found!.y + found!.height).toBeLessThan(0.45);
    expect(found!.x).toBeGreaterThanOrEqual(0.25);
  });

  it('keeps the whole painting around a large painted window (under half its size)', () => {
    const art = { x: 0.2, y: 0.22, width: 0.6, height: 0.55 };
    const gray = scene(96, 128, art);
    // A sharp, high-contrast window painted in the picture, 40% of its width and height.
    block(gray, { x: 0.38, y: 0.38, width: 0.24, height: 0.22 }, 235, 5);
    const found = detectArtwork(gray);
    expect(found).not.toBeNull();
    expectNear(found!, art);
  });

  it('keeps the whole painting when the shape inside it is small (a window in the picture)', () => {
    const art = { x: 0.2, y: 0.22, width: 0.6, height: 0.55 };
    const gray = scene(96, 128, art);
    // A small, sharp rectangle painted inside the artwork: under the inner-span share, so not a picture of its own.
    block(gray, { x: 0.42, y: 0.42, width: 0.15, height: 0.12 }, 230, 10);
    const found = detectArtwork(gray);
    expect(found).not.toBeNull();
    expectNear(found!, art);
  });
});

describe('things that are not artworks', () => {
  it('finds no frame on a keyboard alone, rather than framing it', () => {
    const gray = scene(96, 128, null, { seed: 5 });
    block(gray, { x: 0.15, y: 0.3, width: 0.7, height: 0.4 }, 200, 120);
    for (let row = 0; row < 6; row += 1) block(gray, { x: 0.18, y: 0.33 + row * 0.055, width: 0.64, height: 0.015 }, 40, 40);
    expect(detectArtwork(gray)).toBeNull();
  });

  it('keeps a near-plain painting whole rather than stepping into a small shape on it', () => {
    const art = { x: 0.15, y: 0.15, width: 0.7, height: 0.7 };
    const gray = scene(96, 128, art);
    // A small, sharp rectangle on the painting, under a quarter of its area.
    block(gray, { x: 0.4, y: 0.4, width: 0.2, height: 0.2 }, 240, 5);
    const found = detectArtwork(gray);
    expect(found).not.toBeNull();
    expectNear(found!, art);
  });
});

describe("choosing among the phone's suggestions", () => {
  it('picks the painting, not the keyboard or the whole laptop', () => {
    const painting = { x: 0.3, y: 0.24, width: 0.4, height: 0.26 };
    const gray = scene(96, 128, painting);
    // The laptop body with keyboard rows below the painting.
    block(gray, { x: 0.15, y: 0.6, width: 0.7, height: 0.3 }, 200, 120);
    for (let row = 0; row < 6; row += 1) block(gray, { x: 0.18, y: 0.63 + row * 0.04, width: 0.64, height: 0.012 }, 40, 40);
    const keyboard = { x: 0.15, y: 0.6, width: 0.7, height: 0.3, score: 0.9 };
    const found = pickArtwork(gray, [keyboard, { ...painting, score: 0.8 }]);
    expect(found).not.toBeNull();
    expectNear(found!, painting);
  });

  it('steps inside a plain screen border to the picture shown on it', () => {
    const painting = { x: 0.3, y: 0.24, width: 0.4, height: 0.26 };
    const art = scene(96, 128, painting, { seed: 4 });
    const gray = scene(96, 128, null, { seed: 4 });
    const screen = { x: 0.16, y: 0.16, width: 0.68, height: 0.42 };
    block(gray, screen, 15, 5);
    for (let y = 0; y < gray.height; y += 1) {
      for (let x = 0; x < gray.width; x += 1) {
        const fx = x / gray.width;
        const fy = y / gray.height;
        if (fx >= painting.x && fx < painting.x + painting.width && fy >= painting.y && fy < painting.y + painting.height) {
          gray.data[y * gray.width + x] = art.data[y * gray.width + x];
        }
      }
    }
    const found = pickArtwork(gray, [
      { ...screen, score: 0.95 },
      { ...painting, score: 0.9 },
    ]);
    expectNear(found!, painting);
  });

  it('gives nothing when no suggestion looks like an artwork, or there are none', () => {
    const gray = scene(96, 128, null);
    expect(pickArtwork(gray, [{ x: 0.2, y: 0.2, width: 0.5, height: 0.5, score: 0.9 }])).toBeNull();
    expect(pickArtwork(gray, [])).toBeNull();
  });
});

describe('an artwork held close (it overflows the picture)', () => {
  it('does not take an arch or window inside the painting for the artwork', () => {
    // The whole picture is painting: no wall, frame or border in view.
    const gray = scene(96, 128, { x: -0.1, y: -0.1, width: 1.2, height: 1.2 });
    const arch = { x: 0.35, y: 0.3, width: 0.3, height: 0.35, score: 0.95 };
    expect(pickArtwork(gray, [arch])).toBeNull();
  });

  it('still takes the whole painting once it fits, with the wall around it', () => {
    const painting = { x: 0.1, y: 0.15, width: 0.8, height: 0.7 };
    const gray = scene(96, 128, painting);
    expectNear(pickArtwork(gray, [{ ...painting, score: 0.95 }])!, painting);
  });

  it('accepts a painting that fills the frame exactly (nothing outside to compare with)', () => {
    const all = { x: 0.0, y: 0.0, width: 0.99, height: 0.99 };
    const gray = scene(96, 128, { x: 0, y: 0, width: 1, height: 1 });
    expect(pickArtwork(gray, [{ ...all, score: 0.9 }])).not.toBeNull();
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
    // The finder and the shared chooser together hold every value.
    const detectSource = detectArtwork.toString() + chooseArtwork.toString() + String(pickArtwork);
    const ringSource = continuesOutside.toString();
    for (const value of [RING_SHARE, SAME_MEAN, SAME_DETAIL]) expect(ringSource).toContain(String(value));
    for (const value of [
      MIN_SPAN,
      MIN_SCORE,
      BORDER,
      MAX_LINES,
      MIN_SIDE,
      MIN_DETAIL,
      MAX_INNER_LINES,
      MIN_INNER_SIDE,
      MIN_BAND_SHARE,
      MIN_INNER_AREA,
      MAX_JUDGED,
    ])
      expect(detectSource).toContain(String(value));
    expect(sampleLuma.toString()).toContain(String(WORK_WIDTH));
  });

  it('use no default parameters, which the camera thread cannot see', () => {
    // A default parameter would make the function report fewer declared parameters.
    expect(sampleLuma.length).toBe(5);
    expect(detectArtwork.length).toBe(1);
  });
});
