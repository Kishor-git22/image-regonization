import { expect, type Page, type Request, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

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
  expect(csp).toContain(`connect-src 'self' ${API};`);
  expect(csp).toContain("img-src 'self' blob: https://images.metmuseum.org;");
  expect(csp).toContain("script-src 'self';");
  expect(response!.headers()['permissions-policy']).toContain('camera=()');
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
