import { expect, type Page, type Request, type Route, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { recordCoverage } from './record-coverage';

recordCoverage('/scan.js', '/india-map.js', '/contribute.js');

// The iPhone web scanner (#273). The ArtLens API is never called: every request to it is answered here.
const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
const CORS = { 'Access-Control-Allow-Origin': '*' };
// The picture widths the server makes, read from its source (the only copy): the stand-in API
// below refuses any other width, as the server does.
const SERVER_WIDTHS: string[] = (() => {
  const source = readFileSync(new URL('../../backend/artlens_api/thumbnails.py', import.meta.url), 'utf8');
  const found = source.match(/^ALLOWED_WIDTHS\b[^=]*=\s*[([]([^)\]]*)[)\]]/m);
  if (!found) throw new Error('ALLOWED_WIDTHS not found in backend/artlens_api/thumbnails.py');
  return found[1].split(',').map((width) => width.trim()).filter(Boolean);
})();
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const MATCH = {
  status: 'match',
  confidence: 0.97,
  artwork: {
    id: 'met:436535',
    title: 'Wheat Field with Cypresses',
    date: '1889',
    source: 'The Met',
    source_url: 'https://www.metmuseum.org/art/collection/search/436535',
    credit_line: 'Purchase, The Annenberg Foundation Gift, 1993',
    image_url: '/v1/artworks/met:436535/image',
  },
  artist: { name: 'Vincent van Gogh' },
};

type Api = { registers: Request[]; scans: Request[]; images: Request[]; scanReplies: (object | number)[]; register: number };

async function mockApi(page: Page, setup: Partial<Api> = {}): Promise<Api> {
  const api: Api = { registers: [], scans: [], images: [], scanReplies: [MATCH], register: 201, ...setup };
  let keys = 0;
  await page.route(`${API}/**`, async (route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: { ...CORS, 'Access-Control-Allow-Headers': '*' } });
    const path = new URL(request.url()).pathname;
    if (path === '/v1/register') {
      api.registers.push(request);
      if (api.register !== 201) return route.fulfill({ status: api.register, headers: CORS, json: { detail: "This phone can't use ArtLens. Contact the ArtLens team." } });
      keys += 1;
      return route.fulfill({ status: 201, headers: CORS, json: { api_key: `key-${keys}` } });
    }
    if (path === '/v1/scan') {
      api.scans.push(request);
      const reply = api.scanReplies.length > 1 ? api.scanReplies.shift()! : api.scanReplies[0];
      if (typeof reply === 'number') return route.fulfill({ status: reply, headers: CORS, json: { detail: reply === 429 ? 'Too many scans. Try again shortly.' : 'Invalid API key' } });
      return route.fulfill({ status: 200, headers: CORS, json: reply });
    }
    if (path.endsWith('/image')) {
      api.images.push(request);
      // Like the server: only the widths it makes.
      const width = new URL(request.url()).searchParams.get('w');
      if (width !== null && !SERVER_WIDTHS.includes(width)) {
        return route.fulfill({ status: 422, headers: CORS, json: { detail: `w must be one of [${SERVER_WIDTHS.join(', ')}]` } });
      }
      return route.fulfill({ status: 200, headers: CORS, contentType: 'image/png', body: PIXEL });
    }
    return route.fulfill({ status: 404, headers: CORS, json: { detail: 'Not Found' } });
  });
  return api;
}

/** A real JPEG photo, made in the page so it can be decoded like a camera photo. */
async function photo(page: Page, width = 3000, height = 2000): Promise<Buffer> {
  const data = await page.evaluate(
    async ([w, h]) => {
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      const context = canvas.getContext('2d')!;
      context.fillStyle = '#8a4b16';
      context.fillRect(0, 0, w, h);
      const blob: Blob = await new Promise((resolve) => canvas.toBlob((b) => resolve(b!), 'image/jpeg', 0.9));
      const bytes = new Uint8Array(await blob.arrayBuffer());
      let binary = '';
      for (const byte of bytes) binary += String.fromCharCode(byte);
      return btoa(binary);
    },
    [width, height],
  );
  return Buffer.from(data, 'base64');
}

async function takePhoto(page: Page, width?: number, height?: number) {
  await page.locator('#photo').setInputFiles({ name: 'IMG_0001.jpg', mimeType: 'image/jpeg', buffer: await photo(page, width, height) });
}

async function openScanner(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const response = await page.goto('/scan');
  await expect(page.getByRole('status')).not.toHaveText('Getting ready…');
  return { response, errors };
}

test('the first visit signs this browser up once, and later visits reuse its key', async ({ page }) => {
  const api = await mockApi(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  expect(api.registers).toHaveLength(1);
  expect(api.registers[0].headers()['x-install-id']).toMatch(UUID);
  expect(await page.evaluate(() => localStorage.getItem('artlens.key'))).toBe('key-1');
  await page.reload();
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  expect(api.registers).toHaveLength(1);
});

test('a match shows the artwork as text with its picture, sent and fetched with the key', async ({ page }) => {
  const api = await mockApi(page);
  const { errors } = await openScanner(page);
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  await expect(page.locator('#result-title')).toHaveText('Wheat Field with Cypresses');
  await expect(page.locator('#result-meta')).toHaveText('Vincent van Gogh · 1889 · The Met');
  await expect(page.locator('#result-credit')).toHaveText(MATCH.artwork.credit_line);
  const link = page.getByRole('link', { name: "See it on the museum's website" });
  await expect(link).toHaveAttribute('href', MATCH.artwork.source_url);
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(page.locator('#result-image')).toHaveAttribute('src', /^blob:/);
  expect(api.scans[0].headers()['x-api-key']).toBe('key-1');
  expect(api.images[0].headers()['x-api-key']).toBe('key-1');
  expect(new URL(api.images[0].url()).search).toBe('?w=600');
  expect(errors).toEqual([]);
});

test('a large photo is shrunk to a JPEG of at most 1600 px before it is sent', async ({ page }) => {
  const api = await mockApi(page);
  await openScanner(page);
  const original = await photo(page, 4000, 3000);
  await page.locator('#photo').setInputFiles({ name: 'big.jpg', mimeType: 'image/jpeg', buffer: original });
  await expect(page.getByRole('status')).toHaveText('Found it.');
  const body = api.scans[0].postDataBuffer()!;
  expect(body.length).toBeLessThan(original.length);
  expect(body.includes(Buffer.from('Content-Type: image/jpeg'))).toBe(true);
  const start = body.indexOf(Buffer.from([0xff, 0xd8]));
  const size = await page.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
    return [bitmap.width, bitmap.height];
  }, body.subarray(start).toString('base64'));
  expect(size).toEqual([1600, 1200]);
});

test('close matches are listed, with the tips', async ({ page }) => {
  await mockApi(page, {
    scanReplies: [{ status: 'candidates', confidence: 0.5, candidates: [{ id: 'met:1', title: 'Irises', date: '1890', source: 'The Met', artist: { name: 'Vincent van Gogh' } }] }],
  });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Is it one of these?');
  await expect(page.locator('#result-list li')).toHaveText(['Irises · Vincent van Gogh · 1890 · The Met']);
  await expect(page.locator('#result-list li')).toHaveText(['Irises · Vincent van Gogh · 1890 · The Met'], { useInnerText: true }); // seen, not only in the page
  await expect(page.locator('#result-list')).not.toHaveCSS('display', 'grid');
  await expect(page.locator('#tips')).toBeVisible();
});

test('no match says so and shows the tips', async ({ page }) => {
  await mockApi(page, { scanReplies: [{ status: 'no_match', confidence: 0 }] });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('No match');
  await expect(page.locator('#tips li')).toHaveCount(4);
  await expect(page.locator('#result-image')).toBeHidden();
});

test('a refused key is renewed once as a new install; refused again, it stops with a message', async ({ page }) => {
  const api = await mockApi(page, { scanReplies: [401, MATCH] });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(api.registers).toHaveLength(2);
  expect(api.registers[1].headers()['x-install-id']).not.toBe(api.registers[0].headers()['x-install-id']);
  expect(api.scans.map((scan) => scan.headers()['x-api-key'])).toEqual(['key-1', 'key-2']);

  api.scanReplies = [401];
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Invalid API key');
  expect(api.registers).toHaveLength(3);
  expect(api.scans).toHaveLength(4);
});

test('too many scans, and no connection, each get a clear message', async ({ page }) => {
  const api = await mockApi(page, { scanReplies: [429] });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Too many scans. Try again shortly.');
  await expect(page.locator('#result')).toBeHidden();
  expect(api.registers).toHaveLength(1);

  await page.unroute(`${API}/**`);
  await page.route(`${API}/**`, (route) => route.abort('internetdisconnected'));
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText("Can't reach ArtLens. Check your connection and try again.");
});

test('a browser that may not sign up is told so', async ({ page }) => {
  await mockApi(page, { register: 403 });
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText("This phone can't use ArtLens. Contact the ArtLens team.");
  expect(await page.evaluate(() => localStorage.getItem('artlens.key'))).toBeNull();
});

test('markup and unsafe links from the API are shown as text and never followed', async ({ page }) => {
  let dialogs = 0;
  page.on('dialog', () => (dialogs += 1));
  await mockApi(page, {
    scanReplies: [
      {
        ...MATCH,
        artwork: { ...MATCH.artwork, title: '<img src=x onerror=alert(1)>', source_url: 'javascript:alert(2)', credit_line: '<script>alert(3)</script>' },
        artist: { name: '<b>bold</b>' },
      },
    ],
  });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('<img src=x onerror=alert(1)>');
  await expect(page.locator('#result-meta')).toContainText('<b>bold</b>');
  await expect(page.locator('#result img[src="x"], #result script, #result b')).toHaveCount(0);
  await expect(page.getByRole('link', { name: "See it on the museum's website" })).toBeHidden();
  expect(dialogs).toBe(0);
});

test('the scanner page has the strict headers, allows only the ArtLens server, and can go on the Home Screen', async ({ page, request }) => {
  await mockApi(page);
  const { response } = await openScanner(page);
  const csp = response!.headers()['content-security-policy'];
  expect(csp).toContain(`connect-src 'self' ${API} https://app.glitchtip.com https://api.github.com/repos/Kishor-git22/image-regonization/releases https://api.github.com/repos/Kishor-git22/image-regonization/issues https://artlens.betteruptime.com/index.json;`);
  expect(csp).toContain("img-src 'self' blob: https://images.metmuseum.org https://images2.metmuseum.org https://kishor-git22.github.io/artlens-pictures/;");
  expect(csp).toContain("script-src 'self';");
  expect(response!.headers()['permissions-policy']).toContain('camera=(self)');
  expect((await request.get('/')).headers()['permissions-policy']).toContain('camera=()');
  await expect(page.locator('#photo')).toHaveAttribute('capture', 'environment');
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute('href', '/manifest.webmanifest');
  const manifest = await request.get('/manifest.webmanifest');
  expect(manifest.headers()['content-type']).toBe('application/manifest+json');
  const body = await manifest.json();
  expect(body).toMatchObject({ name: 'ArtLens', start_url: '/scan', display: 'standalone' });
  expect((await request.get('/icon.png')).status()).toBe(200);
});

test('the scanner fits a phone screen without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await mockApi(page);
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test('the photo button waits for sign-up, so only one sign-up is ever sent', async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  const api = await mockApi(page);
  await page.route(`${API}/v1/register`, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto('/scan');
  await expect(page.locator('#photo')).toBeDisabled();
  await expect(page.getByRole('status')).toHaveText('Getting ready…');
  release();
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  await expect(page.locator('#photo')).toBeEnabled();
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(api.registers).toHaveLength(1);
});

test('after a failed sign-up the button still works, and a photo signs up again', async ({ page }) => {
  const api = await mockApi(page, { register: 503 });
  await openScanner(page);
  await expect(page.locator('#photo')).toBeEnabled();
  api.register = 201;
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(api.registers).toHaveLength(2);
});

test('the server the scanner calls is the one the security policy allows', () => {
  const script = readFileSync(new URL('../scan.js', import.meta.url), 'utf8');
  const server = script.match(/const API = '([^']+)';/)![1];
  expect(API).toBe(server);
  const config = JSON.parse(readFileSync(new URL('../vercel.json', import.meta.url), 'utf8'));
  const csp: string = config.headers[0].headers.find((h: { key: string }) => h.key === 'Content-Security-Policy').value;
  expect(csp.split('; ').find((d) => d.startsWith('connect-src'))!.split(' ')).toContain(server);
});

for (const [name, reply] of [
  ['a 404', { status: 404, headers: CORS, json: { detail: 'Artwork not found' } }],
  ['a web page instead of a picture', { status: 200, headers: CORS, contentType: 'text/html', body: '<p>hi</p>' }],
] as const) {
  test(`the answer still shows, without a picture, when the picture comes back as ${name}`, async ({ page }) => {
    await mockApi(page);
    await page.route(`${API}/v1/artworks/**`, (route) => route.fulfill(reply));
    await openScanner(page);
    await takePhoto(page);
    await expect(page.getByRole('status')).toHaveText('Found it.');
    await expect(page.locator('#result-title')).toHaveText('Wheat Field with Cypresses');
    await expect(page.locator('#result-image')).toBeHidden();
    await expect(page.locator('#result-image')).not.toHaveAttribute('src', /blob:/);
  });
}

test('a match whose id is not text shows the answer and asks for no picture', async ({ page }) => {
  const api = await mockApi(page, { scanReplies: [{ ...MATCH, artwork: { ...MATCH.artwork, id: 42 } }] });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('Wheat Field with Cypresses');
  await expect(page.locator('#result-image')).toBeHidden();
  expect(api.images).toHaveLength(0);
});

test('close matches with no usable title fall back to no match', async ({ page }) => {
  await mockApi(page, { scanReplies: [{ status: 'candidates', confidence: 0.5, candidates: [null, { id: 'met:1' }, { title: 7 }] }] });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('No match');
  await expect(page.locator('#result-list li')).toHaveCount(0);
  await expect(page.locator('#tips')).toBeVisible();
});

test('a sign-up answer without a key shows a plain error and saves nothing', async ({ page }) => {
  await mockApi(page);
  await page.route(`${API}/v1/register`, (route) => route.fulfill({ status: 201, headers: CORS, json: {} }));
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText('Something went wrong. Try again.');
  expect(await page.evaluate(() => localStorage.getItem('artlens.key'))).toBeNull();
});

test('the picture width the scanner asks for is one the server makes', () => {
  const script = readFileSync(new URL('../scan.js', import.meta.url), 'utf8');
  const width = script.match(/const PICTURE_WIDTH = (\d+);/);
  expect(width, 'PICTURE_WIDTH not found in scan.js').not.toBeNull();
  expect(SERVER_WIDTHS, 'the server makes these widths').toContain(width![1]);
});

/** A stand-in back camera: a 1280×960 video of one colour. With deny, the camera is refused. */
async function fakeCamera(page: Page, deny = false) {
  await page.addInitScript((refuse) => {
    navigator.mediaDevices.getUserMedia = async () => {
      if (refuse) throw new DOMException('Permission denied', 'NotAllowedError');
      const canvas = document.createElement('canvas');
      canvas.width = 1280;
      canvas.height = 960;
      const context = canvas.getContext('2d')!;
      const draw = () => {
        context.fillStyle = '#8a4b16';
        context.fillRect(0, 0, canvas.width, canvas.height);
        requestAnimationFrame(draw);
      };
      draw();
      return canvas.captureStream(30);
    };
  }, deny);
}

/** The width and height of the JPEG sent in a scan. */
async function sentSize(page: Page, scan: Request): Promise<[number, number]> {
  const body = scan.postDataBuffer()!;
  const start = body.indexOf(Buffer.from([0xff, 0xd8]));
  return page.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
    return [bitmap.width, bitmap.height] as [number, number];
  }, body.subarray(start).toString('base64'));
}

const READY_CAMERA = 'Ready. Fit the artwork in the frame, then tap Scan.';

test('with a camera, the scanner shows it live and sends only what is inside the portrait frame', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  const { errors } = await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await expect(page.locator('#camera-view')).toBeVisible();
  await expect(page.locator('#hint')).toHaveText('Fit the tall artwork inside the frame');
  await expect(page.locator('#pick')).toHaveText('Choose a photo instead');
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Found it.');
  const [width, height] = await sentSize(page, api.scans[0]);
  expect(Math.abs(width / height - 3 / 4)).toBeLessThan(0.02);
  expect(api.scans[0].headers()['x-api-key']).toBe('key-1');
  expect(errors).toEqual([]);
});

test('the landscape frame sends a wide crop, 2× zoom halves it, and the shape is kept for next time', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await page.getByRole('button', { name: 'Landscape' }).click();
  await expect(page.getByRole('button', { name: 'Landscape' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('#hint')).toHaveText('Fit the wide artwork inside the frame');
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Found it.');
  const [wide, high] = await sentSize(page, api.scans[0]);
  expect(Math.abs(wide / high - 4 / 3)).toBeLessThan(0.02);

  await page.getByRole('button', { name: 'Scan another' }).click();
  await expect(page.locator('#result')).toBeHidden();
  await page.getByRole('button', { name: '1×' }).click();
  await expect(page.locator('#zoom')).toHaveText('2×');
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect.poll(() => api.scans.length).toBe(2);
  const [zoomedWide] = await sentSize(page, api.scans[1]);
  expect(Math.abs(zoomedWide - wide / 2)).toBeLessThanOrEqual(2);

  await page.locator('.screen:visible').getByRole('button', { name: 'Back', exact: true }).click();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Landscape' })).toHaveAttribute('aria-pressed', 'true');
});

test('a refused camera falls back to the photo picker', async ({ page }) => {
  await mockApi(page);
  await fakeCamera(page, true);
  const { errors } = await openScanner(page);
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  await expect(page.locator('#camera-view')).toBeHidden();
  await expect(page.locator('#pick')).toHaveText('Take a photo');
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(errors).toEqual([]);
});

test('a match shows the full result like the app: artist life, medium, about, other records', async ({ page }) => {
  await mockApi(page, {
    scanReplies: [
      {
        ...MATCH,
        artwork: { ...MATCH.artwork, medium: 'Oil on canvas', dimensions: '73.2 × 93.4 cm' },
        artist: { name: 'Vincent van Gogh', life: '1853–1890', nationality: 'Dutch', bio: 'Dutch painter' },
        about: 'Painted in Saint-Rémy.\n\nText: The Met',
        duplicates: [{ id: 'nga:1', title: 'Wheat Field with Cypresses', source: 'National Gallery' }, null],
      },
    ],
  });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-meta')).toHaveText('Vincent van Gogh (1853–1890) · 1889 · The Met');
  await expect(page.locator('#result-artist')).toHaveText('Dutch · Dutch painter');
  await expect(page.locator('#result-medium')).toHaveText('Oil on canvas · 73.2 × 93.4 cm');
  await expect(page.locator('#result-about')).toBeVisible();
  await expect(page.locator('#result-about-text')).toHaveText('Painted in Saint-Rémy.\n\nText: The Met');
  await expect(page.locator('#result-duplicates')).toHaveText('Also held as: Wheat Field with Cypresses, National Gallery');
});

test('picking a close match shows it with its picture, and Back returns to the choices', async ({ page }) => {
  const api = await mockApi(page, {
    scanReplies: [
      {
        status: 'candidates',
        confidence: 0.5,
        candidates: [
          { id: 'met:1', title: 'Irises', date: '1890', source: 'The Met', artist: { name: 'Vincent van Gogh' } },
          { id: 'met:2', title: 'Sunflowers', date: '1887', source: 'The Met', artist: { name: 'Vincent van Gogh' } },
        ],
      },
    ],
  });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-pick')).toHaveText('Tap the one in front of you.');
  await page.getByRole('button', { name: /Sunflowers/ }).click();
  await expect(page.locator('#result-title')).toHaveText('Sunflowers');
  await expect(page.locator('#result-image')).toHaveAttribute('src', /^blob:/);
  expect(new URL(api.images[0].url()).pathname).toBe('/v1/artworks/met%3A2/image');
  await page.getByRole('button', { name: 'Back to the choices' }).click();
  await expect(page.locator('#result-list li')).toHaveCount(2);
  // Browsing the choices is not a recent scan.
  expect(await page.evaluate(() => localStorage.getItem('artlens.history'))).toBeNull();
});

test("going back before the picked choice's picture arrives never shows it over the choices", async ({ page }) => {
  await mockApi(page, {
    scanReplies: [{ status: 'candidates', confidence: 0.5, candidates: [{ id: 'met:1', title: 'Irises' }, { id: 'met:2', title: 'Sunflowers' }] }],
  });
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  let asked = false;
  await page.route(`${API}/v1/artworks/**`, async (route) => {
    asked = true;
    await held;
    await route.fallback();
  });
  await openScanner(page);
  await takePhoto(page);
  await page.getByRole('button', { name: /Irises/ }).click();
  await expect.poll(() => asked).toBe(true);
  await page.getByRole('button', { name: 'Back to the choices' }).click();
  const late = page.waitForResponse((response) => response.url().includes('/image'));
  release();
  await late;
  // Let the page finish handling the late picture before checking it was dropped.
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => setTimeout(done))));
  await expect(page.locator('#result-title')).toHaveText('Close matches');
  await expect(page.locator('#result-image')).toBeHidden();
  await expect(page.locator('#result-image')).not.toHaveAttribute('src', /blob:/);
});

test('a camera that finishes starting after the page is hidden is turned off', async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    const w = window as unknown as { stopped: number; openCamera: () => void };
    w.stopped = 0;
    navigator.mediaDevices.getUserMedia = () =>
      new Promise((resolve) => {
        w.openCamera = () => {
          const canvas = document.createElement('canvas');
          const opened = canvas.captureStream(1);
          canvas.getContext('2d')!.fillRect(0, 0, 1, 1);
          for (const track of opened.getTracks()) {
            const stop = track.stop.bind(track);
            track.stop = () => {
              w.stopped += 1;
              stop();
            };
          }
          resolve(opened);
        };
      });
  });
  await openScanner(page);
  await expect.poll(() => page.evaluate(() => typeof (window as unknown as { openCamera?: unknown }).openCamera)).toBe('function');
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    document.dispatchEvent(new Event('visibilitychange'));
    (window as unknown as { openCamera: () => void }).openCamera();
  });
  await expect.poll(() => page.evaluate(() => (window as unknown as { stopped: number }).stopped)).toBeGreaterThan(0);
  await expect(page.locator('#camera-view')).toBeHidden();
});

test('a camera that finishes starting after another screen opened is turned off', async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    const w = window as unknown as { stopped: number; openCamera: () => void };
    w.stopped = 0;
    navigator.mediaDevices.getUserMedia = () =>
      new Promise((resolve) => {
        w.openCamera = () => {
          const canvas = document.createElement('canvas');
          const opened = canvas.captureStream(1);
          canvas.getContext('2d')!.fillRect(0, 0, 1, 1);
          for (const track of opened.getTracks()) {
            const stop = track.stop.bind(track);
            track.stop = () => {
              w.stopped += 1;
              stop();
            };
          }
          resolve(opened);
        };
      });
  });
  await openScanner(page);
  await expect.poll(() => page.evaluate(() => typeof (window as unknown as { openCamera?: unknown }).openCamera)).toBe('function');
  await page.locator('#open-settings').click();
  await expect(page.locator('#screen-settings')).toBeVisible();
  await page.evaluate(() => (window as unknown as { openCamera: () => void }).openCamera());
  await expect.poll(() => page.evaluate(() => (window as unknown as { stopped: number }).stopped)).toBeGreaterThan(0);
});

test('no match shows the closest artwork, marked as maybe a different work', async ({ page }) => {
  await mockApi(page, {
    scanReplies: [{ status: 'no_match', confidence: 0, nearest: { id: 'met:3', title: 'The Harvesters', date: '1565', source: 'The Met', artist: { name: 'Pieter Bruegel' } } }],
  });
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-nearest')).toHaveText('Closest in ArtLens: The Harvesters · Pieter Bruegel · 1565 · The Met. It may be a different work.');
});

test('recent scans keep the last 20 titles, never the photos, survive a reload, and can be cleared', async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    if (localStorage.getItem('artlens.history')) return;
    const old = Array.from({ length: 25 }, (_, i) => ({ id: `met:${i}`, title: `Old ${i}`, artist: null, source: 'The Met' }));
    localStorage.setItem('artlens.history', JSON.stringify([{ title: '<img src=x onerror=alert(1)>' }, 'junk', ...old]));
  });
  await openScanner(page);
  await expect(page.locator('#history li')).toHaveCount(20);
  await expect(page.locator('#history li').first()).toHaveText('<img src=x onerror=alert(1)>');
  await expect(page.locator('#recent img')).toHaveCount(0);
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  await page.locator('.screen:visible').getByRole('button', { name: 'Back', exact: true }).click();
  await page.reload();
  await expect(page.locator('#history li').first()).toHaveText('Wheat Field with Cypresses · Vincent van Gogh · The Met');
  await expect(page.locator('#history li')).toHaveCount(20);
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('artlens.history')!));
  expect(Object.keys(saved[0]).sort()).toEqual(['artist', 'at', 'id', 'source', 'title']);
  // Recent scans are on the Settings screen, as in the app.
  await page.getByRole('button', { name: 'Settings' }).click();
  await expect(page.getByRole('heading', { name: 'Recent scans' })).toBeVisible();
  await page.getByRole('button', { name: 'Clear recent scans' }).click();
  await expect(page.getByText('No scans yet.')).toBeVisible();
  await expect(page.locator('#history li')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Clear recent scans' })).toBeHidden();
  expect(await page.evaluate(() => localStorage.getItem('artlens.history'))).toBeNull();
});

test('a photo taken offline waits and is sent once the connection is back', async ({ page, context }) => {
  const api = await mockApi(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  const shot = await photo(page);
  // Stand-in routes answer even offline, so the scan fails here as it would with no network.
  const offline = (route: Route) => route.abort('internetdisconnected');
  await page.route(`${API}/v1/scan`, offline);
  await context.setOffline(true);
  await page.locator('#photo').setInputFiles({ name: 'IMG_0002.jpg', mimeType: 'image/jpeg', buffer: shot });
  await expect(page.getByRole('status')).toHaveText("No connection. The photo will be sent when you're back online.");
  expect(api.scans).toHaveLength(0);
  // A second photo while one is waiting is refused, so the first is never lost.
  await page.locator('#photo').setInputFiles({ name: 'IMG_0003.jpg', mimeType: 'image/jpeg', buffer: shot });
  await expect(page.getByRole('status')).toHaveText("A photo is still waiting to be sent. It goes as soon as you're back online.");
  await page.unroute(`${API}/v1/scan`, offline);
  await context.setOffline(false);
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(api.scans).toHaveLength(1);
  // The connection event again, with nothing waiting: no second scan.
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.evaluate(() => new Promise((done) => setTimeout(done, 50)));
  expect(api.scans).toHaveLength(1);
});

/** Makes the page look hidden or shown, as when switching apps on the phone. */
async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate((value) => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
}

test('switching away stops the camera, and coming back starts it again and scans', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await setHidden(page, true);
  expect(await page.evaluate(() => (document.getElementById('camera') as HTMLVideoElement).srcObject)).toBeNull();
  await expect(page.locator('#shoot')).toBeDisabled();
  await setHidden(page, false);
  await expect(page.locator('#shoot')).toBeEnabled();
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Found it.');
  expect(api.scans).toHaveLength(1);
});

test('hiding and showing the page while the camera starts opens only one camera, and keeps it', async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => {
    const w = window as unknown as { calls: number; openCamera: () => void };
    w.calls = 0;
    navigator.mediaDevices.getUserMedia = () => {
      w.calls += 1;
      return new Promise((resolve) => {
        w.openCamera = () => {
          const canvas = document.createElement('canvas');
          const context = canvas.getContext('2d')!;
          const draw = () => {
            context.fillRect(0, 0, canvas.width, canvas.height);
            requestAnimationFrame(draw);
          };
          draw();
          resolve(canvas.captureStream(30));
        };
      });
    };
  });
  await openScanner(page);
  await expect.poll(() => page.evaluate(() => typeof (window as unknown as { openCamera?: unknown }).openCamera)).toBe('function');
  await setHidden(page, true);
  await setHidden(page, false);
  await page.evaluate(() => (window as unknown as { openCamera: () => void }).openCamera());
  await expect(page.locator('#camera-view')).toBeVisible();
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  expect(await page.evaluate(() => (window as unknown as { calls: number }).calls)).toBe(1);
});

test('tapping Scan before the camera shows a picture sends nothing and keeps Scan usable', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await page.evaluate(() => Object.defineProperty(HTMLVideoElement.prototype, 'videoWidth', { configurable: true, get: () => 0 }));
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('The camera is not ready yet. Try again.');
  expect(api.scans).toHaveLength(0);
  await expect(page.locator('#shoot')).toBeEnabled();
});

test('a file that is not a picture is refused without a scan, and the button stays usable', async ({ page }) => {
  const api = await mockApi(page);
  await openScanner(page);
  await page.locator('#photo').setInputFiles({ name: 'x.jpg', mimeType: 'image/jpeg', buffer: Buffer.from('not an image') });
  await expect(page.getByRole('status')).toHaveText('That photo could not be read. Try another.');
  expect(api.scans).toHaveLength(0);
  await expect(page.locator('#photo')).toBeEnabled();
});

test('blocked storage never stops the page or a scan', async ({ page }) => {
  const api = await mockApi(page);
  await page.addInitScript(() => {
    const keep = Storage.prototype.setItem;
    Storage.prototype.setItem = function (name: string, value: string) {
      if (name === 'artlens.key' || name === 'artlens.install') return keep.call(this, name, value);
      throw new DOMException('Storage is full', 'QuotaExceededError');
    };
  });
  await fakeCamera(page);
  const { errors } = await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await page.getByRole('button', { name: 'Landscape' }).click();
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Found it.');
  await expect(page.locator('#result-title')).toHaveText('Wheat Field with Cypresses');
  expect(api.scans).toHaveLength(1);
  expect(errors).toEqual([]);
});

test('the connection coming back while the queued photo is being sent sends it once, and nothing is lost', async ({ page, context }) => {
  const api = await mockApi(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText('Ready. Tap Take a photo.');
  const shot = await photo(page);
  const offline = (route: Route) => route.abort('internetdisconnected');
  await page.route(`${API}/v1/scan`, offline);
  await context.setOffline(true);
  await page.locator('#photo').setInputFiles({ name: 'IMG_0004.jpg', mimeType: 'image/jpeg', buffer: shot });
  await expect(page.getByRole('status')).toHaveText("No connection. The photo will be sent when you're back online.");
  await page.unroute(`${API}/v1/scan`, offline);

  // Hold the retry open, so the page is busy sending when the connection event fires again.
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  let sending = 0;
  await page.route(`${API}/v1/scan`, async (route) => {
    sending += 1;
    await held;
    await route.fallback();
  });
  await context.setOffline(false);
  await expect.poll(() => sending).toBe(1);
  await expect(page.getByRole('status')).toHaveText('Looking…');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.locator('#photo').setInputFiles({ name: 'IMG_0005.jpg', mimeType: 'image/jpeg', buffer: shot });
  release();
  await expect(page.getByRole('status')).toHaveText('Found it.');
  await page.evaluate(() => new Promise((done) => setTimeout(done, 100)));
  expect(sending).toBe(1);
  expect(api.scans).toHaveLength(1);
});

// ---------- the app screens (Home Screen app) ----------

const GALLERIES = {
  galleries: [
    { id: 2, name: 'Jehangir Art Gallery', city: 'Mumbai', latitude: 18.93, longitude: 72.83, has_events: false },
    { id: 1, name: 'Kiran Nadar Museum', city: 'New Delhi', latitude: 28.53, longitude: 77.22, has_events: true },
    { id: 3, name: '<img src=x onerror=alert(1)>', city: 'Kochi', latitude: 9.97, longitude: 76.25, has_events: false },
    { id: -1, name: 'Bad id', city: 'X', latitude: 1, longitude: 1 },
    { id: 4, name: 'Off the map', city: 'X', latitude: 200, longitude: 1 },
    null,
  ],
};
const EVENTS = {
  events: [
    { id: 1, name: 'Weekend of Miniatures', description: 'Mughal and Rajput miniatures.', starts_on: '2026-12-11', ends_on: '2026-12-13', artwork_count: 12 },
    { id: 2, name: 'Modern Masters', description: null, starts_on: '2026-11-06', ends_on: '2026-11-08', artwork_count: 0 },
    { id: 3, name: 'Older show', description: null, starts_on: '2026-10-02', ends_on: '2026-10-04', artwork_count: 0 },
    { id: 4, name: 'Today only', description: null, starts_on: '2026-12-09', ends_on: '2026-12-09', artwork_count: 0 },
    { id: 5, name: 'Bad dates', starts_on: 'soon', ends_on: '2026-12-01' },
  ],
};

async function mockGalleries(page: Page, galleries: object | number = GALLERIES, events: object | number = EVENTS) {
  const asked: Request[] = [];
  await page.route(`${API}/v1/galleries**`, (route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fallback();
    asked.push(request);
    const reply = new URL(request.url()).pathname.endsWith('/events') ? events : galleries;
    if (typeof reply === 'number') return route.fulfill({ status: reply, headers: CORS, json: { detail: 'Service unavailable' } });
    return route.fulfill({ headers: CORS, json: reply });
  });
  return asked;
}

async function asHomeScreenApp(page: Page) {
  await page.addInitScript(() => Object.defineProperty(navigator, 'standalone', { configurable: true, get: () => true }));
}

test('opened from the Home Screen it is a full-screen app: the camera first, no website parts or install tips', async ({ page }) => {
  await mockApi(page);
  await asHomeScreenApp(page);
  await fakeCamera(page);
  await openScanner(page);
  await expect(page.locator('#screen-camera')).toBeVisible();
  for (const other of ['#result', '#screen-galleries', '#screen-gallery', '#screen-settings', '#install']) {
    await expect(page.locator(other)).toBeHidden();
  }
  await expect(page.getByRole('button', { name: 'Galleries' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Settings' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Scan', exact: true })).toBeVisible();
  await expect(page.locator('meta[name="apple-mobile-web-app-capable"]')).toHaveAttribute('content', 'yes');
});

/** What the browser says it runs on. */
async function onDevice(page: Page, userAgent: string, touches: number) {
  await page.addInitScript(
    ([agent, points]) => {
      Object.defineProperty(navigator, 'userAgent', { get: () => agent });
      Object.defineProperty(navigator, 'maxTouchPoints', { get: () => points });
    },
    [userAgent, touches] as const,
  );
}
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 Version/18.5 Mobile/15E148 Safari/604.1';
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.5 Safari/605.1.15';

for (const [name, agent, touches, shown] of [
  ['an iPhone', IPHONE, 5, true],
  ['an iPad, which calls itself a Mac', MAC, 5, true],
  ['a Mac', MAC, 0, false],
  ['an Android phone', 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/143.0 Mobile Safari/537.36', 5, false],
] as const) {
  test(`the Safari tip is ${shown ? 'shown' : 'not shown'} on ${name}`, async ({ page }) => {
    await mockApi(page);
    await onDevice(page, agent, touches);
    await openScanner(page);
    await expect(page.locator('#install')).toBeVisible({ visible: shown });
  });
}

test('the status message never covers the Home Screen tip', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await onDevice(page, IPHONE, 5);
  await openScanner(page);
  const [state, tip] = [(await page.locator('#state').boundingBox())!, (await page.locator('#install').boundingBox())!];
  expect(state.y + state.height <= tip.y || state.y >= tip.y + tip.height).toBe(true);
});

test('in Safari it suggests adding it to the Home Screen once, and Not now is remembered', async ({ page }) => {
  await mockApi(page);
  await onDevice(page, IPHONE, 5);
  await openScanner(page);
  await expect(page.locator('#install')).toContainText('Add to Home Screen');
  await page.getByRole('button', { name: 'Not now' }).click();
  await expect(page.locator('#install')).toBeHidden();
  await page.reload();
  await expect(page.getByRole('status')).not.toHaveText('Getting ready…');
  await expect(page.locator('#install')).toBeHidden();
});

test('a result is its own screen; Back and Scan another return to the camera, which starts again', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  await openScanner(page);
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.locator('#result')).toBeVisible();
  await expect(page.locator('#screen-camera')).toBeHidden();
  // The camera is off while it is not shown, as in the app.
  expect(await page.evaluate(() => (document.getElementById('camera') as HTMLVideoElement).srcObject)).toBeNull();
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await expect(page.locator('#screen-camera')).toBeVisible();
  await expect(page.locator('#shoot')).toBeEnabled();
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.locator('#result')).toBeVisible();
  await page.getByRole('button', { name: 'Scan another' }).click();
  await expect(page.locator('#screen-camera')).toBeVisible();
  await expect(page.getByRole('status')).toHaveText(READY_CAMERA);
  expect(api.scans).toHaveLength(2);
});

test("the phone's own back gesture moves between screens, not off the app", async ({ page }) => {
  await mockApi(page);
  await mockGalleries(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await page.getByRole('button', { name: /Kiran Nadar Museum/ }).click();
  await expect(page.locator('#gallery-name')).toHaveText('Kiran Nadar Museum');
  await page.goBack();
  await expect(page.locator('#screen-galleries')).toBeVisible();
  await page.goBack();
  await expect(page.locator('#screen-camera')).toBeVisible();
  expect(new URL(page.url()).pathname).toBe('/scan');
});

test('galleries: the India map with a pin each, shows first, unreadable entries dropped, names shown as text', async ({ page }) => {
  await mockApi(page);
  const asked = await mockGalleries(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await expect(page.locator('#screen-galleries')).toBeVisible();
  await expect(page.locator('#gallery-list button b')).toHaveText(['Kiran Nadar Museum', '<img src=x onerror=alert(1)>', 'Jehangir Art Gallery']);
  await expect(page.locator('#gallery-list .tag')).toHaveText(['Shows on']);
  await expect(page.locator('#map')).toBeVisible();
  await expect(page.locator('#map .outline')).toHaveCount(1);
  await expect(page.locator('#map .pin')).toHaveCount(3);
  await expect(page.locator('#map .pin.live')).toHaveCount(1);
  await expect(page.locator('#screen-galleries img')).toHaveCount(0);
  expect(asked[0].headers()['x-api-key']).toBe('key-1');
  // Delhi is north of Mumbai on the map.
  const [delhi, mumbai] = await page.locator('#map .pin').evaluateAll((pins) => pins.slice(0, 3).map((pin) => Number(pin.getAttribute('cy'))));
  expect(delhi).toBeLessThan(mumbai);
});

test('a map pin opens its gallery too', async ({ page }) => {
  await mockApi(page);
  await mockGalleries(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await page.locator('#map .pin.live').dispatchEvent('click');
  await expect(page.locator('#gallery-name')).toHaveText('Kiran Nadar Museum');
});

test('a gallery lists its events as On now, Upcoming and Past (newest past first), as in the app', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-09T10:00:00'));
  await mockApi(page);
  const asked = await mockGalleries(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await page.getByRole('button', { name: /Kiran Nadar Museum/ }).click();
  await expect(page.locator('#gallery-city')).toHaveText('New Delhi');
  await expect(page.locator('#events h3')).toHaveText(['On now', 'Upcoming', 'Past']);
  await expect(page.locator('#events section').nth(0).locator('b')).toHaveText(['Today only']);
  await expect(page.locator('#events section').nth(1)).toContainText('Weekend of Miniatures');
  await expect(page.locator('#events section').nth(1)).toContainText('Fri 11 – Sun 13 Dec 2026');
  await expect(page.locator('#events section').nth(1)).toContainText('12 artworks in ArtLens');
  await expect(page.locator('#events section').nth(2).locator('b')).toHaveText(['Modern Masters', 'Older show']);
  await expect(page.locator('#events')).not.toContainText('Bad dates');
  expect(new URL(asked[1].url()).pathname).toBe('/v1/galleries/1/events');
});

test('galleries that cannot be loaded say so, and the app keeps working', async ({ page }) => {
  await mockApi(page);
  await mockGalleries(page, 503, EVENTS);
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await expect(page.locator('#galleries-state')).toHaveText('Service unavailable');
  await expect(page.locator('#map')).toBeHidden();
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await takePhoto(page);
  await expect(page.getByRole('status')).toHaveText('Found it.');
});

test('a gallery answer of the wrong shape is refused with a plain message', async ({ page }) => {
  await mockApi(page);
  await mockGalleries(page, { galleries: 'nope' });
  await openScanner(page);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await expect(page.locator('#galleries-state')).toHaveText('The server sent an unexpected answer.');
});

test('settings shows recent scans and how photos are used, and has no upload', async ({ page }) => {
  await mockApi(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Settings' }).click();
  await expect(page.locator('#screen-settings')).toBeVisible();
  await expect(page.getByText('No scans yet.')).toBeVisible();
  await expect(page.locator('#screen-settings')).toContainText('not stored, unless you choose to send one');
  await expect(page.getByRole('button', { name: /upload/i })).toHaveCount(0);
});

test('every screen fits a phone without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await mockApi(page);
  await mockGalleries(page);
  await asHomeScreenApp(page);
  await fakeCamera(page);
  await openScanner(page);
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(await fits()).toBeLessThanOrEqual(0);
  await page.getByRole('button', { name: 'Galleries' }).click();
  await expect(page.locator('#map')).toBeVisible();
  expect(await fits()).toBeLessThanOrEqual(0);
  await page.getByRole('button', { name: /Kiran Nadar Museum/ }).click();
  await expect(page.locator('#events h3').first()).toBeVisible();
  expect(await fits()).toBeLessThanOrEqual(0);
  await page.goBack();
  await page.goBack();
  await page.getByRole('button', { name: 'Settings' }).click();
  expect(await fits()).toBeLessThanOrEqual(0);
});

test("the galleries map is the app's own India outline", () => {
  const app = readFileSync(new URL('../../mobile/src/indiaMap.ts', import.meta.url), 'utf8');
  const web = readFileSync(new URL('../india-map.js', import.meta.url), 'utf8');
  const appPath = app.match(/export const INDIA_PATH =\s*'([^']+)'/)![1];
  expect(web).toContain(`path: '${appPath}'`);
  for (const [name, key] of [['MAP_WIDTH', 'width'], ['MAP_HEIGHT', 'height'], ['WEST', 'west'], ['NORTH', 'north'], ['SQUEEZE', 'squeeze'], ['SCALE', 'scale']]) {
    const value = app.match(new RegExp(`const ${name} = ([0-9.]+);`))![1];
    expect(web, name).toContain(`${key}: ${value},`);
  }
});

// ---------- a refresh keeps the reader's place ----------

test('a refresh on a result shows it again without a new scan, and Back still returns to the camera', async ({ page }) => {
  const api = await mockApi(page);
  await fakeCamera(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await expect(page.locator('#result-title')).toHaveText(MATCH.artwork.title);
  await page.reload();
  await expect(page.locator('#result-title')).toHaveText(MATCH.artwork.title);
  await expect(page.locator('#result-image')).toBeVisible();
  await expect(page.locator('#screen-camera')).toBeHidden();
  expect(await page.evaluate(() => (document.getElementById('camera') as HTMLVideoElement).srcObject)).toBeNull(); // never on behind a result
  expect(api.scans).toHaveLength(1);
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await expect(page.locator('#shoot')).toBeEnabled();
  await page.goForward();
  await expect(page.locator('#result-title')).toHaveText(MATCH.artwork.title);
});

test('a refresh keeps the close match that was picked, and the list behind it', async ({ page }) => {
  const candidates = [{ id: 'met:1', title: 'Irises' }, { id: 'met:2', title: 'Sunflowers' }];
  const api = await mockApi(page, { scanReplies: [{ status: 'candidates', confidence: 0.5, candidates }] });
  await openScanner(page);
  await takePhoto(page);
  await page.getByRole('button', { name: /Sunflowers/ }).click();
  await expect(page.locator('#result-title')).toHaveText('Sunflowers');
  await page.reload();
  await expect(page.locator('#result-title')).toHaveText('Sunflowers');
  await page.getByRole('button', { name: 'Back to the choices' }).click();
  await expect(page.locator('#result-list li')).toHaveCount(2);
  await page.reload();
  await expect(page.locator('#result-list li')).toHaveCount(2);
  expect(api.scans).toHaveLength(1);
});

test('a refresh keeps Settings, the galleries and one gallery open', async ({ page }) => {
  await mockApi(page);
  await mockGalleries(page);
  await openScanner(page);
  await page.getByRole('button', { name: 'Settings' }).click();
  await page.reload();
  await expect(page.locator('#screen-settings')).toBeVisible();
  await page.goBack();
  await expect(page.locator('#screen-camera')).toBeVisible();
  await page.getByRole('button', { name: 'Galleries' }).click();
  await expect(page.locator('#gallery-list button').first()).toBeVisible();
  await page.reload();
  await expect(page.locator('#screen-galleries')).toBeVisible();
  await page.getByRole('button', { name: /Kiran Nadar Museum/ }).click();
  await expect(page.locator('#events h3').first()).toBeVisible();
  await page.reload();
  await expect(page.locator('#gallery-name')).toHaveText('Kiran Nadar Museum');
  await expect(page.locator('#events h3').first()).toBeVisible();
  await page.goBack();
  await expect(page.locator('#gallery-list button').first()).toBeVisible();
});

// ---------- Help improve ArtLens (#494) ----------

const NO_MATCH = { status: 'no_match', confidence: 0 };
const CODE = 'ABCD-EFGH-IJKL-MNOP-QRST-UVWX';
type HelpReply = { status?: number; json?: unknown; abort?: boolean; gate?: Promise<void> };
type Help = { asked: Request[]; sent: Request[]; deleted: Request[]; open: HelpReply; send: HelpReply; remove: HelpReply };

/** The server's side of sending a photo; by default it takes photos and answers with a code. */
async function mockHelp(page: Page, setup: Partial<Help> = {}): Promise<Help> {
  const server: Help = {
    asked: [],
    sent: [],
    deleted: [],
    open: { json: { open: true, keep_days: 90 } },
    send: { status: 201, json: { code: CODE, delete_on: '2027-03-31' } },
    remove: { json: { deleted: true } },
    ...setup,
  };
  await page.route(/\/v1\/contributions(\/delete)?$/, async (route: Route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: { ...CORS, 'Access-Control-Allow-Headers': '*' } });
    const [list, reply] = request.url().endsWith('/delete')
      ? ([server.deleted, server.remove] as const)
      : request.method() === 'GET'
        ? ([server.asked, server.open] as const)
        : ([server.sent, server.send] as const);
    list.push(request);
    if (reply.gate) await reply.gate;
    if (reply.abort) return route.abort('failed');
    return route.fulfill({ status: reply.status ?? 200, headers: CORS, json: reply.json ?? {} });
  });
  return server;
}

async function noMatch(page: Page, setup: Partial<Help> = {}) {
  await mockApi(page, { scanReplies: [NO_MATCH] });
  const server = await mockHelp(page, setup);
  const { errors } = await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('No match');
  return { server, errors };
}

const helpButton = (page: Page) => page.getByRole('button', { name: 'Help improve ArtLens' });
const sendButton = (page: Page) => page.getByRole('button', { name: 'I agree, send this photo' });

/** The text fields and the photo's size in a request, read from its form. */
function formOf(request: Request) {
  const body = request.postDataBuffer()!.toString('latin1');
  const fields = Object.fromEntries([...body.matchAll(/name="(\w+)"\r\n\r\n([^\r]*)\r\n/g)].map((found) => [found[1], found[2]]));
  return { fields, hasPhoto: /name="image"; filename="photo.jpg"\r\nContent-Type: image\/jpeg/.test(body) };
}

test('nothing is sent until the visitor opens the question, names the artwork and agrees', async ({ page }) => {
  const { server, errors } = await noMatch(page);
  await helpButton(page).click();
  await expect(page.getByRole('heading', { name: 'Send this photo to ArtLens?' })).toBeFocused();
  // What is kept, why (testing and training too), for how long, and how to delete it.
  for (const words of ['What we keep', 'location and other hidden details are removed', 'test and train ArtLens', '90 days', 'a code that deletes it']) {
    await expect(page.locator('#help-form')).toContainText(words);
  }
  await expect(page.locator('#help-picture')).toHaveAttribute('src', /^blob:/);
  await expect(page.locator('#state')).toBeHidden(); // it would cover the buttons
  await expect(sendButton(page)).toBeDisabled();
  expect(server.sent).toHaveLength(0);
  await page.getByLabel('What is the artwork called?').fill(' Sunflowers ');
  await sendButton(page).click();
  await expect(page.locator('#help-code')).toHaveText(CODE);
  await expect(page.locator('#help-until')).toHaveText('31 Mar 2027');
  expect(server.sent).toHaveLength(1);
  expect(server.sent[0].headers()['x-api-key']).toBe('key-1');
  expect(formOf(server.sent[0])).toEqual({ fields: { consent: 'true', title: 'Sunflowers' }, hasPhoto: true });
  // The code and the photo are not kept in the browser.
  expect(await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]))).not.toContain('ABCD');
  expect(errors).toEqual([]);
});

test('the visitor can say they do not know the name', async ({ page }) => {
  const { server } = await noMatch(page);
  await helpButton(page).click();
  await page.getByLabel('What is the artwork called?').fill('typed first');
  await page.getByLabel("I don't know").check();
  await expect(page.getByLabel('What is the artwork called?')).toBeDisabled();
  await sendButton(page).click();
  await expect(page.locator('#help-code')).toHaveText(CODE);
  expect(formOf(server.sent[0]).fields).toEqual({ consent: 'true' });
});

test("Don't send sends nothing, and the next photo is asked about again", async ({ page }) => {
  const { server } = await noMatch(page);
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await page.getByRole('button', { name: "Don't send" }).click();
  await expect(helpButton(page)).toBeVisible();
  await page.getByRole('button', { name: 'Scan another' }).click();
  await takePhoto(page);
  await helpButton(page).click();
  await expect(page.getByLabel("I don't know")).not.toBeChecked();
  await expect(sendButton(page)).toBeDisabled();
  expect(server.sent).toHaveLength(0);
});

for (const [name, open] of [
  ['switched off', { json: { open: false, keep_days: 90 } }],
  ['an older server', { status: 404, json: { detail: 'Not Found' } }],
  ['no connection', { abort: true }],
  ['an odd answer', { json: { open: 'yes' } }],
] as [string, HelpReply][]) {
  test(`the button is not offered: ${name}`, async ({ page }) => {
    const { server } = await noMatch(page, { open });
    await expect.poll(() => server.asked.length).toBe(1);
    await expect(page.locator('#tips')).toBeVisible();
    await expect(page.locator('#help')).toBeHidden();
  });
}

test('the button is not offered after a match, nor after a refresh', async ({ page }) => {
  await mockApi(page, { scanReplies: [MATCH, NO_MATCH] });
  const server = await mockHelp(page);
  await openScanner(page);
  await takePhoto(page);
  await expect(page.locator('#result-title')).toHaveText('Wheat Field with Cypresses');
  expect(server.asked).toHaveLength(0);
  await page.getByRole('button', { name: 'Scan another' }).click();
  await takePhoto(page);
  await expect(helpButton(page)).toBeVisible();
  await page.reload();
  await expect(page.locator('#result-title')).toHaveText('No match');
  await expect(page.locator('#help')).toBeHidden(); // the photo is gone with the page
});

for (const [name, send, words] of [
  ['the daily limit', { status: 429, json: { detail: 'Too many photos today. Try again tomorrow.' } }, 'Too many photos today. Try again tomorrow.'],
  ['no connection', { abort: true }, "Can't reach ArtLens. Check your connection and try again."],
  ['an odd answer', { status: 201, json: { code: 5 } }, 'The server sent an unexpected answer.'],
] as [string, HelpReply, string][]) {
  test(`a photo that could not be sent says why and can be sent again: ${name}`, async ({ page }) => {
    const { server } = await noMatch(page, { send });
    await helpButton(page).click();
    await page.getByLabel("I don't know").check();
    await sendButton(page).click();
    await expect(page.locator('#help-state')).toHaveText(words);
    server.send = { status: 201, json: { code: CODE, delete_on: '2027-03-31' } };
    await sendButton(page).click();
    await expect(page.locator('#help-code')).toHaveText(CODE);
  });
}

test('the photo just sent can be deleted at once', async ({ page }) => {
  const { server } = await noMatch(page);
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  server.remove = { status: 503, json: { detail: 'Service unavailable. Try again shortly.' } };
  await page.getByRole('button', { name: 'Delete my photo now' }).click();
  await expect(page.locator('#help-state')).toHaveText('Service unavailable. Try again shortly.');
  await expect(page.locator('#help-code')).toHaveText(CODE); // still needed
  server.remove = { json: { deleted: true } };
  await page.getByRole('button', { name: 'Delete my photo now' }).click();
  await expect(page.locator('#help-state')).toHaveText('Your photo is deleted.');
  await expect(page.locator('#help-done')).toBeHidden();
  expect(formOf(server.deleted[1]).fields).toEqual({ code: CODE });
});

test('a photo sent earlier is deleted in Settings with its code', async ({ page }) => {
  await mockApi(page);
  const server = await mockHelp(page, { remove: { status: 404, json: { detail: 'No photo has this code. It may already be deleted.' } } });
  await openScanner(page);
  await page.getByRole('button', { name: 'Settings' }).click();
  await page.getByLabel('Code').fill(CODE);
  await page.getByRole('button', { name: 'Delete photo' }).click();
  await expect(page.locator('#sent-state')).toHaveText('No photo has this code. It may already be deleted.');
  await expect(page.getByLabel('Code')).toHaveValue(CODE);
  server.remove = { json: { deleted: true } };
  await page.getByRole('button', { name: 'Delete photo' }).click();
  await expect(page.locator('#sent-state')).toHaveText('Your photo is deleted.');
  await expect(page.getByLabel('Code')).toHaveValue('');
  expect(server.deleted.every((request) => !request.url().includes('ABCD'))).toBe(true);
});

test('a refused key is renewed once before the photo is sent', async ({ page }) => {
  const { server } = await noMatch(page);
  server.send = { status: 401, json: { detail: 'Invalid or missing API key' } };
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect(page.locator('#help-state')).toHaveText('Invalid or missing API key');
  expect(server.sent.map((request) => request.headers()['x-api-key'])).toEqual(['key-1', 'key-2']);
});

test('the question fits a phone without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await noMatch(page);
  await helpButton(page).click();
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(await fits()).toBeLessThanOrEqual(0);
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect(page.locator('#help-code')).toBeVisible();
  expect(await fits()).toBeLessThanOrEqual(0);
});

test('Return on the keyboard never sends the photo', async ({ page }) => {
  const { server } = await noMatch(page);
  await helpButton(page).click();
  await page.getByLabel('What is the artwork called?').fill('Sunflowers');
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('What is the artwork called?')).not.toBeFocused();
  await expect(page.locator('#help-state')).toHaveText('');
  expect(server.sent).toHaveLength(0);
  await expect(sendButton(page)).toBeEnabled();
});

/** A server that holds its answer to a sent photo until the test lets it go. */
function held() {
  let open = () => {};
  const gate = new Promise<void>((resolve) => (open = resolve));
  return { send: { status: 201, json: { code: CODE, delete_on: '2027-03-31' }, gate }, open };
}

test('while a photo is being sent, the page stays until its code is there', async ({ page }) => {
  const { send, open } = held();
  const { server } = await noMatch(page, { send });
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect(page.locator('#help-state')).toHaveText('Sending…');
  for (const name of ["Don't send", 'Scan another', 'Back']) await expect(page.locator('#result').getByRole('button', { name, exact: true })).toBeDisabled();
  await expect(sendButton(page)).toBeDisabled();
  open();
  await expect(page.locator('#help-code')).toHaveText(CODE);
  await expect(page.getByRole('button', { name: 'Scan another' })).toBeEnabled();
  expect(server.sent).toHaveLength(1);
});

test('leaving with the browser before the code arrives deletes the photo, and says so', async ({ page }) => {
  const { send, open } = held();
  const { server } = await noMatch(page, { send });
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect.poll(() => server.sent.length).toBe(1);
  await page.goBack();
  await expect(page.locator('#screen-camera')).toBeVisible();
  open();
  await expect.poll(() => server.deleted.length).toBe(1);
  await page.goForward();
  await expect(page.locator('#help-state')).toHaveText('You left before the code arrived, so the photo was not kept.');
  await expect(page.locator('#help-code')).toHaveText('');
});

test('a server that never answers does not keep the visitor on the page', async ({ page }) => {
  await page.addInitScript(() => {
    const real = AbortSignal.timeout.bind(AbortSignal);
    AbortSignal.timeout = (ms) => real(ms / 30); // 1.5 s instead of 45
  });
  const { send, open } = held();
  await noMatch(page, { send });
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect(page.locator('#help-state')).toHaveText("Can't reach ArtLens. Check your connection and try again.");
  await expect(page.getByRole('button', { name: 'Scan another' })).toBeEnabled();
  open();
});

test('a photo whose code nobody would see is deleted again', async ({ page }) => {
  const { send, open } = held();
  const { server } = await noMatch(page, { send });
  await helpButton(page).click();
  await page.getByLabel("I don't know").check();
  await sendButton(page).click();
  await expect.poll(() => server.sent.length).toBe(1);
  await page.goBack(); // the browser's own Back can't be stopped
  await takePhoto(page);
  await expect.poll(() => server.asked.length).toBe(2);
  open();
  await expect.poll(() => server.deleted.length).toBe(1);
  expect(formOf(server.deleted[0]).fields).toEqual({ code: CODE });
  await expect(page.locator('#help-done')).toBeHidden();
  await expect(helpButton(page)).toBeVisible();
});
