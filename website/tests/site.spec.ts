import { expect, type Page, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

// The museums' servers are never called in tests: every picture gets this 1x1 PNG.
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
const CATALOGUE: { id: string; title: string; artist: string | null; museum: string }[] = JSON.parse(
  readFileSync(new URL('../data/catalogue.json', import.meta.url), 'utf8'),
);

async function openSite(page: Page, errors: string[] = []) {
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await page.route('https://images.metmuseum.org/**', (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
  const response = await page.goto('/');
  await expect(page.getByRole('status')).toHaveText(/artworks?$/);
  return response;
}

test('loads every artwork with no errors, under the strict security headers', async ({ page }) => {
  const errors: string[] = [];
  const response = await openSite(page, errors);
  const headers = response!.headers();
  expect(headers['content-security-policy']).toContain("script-src 'self'");
  expect(headers['content-security-policy']).toContain("img-src 'self' blob: https://images.metmuseum.org https://images2.metmuseum.org;");
  expect(headers['x-content-type-options']).toBe('nosniff');
  expect(headers['referrer-policy']).toBe('no-referrer');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Point your phone at a painting. Know what it is.');
  await expect(page.getByRole('status')).toHaveText(`${CATALOGUE.length.toLocaleString('en')} artworks`);
  await expect(page.locator('#grid > li')).toHaveCount(48);
  expect(errors).toEqual([]);
});

test('search finds by title or artist, ignores case, accents and punctuation', async ({ page }) => {
  await openSite(page);
  const artist = CATALOGUE.find((a) => a.artist && /renoir/i.test(a.artist))!.artist!;
  const expected = CATALOGUE.filter((a) => `${a.title} ${a.artist ?? ''}`.toLowerCase().includes('renoir')).length;
  await page.getByLabel('Search title or artist').fill('RENOIR,');
  await expect(page.getByRole('status')).toHaveText(`${expected} artwork${expected === 1 ? '' : 's'}`);
  await expect(page.locator('#grid .meta').first()).toContainText(/Renoir/);
  expect(artist).toMatch(/Renoir/);
  await page.getByLabel('Search title or artist').fill('zzzz-no-such-artwork');
  await expect(page.getByRole('status')).toHaveText('No artworks match.');
  await expect(page.locator('#grid > li')).toHaveCount(0);
});

test('with one museum in the data, there is no museum filter', async ({ page }) => {
  await openSite(page);
  expect(new Set(CATALOGUE.map((a) => a.museum))).toEqual(new Set(['The Met']));
  await expect(page.locator('#museum')).toBeHidden();
});

test('with several museums, the filter offers each and shows one museum only', async ({ page }) => {
  const sample = [
    { id: 'met:1', title: 'A', artist: 'X', date: null, museum: 'The Met', page: null, image: 'https://images.metmuseum.org/a.jpg' },
    { id: 'met:2', title: 'B', artist: 'Y', date: null, museum: 'The Met', page: null, image: 'https://images.metmuseum.org/b.jpg' },
    { id: 'x:1', title: 'C', artist: 'Z', date: null, museum: 'Another Museum', page: null, image: 'https://images.metmuseum.org/c.jpg' },
  ];
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(sample) }));
  await openSite(page);
  const museum = page.getByLabel('Museum', { exact: true });
  await expect(museum).toBeVisible();
  await expect(museum.locator('option')).toHaveText(['All museums', 'Another Museum', 'The Met']);
  await museum.selectOption('The Met');
  await expect(page.getByRole('status')).toHaveText('2 artworks');
  for (const meta of await page.locator('#grid .meta').allTextContents()) expect(meta).toContain('The Met');
});

test('pages move forward and back, and stop at the ends', async ({ page }) => {
  await openSite(page);
  const pages = Math.ceil(CATALOGUE.length / 48);
  await expect(page.locator('#page')).toHaveText(`Page 1 of ${pages}`);
  await expect(page.getByRole('button', { name: 'Previous' })).toBeDisabled();
  const first = await page.locator('#grid .title').first().textContent();
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.locator('#page')).toHaveText(`Page 2 of ${pages}`);
  expect(await page.locator('#grid .title').first().textContent()).not.toBe(first);
  await page.getByRole('button', { name: 'Previous' }).click();
  await expect(page.locator('#page')).toHaveText(`Page 1 of ${pages}`);
  await page.getByLabel('Search title or artist').fill(CATALOGUE[0].title);
  await expect(page.getByRole('button', { name: 'Next' })).toBeDisabled();
});

test('tapping an artwork shows it large with a safe link to the museum, and closes', async ({ page }) => {
  await openSite(page);
  await page.locator('#grid .card').first().click();
  const viewer = page.getByRole('dialog');
  await expect(viewer).toBeVisible();
  await expect(viewer.getByRole('heading')).toHaveText(CATALOGUE[0].title);
  await expect(page.locator('#viewer-image')).toHaveAttribute('src', /^https:\/\/images\.metmuseum\.org\//);
  const link = viewer.getByRole('link', { name: "See it on the museum's website" });
  await expect(link).toHaveAttribute('href', /^https:\/\/www\.metmuseum\.org\//);
  await expect(link).toHaveAttribute('target', '_blank');
  await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await viewer.getByRole('button', { name: 'Close' }).click();
  await expect(viewer).toBeHidden();
});

test('the keyboard can open an artwork and Escape closes it', async ({ page }) => {
  await openSite(page);
  await page.locator('#grid .card').first().focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();
});

test('data with markup or unsafe links is shown as text and never followed', async ({ page }) => {
  let dialogs = 0;
  page.on('dialog', () => (dialogs += 1));
  await page.route('**/data/catalogue.json', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify([
        {
          id: 'met:1',
          title: '<img src=x onerror=alert(1)>',
          artist: '<script>alert(2)</script>',
          date: null,
          museum: 'The Met',
          page: 'javascript:alert(3)',
          image: 'https://evil.example/x.png',
        },
      ]),
    }),
  );
  await openSite(page);
  await expect(page.locator('#grid .title')).toHaveText('<img src=x onerror=alert(1)>');
  await expect(page.locator('#grid script, #grid img[src="x"]')).toHaveCount(0);
  await expect(page.locator('#grid img')).not.toHaveAttribute('src', /evil/);
  await page.locator('#grid .card').click();
  await expect(page.getByRole('link', { name: "See it on the museum's website" })).toBeHidden();
  expect(dialogs).toBe(0);
});

test('an artwork with no usable picture shows no image in the viewer', async ({ page }) => {
  const sample = [
    { id: 'met:1', title: 'Good', artist: 'X', date: null, museum: 'The Met', page: null, image: 'https://images.metmuseum.org/a.jpg' },
    { id: 'met:2', title: 'Bad', artist: 'Y', date: null, museum: 'The Met', page: null, image: 'https://evil.example/b.jpg' },
  ];
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(sample) }));
  await openSite(page);
  await page.locator('#grid .card').first().click();
  await expect(page.locator('#viewer-image')).toBeVisible();
  await page.getByRole('button', { name: 'Close' }).click();
  await page.locator('#grid .card').nth(1).click();
  await expect(page.getByRole('dialog').getByRole('heading')).toHaveText('Bad');
  await expect(page.locator('#viewer-image')).toBeHidden();
  await expect(page.locator('#viewer-image')).not.toHaveAttribute('src', /.*/);
});

test('a release missing its list of changes still shows with the others', async ({ page }) => {
  const releases = [
    { version: '2.0.0', date: '2026-12-08' },
    { version: '1.0.0', date: '2026-12-01', changes: [{ kind: 'fix', text: 'fail closed' }] },
  ];
  await page.route('**/data/updates.json', (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(releases) }));
  await openSite(page);
  await expect(page.locator('#releases > li')).toHaveCount(2);
  await expect(page.locator('#releases > li').first()).toContainText('Small improvements behind the scenes.');
  await expect(page.locator('#releases > li').nth(1)).toContainText('fail closed');
});

test('says so when the artworks cannot be loaded', async ({ page }) => {
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ status: 503, body: '' }));
  await page.goto('/');
  await expect(page.getByRole('status')).toHaveText('The artworks could not be loaded. Please try again later.');
});

test('shows the latest releases with what is new and what was fixed', async ({ page }) => {
  await openSite(page);
  const releases = JSON.parse(readFileSync(new URL('../data/updates.json', import.meta.url), 'utf8'));
  await expect(page.locator('#releases > li')).toHaveCount(releases.length);
  await expect(page.locator('#releases h3').first()).toContainText(`Version ${releases[0].version}`);
  await expect(page.locator('#releases .tag').first()).toHaveText(/^(New|Fixed)$/);
});

test('Android downloads the signed APK from this site, with its version, size and checksum', async ({ page, request }) => {
  const android = JSON.parse(readFileSync(new URL('../data/android.json', import.meta.url), 'utf8'));
  await openSite(page);
  const link = page.getByRole('link', { name: 'Download for Android' });
  await expect(link).toHaveAttribute('href', '/downloads/ArtLens.apk');
  await expect(link).toHaveAttribute('download', 'ArtLens.apk');
  await expect(page.locator('#android-details')).toHaveText(
    `Version ${android.version} · ${Math.max(1, Math.round(android.size / 1_000_000))} MB · SHA-256 ${android.sha256}`,
  );
  const response = await request.get('/downloads/ArtLens.apk');
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toBe('application/vnd.android.package-archive');
  expect(response.headers()['content-disposition']).toBe('attachment; filename="ArtLens.apk"');
  expect(response.headers()['x-content-type-options']).toBe('nosniff');
  const body = await response.body();
  expect(body.length).toBe(android.size);
  expect(createHash('sha256').update(body).digest('hex')).toBe(android.sha256);
  expect(body.subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04])); // a zip, as every APK is
});

const GOOD_ANDROID = { version: '1.0.0', size: 59_880_280, sha256: 'a'.repeat(64), date: '2026-12-08' };
const BAD_ANDROID: [string, { status?: number; body: string }][] = [
  ['missing (404)', { status: 404, body: '' }],
  ['not JSON', { body: 'not json' }],
  ['null', { body: 'null' }],
  ['a version that is not x.y.z', { body: JSON.stringify({ ...GOOD_ANDROID, version: '<b>1</b>' }) }],
  ['a size with decimals', { body: JSON.stringify({ ...GOOD_ANDROID, size: 1.5 }) }],
  ['a size as text', { body: JSON.stringify({ ...GOOD_ANDROID, size: '60000000' }) }],
  ['a checksum one character short', { body: JSON.stringify({ ...GOOD_ANDROID, sha256: 'a'.repeat(63) }) }],
  ['a checksum in capitals', { body: JSON.stringify({ ...GOOD_ANDROID, sha256: 'A'.repeat(64) }) }],
];

for (const [name, reply] of BAD_ANDROID) {
  test(`Android details are left out when android.json is ${name}, and the link stays`, async ({ page }) => {
    await page.route('**/data/android.json', (route) =>
      route.fulfill({ status: reply.status ?? 200, contentType: 'application/json', body: reply.body }),
    );
    await openSite(page);
    await expect(page.getByRole('link', { name: 'Download for Android' })).toBeVisible();
    await expect(page.locator('#android-details')).toHaveText('');
  });
}

test('a tiny APK is shown as 1 MB, never 0 MB', async ({ page }) => {
  await page.route('**/data/android.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...GOOD_ANDROID, size: 1 }) }),
  );
  await openSite(page);
  await expect(page.locator('#android-details')).toHaveText(`Version 1.0.0 · 1 MB · SHA-256 ${'a'.repeat(64)}`);
});

test('the APK details are cached as briefly as the APK, so the checksum always matches the file', async ({ request }) => {
  const details = await request.get('/data/android.json');
  const apk = await request.get('/downloads/ArtLens.apk');
  expect(details.headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
  expect(apk.headers()['cache-control']).toBe(details.headers()['cache-control']);
  expect((await request.get('/data/catalogue.json')).headers()['cache-control']).toContain('max-age=3600');
});

test('iPhone (advanced) downloads the unsigned app from this site, with its version, size, iOS and checksum', async ({ page, request }) => {
  const ios = JSON.parse(readFileSync(new URL('../data/ios.json', import.meta.url), 'utf8'));
  await openSite(page);
  const link = page.getByRole('link', { name: 'Download for iPhone (advanced)' });
  await expect(link).toHaveAttribute('href', '/downloads/ArtLens.ipa');
  await expect(link).toHaveAttribute('download', 'ArtLens.ipa');
  await expect(page.locator('#ios-details')).toHaveText(
    `Version ${ios.version} · ${Math.max(1, Math.round(ios.size / 1_000_000))} MB · iOS ${ios.min_ios} or newer · SHA-256 ${ios.sha256}`,
  );
  const response = await request.get('/downloads/ArtLens.ipa');
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toBe('application/octet-stream');
  expect(response.headers()['content-disposition']).toBe('attachment; filename="ArtLens.ipa"');
  expect(response.headers()['x-content-type-options']).toBe('nosniff');
  expect(response.headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
  expect((await request.get('/data/ios.json')).headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
  const body = await response.body();
  expect(body.length).toBe(ios.size);
  expect(createHash('sha256').update(body).digest('hex')).toBe(ios.sha256);
  expect(body.subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04])); // a zip, as every .ipa is
  // The APK keeps its own type and name: the two downloads never share headers.
  expect((await request.get('/downloads/ArtLens.apk')).headers()['content-disposition']).toBe('attachment; filename="ArtLens.apk"');
});

test('the iPhone app steps link only to the official AltStore and SideStore sites, and point to the easier scanner', async ({ page }) => {
  await openSite(page);
  const section = page.locator('.download', { has: page.locator('#ios-download') });
  await expect(section.getByRole('link', { name: 'altstore.io' })).toHaveAttribute('href', 'https://altstore.io');
  await expect(section.getByRole('link', { name: 'sidestore.io' })).toHaveAttribute('href', 'https://sidestore.io');
  await expect(section.getByRole('link', { name: 'the web scanner' })).toHaveAttribute('href', '/scan');
  await expect(section).toContainText('every 7 days');
  await expect(section).toContainText('3 sideloaded apps including AltStore or SideStore');
});

const GOOD_IOS = { version: '1.0.0', size: 45_000_000, sha256: 'b'.repeat(64), min_ios: '16.4', date: '2026-12-09' };
const BAD_IOS: [string, { status?: number; body: string }][] = [
  ['missing (404)', { status: 404, body: '' }],
  ['not JSON', { body: 'not json' }],
  ['null', { body: 'null' }],
  ['a version that is not x.y.z', { body: JSON.stringify({ ...GOOD_IOS, version: '<b>1</b>' }) }],
  ['a size as text', { body: JSON.stringify({ ...GOOD_IOS, size: '45000000' }) }],
  ['a checksum one character short', { body: JSON.stringify({ ...GOOD_IOS, sha256: 'b'.repeat(63) }) }],
  ['no minimum iOS', { body: JSON.stringify({ ...GOOD_IOS, min_ios: undefined }) }],
  ['a minimum iOS with markup', { body: JSON.stringify({ ...GOOD_IOS, min_ios: '<img src=x>' }) }],
  ['a minimum iOS as a number', { body: JSON.stringify({ ...GOOD_IOS, min_ios: 16.4 }) }],
  ['a minimum iOS with too many parts', { body: JSON.stringify({ ...GOOD_IOS, min_ios: '16.4.1.2' }) }],
  ['a minimum iOS with too many digits', { body: JSON.stringify({ ...GOOD_IOS, min_ios: '123' }) }],
  ['an empty minimum iOS', { body: JSON.stringify({ ...GOOD_IOS, min_ios: '' }) }],
  ['a minimum iOS with trailing text', { body: JSON.stringify({ ...GOOD_IOS, min_ios: '16.4 beta' }) }],
  ['a size with decimals', { body: JSON.stringify({ ...GOOD_IOS, size: 1.5 }) }],
  ['a negative size', { body: JSON.stringify({ ...GOOD_IOS, size: -1 }) }],
  ['a size of zero', { body: JSON.stringify({ ...GOOD_IOS, size: 0 }) }],
];

for (const [name, reply] of BAD_IOS) {
  test(`iPhone app details are left out when ios.json is ${name}, and the link stays`, async ({ page }) => {
    await page.route('**/data/ios.json', (route) =>
      route.fulfill({ status: reply.status ?? 200, contentType: 'application/json', body: reply.body }),
    );
    await openSite(page);
    await expect(page.getByRole('link', { name: 'Download for iPhone (advanced)' })).toBeVisible();
    await expect(page.locator('#ios-details')).toHaveText('');
  });
}

for (const minIos of ['16.4', '17', '16.4.1']) {
  test(`good iPhone app details are shown, with minimum iOS ${minIos}`, async ({ page }) => {
    await page.route('**/data/ios.json', (route) =>
      route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...GOOD_IOS, min_ios: minIos }) }),
    );
    await openSite(page);
    await expect(page.locator('#ios-details')).toHaveText(`Version 1.0.0 · 45 MB · iOS ${minIos} or newer · SHA-256 ${'b'.repeat(64)}`);
  });
}

test('iPhone opens the web scanner on this site, and nothing is left "coming soon"', async ({ page }) => {
  await openSite(page);
  await expect(page.getByRole('link', { name: 'Open on iPhone' })).toHaveAttribute('href', '/scan');
  await expect(page.getByText('Coming soon')).toHaveCount(0);
});

test('every control has a name and every picture is described by its button', async ({ page }) => {
  await openSite(page);
  for (const button of await page.locator('button').all()) {
    const name = (await button.getAttribute('aria-label')) || (await button.textContent());
    expect(name?.trim()).toBeTruthy();
  }
  expect(await page.locator('#grid img:not([alt])').count()).toBe(0);
  await expect(page.locator('#grid .card').first()).toHaveAttribute('aria-label', /\. Show it large$/);
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
});

test('fits a phone screen without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await openSite(page);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  const columns = await page.locator('#grid').evaluate((grid) => getComputedStyle(grid).gridTemplateColumns.split(' ').length);
  expect(columns).toBe(2);
});

test('the footer links to the public status page, opened safely', async ({ page }) => {
  await openSite(page);
  const status = page.getByRole('contentinfo').getByRole('link', { name: 'App status' });
  await expect(status).toBeVisible();
  await expect(status).toHaveAttribute('href', 'https://artlens.betteruptime.com/');
  await expect(status).toHaveAttribute('rel', 'noopener noreferrer');
});
