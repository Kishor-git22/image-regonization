import { API, callable } from './api.mjs';
import { mockLive } from './live';
import { openMenu } from './menu';
import { expect, type Page, test } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { recordCoverage } from './record-coverage';

recordCoverage('/app.js', '/releases.js');

// The museums' servers are never called in tests: every picture gets this 1x1 PNG.
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
/** The Met's picture server, and our own copies of Chicago's pictures (#559). */
const PICTURES = /^https:\/\/(images\.metmuseum\.org|kishor-git22\.github\.io\/artlens-pictures)\//;
type Artwork = { id: string; title: string; artist: string | null; museum: string; image: string; medium: string | null; kind: string };
const DATA: Artwork[] = JSON.parse(readFileSync(new URL('../data/catalogue.json', import.meta.url), 'utf8'));
/** The famous works of app.js that open the list. */
const WELL_KNOWN = /WELL_KNOWN = \[([^\]]+)\]/.exec(readFileSync(new URL('../app.js', import.meta.url), 'utf8'))![1].match(/(met|aic):\d+/g)!;
const ordered = (artworks: Artwork[]) => [...WELL_KNOWN.map((id) => artworks.find((a) => a.id === id)).filter((a) => a !== undefined), ...artworks.filter((a) => !WELL_KNOWN.includes(a.id))];
const CATALOGUE = ordered(DATA);

// Fixed dashboard figures: the KPI report rewrites the real ones, and a new model must not fail a layout test.
const KPI = readFileSync(new URL('./kpi-fixture.json', import.meta.url), 'utf8');

type View = '' | '#download' | '#catalogue' | '#updates';

const GITHUB = 'https://api.github.com/**';

/** GitHub's public release list; by default it cannot be reached, so the saved list shows. */
async function mockGitHub(page: Page, answer?: unknown, status = 200) {
  await page.route(GITHUB, (route) =>
    answer === undefined ? route.abort() : route.fulfill({ status, headers: { 'Access-Control-Allow-Origin': '*' }, contentType: 'application/json', body: JSON.stringify(answer) }),
  );
}

/** The dashboard and the team page ask our server: a test never reaches the real one. */
async function mockApi(page: Page) {
  await page.route(`${API}/**`, (route) => route.abort());
  await mockLive(page);
}

async function openSite(page: Page, view: View = '#catalogue', errors: string[] = []) {
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
  await mockGitHub(page);
  const response = await page.goto(`/${view}`);
  if (view === '#catalogue') await expect(page.getByRole('status')).toHaveText(/artworks?$/);
  return response;
}

test('loads every artwork with no errors, under the strict security headers', async ({ page }) => {
  const errors: string[] = [];
  const response = await openSite(page, '#catalogue', errors);
  const headers = response!.headers();
  expect(headers['content-security-policy']).toContain("script-src 'self'");
  expect(headers['content-security-policy']).toContain("img-src 'self' blob: https://images.metmuseum.org https://images2.metmuseum.org https://kishor-git22.github.io/artlens-pictures/;");
  expect(headers['x-content-type-options']).toBe('nosniff');
  expect(headers['referrer-policy']).toBe('no-referrer');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Artworks');
  await expect(page.getByRole('status')).toHaveText(`${CATALOGUE.length.toLocaleString('en')} artworks`);
  expect(await page.locator('#grid > li').count()).toBeGreaterThanOrEqual(48);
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
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ json: DATA.filter((a) => a.museum === 'The Met').slice(0, 3) }));
  await openSite(page);
  await expect(page.getByRole('status')).toHaveText('3 artworks');
  await expect(page.locator('#grid .meta', { hasText: 'The Met' })).toHaveCount(0); // said only where there are several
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

test('both museums are listed, together from the start and each on its own', async ({ page }) => {
  await openSite(page);
  const museum = page.getByLabel('Museum', { exact: true });
  await expect(museum.locator('option')).toHaveText(['All museums', 'Art Institute of Chicago', 'The Met']);
  for (const name of ['Art Institute of Chicago', 'The Met']) {
    await museum.selectOption('');
    expect((await page.locator('#grid .meta').allTextContents()).slice(0, 4).join()).toContain(name);
    await museum.selectOption(name);
    const works = CATALOGUE.filter((a) => a.museum === name);
    expect(works.length).toBeGreaterThan(4_000);
    await expect(page.getByRole('status')).toHaveText(`${works.length.toLocaleString('en')} artworks`);
    await expect(page.locator('#grid .title').first()).toHaveText(works[0].title);
  }
});

test("a Chicago artwork opens large with our copy of its picture and the museum's own page", async ({ page }) => {
  await openSite(page);
  await page.getByLabel('Search title or artist').fill('Paris Street; Rainy Day');
  await page.getByRole('button', { name: /^Paris Street; Rainy Day/ }).click();
  await expect(page.locator('#viewer-image')).toHaveAttribute('src', 'https://kishor-git22.github.io/artlens-pictures/aic/20684.webp');
  await expect.poll(() => page.locator('#viewer-image').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(1); // the security headers let it load
  await expect(page.locator('#viewer-meta')).toContainText('Art Institute of Chicago');
  await expect(page.getByRole('link', { name: "See it on the museum's website" })).toHaveAttribute('href', 'https://www.artic.edu/artworks/20684');
});

test('scrolling keeps adding artworks, in order and without repeats, until the last one', async ({ page }) => {
  await page.route('**/data/catalogue.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(DATA.slice(0, 200)) }),
  );
  await openSite(page);
  const cards = page.locator('#grid > li');
  expect(await cards.count()).toBeLessThan(200);
  await expect(page.getByRole('button', { name: /^(Next|Previous)$/ })).toHaveCount(0);
  await expect(async () => {
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect(cards).toHaveCount(200, { timeout: 200 });
  }).toPass();
  await expect(page.locator('#grid .title')).toHaveText(ordered(DATA.slice(0, 200)).map((artwork) => artwork.title.trim()));
  await expect(page.getByRole('status')).toHaveText('200 artworks');
});

test('the medium filters show every kind with its count, and only that kind when chosen', async ({ page }) => {
  await openSite(page);
  const filters = page.getByRole('group', { name: 'Filter by medium' });
  const kinds = [...new Set(CATALOGUE.map((artwork) => artwork.kind))];
  await expect(filters.getByRole('button')).toHaveCount(kinds.length + 1);
  await expect(filters.getByRole('button').first()).toHaveText(`All (${CATALOGUE.length.toLocaleString('en')})`);
  await expect(filters.getByRole('button').last()).toHaveText(/^Other \(/);
  for (const kind of kinds) {
    const count = CATALOGUE.filter((artwork) => artwork.kind === kind).length.toLocaleString('en');
    await expect(filters.getByRole('button', { name: `${kind} (${count})`, exact: true })).toBeVisible();
  }
  // Below the search, which stands with the title.
  const [above, below] = [await page.locator('#search').boundingBox(), await filters.boundingBox()];
  expect(above!.y + above!.height).toBeLessThanOrEqual(below!.y);
  await expect(filters.getByRole('button', { pressed: true })).toHaveText(/^All /);
  const oils = CATALOGUE.filter((artwork) => artwork.kind === 'Oil');
  await page.evaluate(() => window.scrollTo(0, 1500));
  await filters.getByRole('button', { name: /^Oil / }).click(); // still in view after scrolling
  await expect(page.getByRole('status')).toHaveText(`${oils.length.toLocaleString('en')} artworks`);
  await expect(filters.getByRole('button', { pressed: true })).toHaveText(`Oil (${oils.length.toLocaleString('en')})`);
  await expect(page.locator('#grid .title').first()).toHaveText(oils[0].title);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  // Together with the search, and back to everything.
  await page.getByLabel('Search title or artist').fill('renoir');
  const found = oils.filter((artwork) => `${artwork.title} ${artwork.artist ?? ''}`.toLowerCase().includes('renoir')).length;
  await expect(page.getByRole('status')).toHaveText(`${found} artworks`);
  await page.getByLabel('Search title or artist').fill('');
  await filters.getByRole('button', { name: /^All / }).click();
  await expect(page.getByRole('status')).toHaveText(`${CATALOGUE.length.toLocaleString('en')} artworks`);
});

test('an artwork opened large also shows its medium', async ({ page }) => {
  await openSite(page);
  await page.locator('#grid .card').first().click();
  await expect(page.locator('#viewer-meta')).toContainText(CATALOGUE[0].medium!);
});

test('a card shows its picture, title, artist and medium, in that order', async ({ page }) => {
  await openSite(page);
  const card = page.locator('#grid .card').first();
  const { title, kind } = CATALOGUE.find((artwork) => artwork.title === 'Wheat Field with Cypresses')!;
  await expect(card.locator('.title')).toHaveText(title);
  await expect(card.locator('.label')).toHaveText(kind);
  expect(await card.locator('> *').evaluateAll((parts) => parts.map((part) => part.className || part.tagName))).toEqual(['IMG', 'title', 'meta', 'label']);
});

test('without mediums in the data, there are no medium filters', async ({ page }) => {
  const sample = [{ id: 'met:1', title: 'A', artist: 'X', date: null, museum: 'The Met', page: null, image: 'https://images.metmuseum.org/a.jpg' }];
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(sample) }));
  await openSite(page);
  await expect(page.locator('#kinds')).toBeHidden();
  await expect(page.locator('#grid .card .label')).toHaveCount(0);
});

test('the line about the artworks is a single line on a computer', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openSite(page);
  const line = page.locator('#catalogue .lead');
  expect(await line.evaluate((p) => p.getClientRects().length && p.clientHeight / parseFloat(getComputedStyle(p).lineHeight))).toBeLessThan(1.5);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);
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

test('says so when the artworks cannot be loaded, and opening them again tries again', async ({ page }) => {
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ status: 503, body: '' }));
  await page.goto('/#catalogue');
  await expect(page.getByRole('status')).toHaveText('The artworks could not be loaded. Please try again later.');
  await page.unroute('**/data/catalogue.json');
  await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
  await mockGitHub(page);
  await openMenu(page);
  await page.getByRole('banner').getByRole('link', { name: 'Releases' }).click();
  await openMenu(page);
  await page.getByRole('banner').getByRole('link', { name: 'Artworks' }).click();
  await expect(page.getByRole('status')).toHaveText(/ artworks$/);
});

const note = (version: string, date: string, body: string, more = {}) => ({ tag_name: `v${version}`, published_at: `${date}T10:00:00Z`, draft: false, prerelease: false, body, ...more });
const NOTES = `## [2.1.0](https://github.com/o/r/compare/v2.0.0...v2.1.0) (2026-12-23)

### Features

* **ai:** add the new model ([#4](https://github.com/o/r/issues/4)) ([1d6cbd7](https://github.com/o/r/commit/1d6cbd79))
* **ai:** add the new model ([#4](https://github.com/o/r/issues/4)) ([dc42f1c](https://github.com/o/r/commit/dc42f1c2))

### Bug Fixes

* keep <img src=x onerror=alert(1)> as text, see [the docs](javascript:alert(2)) ([aaaaaaa](https://github.com/o/r/commit/aaaaaaa)), closes [#9](https://github.com/o/r/issues/9)

### Performance

* **api:** answer faster ([bbbbbbb](https://github.com/o/r/commit/bbbbbbb)), refs [#8](https://github.com/o/r/issues/8)

### Maintenance

* **kpi:** update the KPI report ([ccccccc](https://github.com/o/r/commit/ccccccc))
`;

test('a new release on GitHub shows by itself: date, release, short lines by kind, and a link to more', async ({ page }) => {
  await page.route(GITHUB, (route) =>
    route.fulfill({
      headers: { 'Access-Control-Allow-Origin': '*' },
      json: [note('9.9.9', '2026-12-24', NOTES, { draft: true }), note('9.9.8', '2026-12-24', NOTES, { prerelease: true }), { tag_name: 'nightly' }, null, note('2.1.0', '2026-12-23', NOTES), note('2.0.1', '2026-12-23', ''), note('2.0.0', '2026-12-22', '')],
    }),
  );
  await page.goto('/#updates');
  // By date: each date once, with its releases below it.
  const days = page.locator('#releases > li');
  await expect(days.getByRole('heading', { level: 2 })).toHaveText(['2026-12-23', '2026-12-22']);
  await expect(days.first().getByRole('heading', { level: 3 })).toHaveText(['Release 2.1.0', 'Release 2.0.1']);
  await expect(days.nth(1).getByRole('heading', { level: 3 })).toHaveText(['Release 2.0.0']);
  const cards = page.locator('.release');
  await expect(cards.first().locator('ul li')).toHaveText([
    'Feature – Add the new model',
    'Bug fix – Keep <img src=x onerror=alert(1)> as text, see the docs',
    'Improvement – Answer faster',
  ]);
  await expect(page.locator('#releases img')).toHaveCount(0);
  const more = cards.first().getByRole('link', { name: 'More on GitHub about release 2.1.0 (opens in a new tab)' });
  await expect(more).toHaveAttribute('href', 'https://github.com/Kishor-git22/image-regonization/releases/tag/v2.1.0');
  for (const link of await page.locator('#updates a').all()) {
    await expect(link).toHaveAttribute('target', '_blank');
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
  await expect(cards.nth(1)).toContainText('Improvement – Small improvements behind the scenes.');
  // One by one: each below the one before.
  const [first, second] = [await cards.first().boundingBox(), await cards.nth(1).boundingBox()];
  expect(second!.y).toBeGreaterThanOrEqual(first!.y + first!.height);
  expect(second!.x).toBe(first!.x);
  await expect(page.getByRole('link', { name: 'All releases on GitHub (opens in a new tab)' })).toHaveAttribute('href', 'https://github.com/Kishor-git22/image-regonization/releases');
});

for (const [name, answer, status] of [
  ['cannot be reached', undefined, 200],
  ['has had too many visits', { message: 'API rate limit exceeded' }, 403],
  ['answers something else', { oops: true }, 200],
  ['has no releases', [], 200],
] as [string, unknown, number][]) {
  test(`the saved releases stay when GitHub ${name}`, async ({ page }) => {
    const releases = JSON.parse(readFileSync(new URL('../data/updates.json', import.meta.url), 'utf8'));
    await mockGitHub(page, answer, status);
    const asked = page.waitForEvent('request', (request) => request.url().startsWith('https://api.github.com/'));
    await page.goto('/#updates');
    await asked;
    await expect(page.locator('#releases h3').first()).toHaveText(`Release ${releases[0].version}`);
    await expect(page.getByRole('status').filter({ hasText: 'this list may be missing the newest releases' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight)).toBe(true);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('#releases h3').first()).toHaveText(`Release ${releases[0].version}`);
  });
}

test('the note about an old list goes away once GitHub answers', async ({ page }) => {
  await mockGitHub(page, { message: 'API rate limit exceeded' }, 403);
  await page.goto('/#updates');
  await expect(page.locator('#releases-old')).toContainText('newest releases');
  await page.unroute(GITHUB);
  await mockGitHub(page, [note('9.0.0', '2026-12-24', '### Features\n\n* new')]);
  await page.evaluate(() => (location.hash = '#catalogue'));
  await page.evaluate(() => (location.hash = '#updates'));
  await expect(page.locator('#releases h3')).toHaveText(['Release 9.0.0']);
  await expect(page.locator('#releases-old')).toHaveText('');
});

test('a slow earlier visit does not mark a newer list as old', async ({ page }) => {
  let refuse = () => {};
  const held = new Promise<void>((resolve) => (refuse = resolve));
  let asked = 0;
  await page.route(GITHUB, async (route) => {
    if (++asked === 1) {
      await held;
      return route.fulfill({ status: 403, headers: { 'Access-Control-Allow-Origin': '*' }, json: {} });
    }
    return route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: [note('9.0.0', '2026-12-24', '### Features\n\n* new')] });
  });
  await page.goto('/#updates');
  await expect.poll(() => asked).toBe(1);
  await page.evaluate(() => (location.hash = '#catalogue'));
  await expect(page.locator('#releases')).toBeHidden();
  await page.evaluate(() => (location.hash = '#updates'));
  await expect(page.locator('#releases h3')).toHaveText(['Release 9.0.0']);
  const refused = page.waitForResponse((response) => response.status() === 403);
  refuse();
  await (await refused).finished();
  await page.evaluate(() => new Promise((done) => setTimeout(done, 100)));
  await expect(page.locator('#releases-old')).toHaveText('');
});

test('with no list at all, only the error shows', async ({ page }) => {
  await mockGitHub(page);
  await page.route('**/data/updates.json', (route) => route.abort());
  await page.goto('/#updates');
  await expect(page.locator('#releases')).toContainText('could not be loaded');
  await page.waitForLoadState('networkidle');
  await expect(page.locator('#releases-old')).toHaveText('');
});

test('the saved releases show no issue numbers, and the same change once', async ({ page }) => {
  const change = (words: string) => ({ kind: 'fix', text: words });
  await page.route('**/data/updates.json', (route) =>
    route.fulfill({ json: [{ version: '1.2.3', date: '2026-12-22', changes: [change('ai: follow it (#422)'), change('ai: follow it'), change('allow it (30 days), refs #7')] }] }),
  );
  await openSite(page, '#updates');
  await expect(page.locator('.release ul li')).toHaveText(['Bug fix – Follow it', 'Bug fix – Allow it (30 days)']);
});

test('GitHub is asked only when the releases are opened', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (request) => request.url().includes('api.github.com') && asked.push(request.url()));
  await mockGitHub(page);
  await openSite(page, '#catalogue');
  expect(asked).toEqual([]);
  await openMenu(page);
  await page.getByRole('banner').getByRole('link', { name: 'Releases' }).click();
  await expect.poll(() => asked.length).toBe(1);
});

for (const [width, height] of [
  [1440, 900],
  [1470, 837],
  [1280, 640],
  [390, 844],
  [390, 664],
  [360, 560],
]) {
  test(`the releases fit on one ${width} by ${height} screen, the newest first`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const long = Array.from({ length: 14 }, (_, i) => `* change number ${i} ${'with many words '.repeat(12)}`).join('\n');
    await mockGitHub(page, Array.from({ length: 10 }, (_, i) => note(`3.${10 - i}.0`, `2026-12-${23 - i}`, `### Features\n\n${long}`)));
    await page.goto('/#updates');
    await expect(page.locator('#releases h3').first()).toHaveText('Release 3.10.0');
    await expect(page.locator('#releases h3').first()).toBeVisible();
    await expect(page.locator('.release').first().locator('ul li').first()).toBeVisible();
    expect(await page.evaluate(() => [document.documentElement.scrollHeight <= window.innerHeight, document.documentElement.scrollWidth <= window.innerWidth])).toEqual([true, true]);
    await expect(page.getByRole('link', { name: 'All releases on GitHub (opens in a new tab)' })).toBeInViewport({ ratio: 1 });
    for (const day of await page.locator('#releases > li:visible').all()) await expect(day.locator('.release:visible')).toHaveCount(1); // no empty date
  });
}

test('turning the phone or making the window larger shows more releases', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 600 });
  await openSite(page, '#updates');
  const visible = page.locator('.release:visible');
  await expect(visible.first()).toBeVisible();
  const few = await visible.count();
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect.poll(() => visible.count()).toBeGreaterThan(few);
});

test('Android downloads the signed APK from this site, matching the published checksum, and shows its version and size', async ({ page, request }) => {
  const android = JSON.parse(readFileSync(new URL('../data/android.json', import.meta.url), 'utf8'));
  await openSite(page, '#download');
  const link = page.getByRole('link', { name: 'Download for Android' });
  await expect(link).toHaveAttribute('href', '/downloads/ArtLens.apk');
  await expect(link).toHaveAttribute('download', 'ArtLens.apk');
  await expect(page.locator('#android-details')).toHaveText(
    `Version ${android.version} · ${Math.max(1, Math.round(android.size / 1_000_000))} MB · Android 7 or newer`,
  );
  const scan = page.locator('#android-scan');
  expect(android.scan, 'scan the APK before publishing it: make android-scan').toMatchObject({ flagged: 0 });
  await expect(scan).toHaveText(`VirusTotal: ${android.scan.scanners} of ${android.scan.scanners} clean`);
  await expect(scan).toHaveAttribute('href', `https://www.virustotal.com/gui/file/${android.sha256}`);
  await expect(scan).toHaveAttribute('rel', 'noopener noreferrer');
  for (const [width, height] of [[360, 640], [390, 844], [1366, 768]]) {
    await page.setViewportSize({ width, height });
    await expect(scan, `the scan link at ${width} by ${height}`).toBeInViewport();
  }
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

test('the virus scan badge stays clear of the title, the text below it and the card edge, in a wide font too', async ({ page }) => {
  await openSite(page, '#download');
  const badge = page.locator('#android-scan');
  await expect(badge).toBeVisible();
  for (const font of ['', "Verdana, 'DejaVu Sans'"]) {
    await page.evaluate((family) => (document.documentElement.style.fontFamily = family), font);
    for (const [width, height] of [[320, 740], [360, 640], [390, 844], [568, 320], [600, 900], [601, 900], [667, 375], [690, 829], [744, 1133], [1366, 768]]) {
      await page.setViewportSize({ width, height });
      const at = `${width} by ${height} ${font || 'own font'}`;
      const gaps = await badge.evaluate((element) => {
        const box = element.getBoundingClientRect();
        const card = element.closest('.download')!;
        const title = card.querySelector('h2')!.getBoundingClientRect();
        const next = [...card.children].slice(1).map((child) => child.getBoundingClientRect()).find((rect) => rect.height > 0)!;
        return {
          title: Math.max(box.left - title.right, box.top - title.bottom), // beside it, or below where both don't fit
          below: next.top - box.bottom,
          edge: card.getBoundingClientRect().right - box.right,
          offCentre: box.top >= title.bottom ? 0 : Math.abs((box.top + box.bottom) / 2 - (title.top + title.bottom) / 2),
          beside: box.top < title.bottom,
          height: box.height,
        };
      });
      expect(gaps.title, `${at}: beside the title`).toBeGreaterThanOrEqual(7);
      expect(gaps.below, `${at}: above the next line`).toBeGreaterThanOrEqual(3);
      expect(gaps.edge, `${at}: inside the card`).toBeGreaterThanOrEqual(8);
      expect(gaps.offCentre, `${at}: centred on the title`).toBeLessThanOrEqual(1);
      if (!font && ![600, 601].includes(width)) expect(gaps.beside, `${at}: on the title's line`).toBe(true);
      expect(gaps.height, `${at}: tall enough to tap`).toBeGreaterThanOrEqual(24);
    }
  }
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
    await openSite(page, '#download');
    await expect(page.getByRole('link', { name: 'Download for Android' })).toBeVisible();
    await expect(page.locator('#android-details')).toHaveText('');
    await expect(page.locator('#android-scan')).toBeHidden();
  });
}

test('the Android card links to the virus scan report after a clean scan', async ({ page }) => {
  const scan = { scanners: 70, flagged: 0, date: '2026-12-29' };
  await page.route('**/data/android.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...GOOD_ANDROID, scan }) }),
  );
  await openSite(page, '#download');
  await expect(page.getByRole('link', { name: 'VirusTotal: 70 of 70 clean' })).toHaveAttribute(
    'href',
    `https://www.virustotal.com/gui/file/${GOOD_ANDROID.sha256}`,
  );
});

for (const [name, scan] of [
  ['the file was not scanned', undefined],
  ['a scanner flagged the file', { scanners: 70, flagged: 1 }],
  ['no scanner answered', { scanners: 0, flagged: 0 }],
  ['the count is text', { scanners: '<b>70</b>', flagged: 0 }],
  ['the scan is null', null],
] as const) {
  test(`the virus scan link is left out when ${name}`, async ({ page }) => {
    await page.route('**/data/android.json', (route) =>
      route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...GOOD_ANDROID, scan }) }),
    );
    await openSite(page, '#download');
    await expect(page.locator('#android-details')).toContainText('Version 1.0.0');
    await expect(page.locator('#android-scan')).toBeHidden();
  });
}

test('a tiny APK is shown as 1 MB, never 0 MB', async ({ page }) => {
  await page.route('**/data/android.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...GOOD_ANDROID, size: 1 }) }),
  );
  await openSite(page, '#download');
  await expect(page.locator('#android-details')).toHaveText('Version 1.0.0 · 1 MB · Android 7 or newer');
});

test('the APK details are cached as briefly as the APK, so the checksum always matches the file', async ({ request }) => {
  const details = await request.get('/data/android.json');
  const apk = await request.get('/downloads/ArtLens.apk');
  expect(details.headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
  expect(apk.headers()['cache-control']).toBe(details.headers()['cache-control']);
  expect((await request.get('/data/catalogue.json')).headers()['cache-control']).toContain('max-age=3600');
});

test('Downloads offers Android only, and says there is no iPhone version', async ({ page }) => {
  await openSite(page, '#download');
  await expect(page.locator('.download h2')).toHaveText(['Android']);
  await expect(page.locator('.download ol > li')).toHaveCount(5);
  await expect(page.getByText('ArtLens has no iPhone version yet.')).toBeInViewport({ ratio: 1 });
  await expect(page.getByText('Coming soon')).toHaveCount(0);
  await expect(page.locator('a[href*="/scan"]')).toHaveCount(0);
});

// The web scanner is gone, but old links and Home Screen icons still open its address.
for (const path of ['/scan', '/scan.html']) {
  test(`${path} leads to Downloads, for now only (307)`, async ({ page, request }) => {
    const answer = await request.get(path, { maxRedirects: 0 });
    expect([answer.status(), answer.headers().location]).toEqual([307, '/#download']);
    await mockGitHub(page);
    await page.goto(path);
    await expect(page).toHaveURL(/\/#download$/);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('Downloads');
  });
}

test('a shared link shows the website\'s own address and a picture that exists', async ({ page, request }) => {
  await page.goto('/');
  const content = (name: string) => page.locator(`meta[property="og:${name}"]`).getAttribute('content');
  expect(await content('url')).toBe('https://artlens.dev/');
  const picture = new URL((await content('image'))!);
  expect(picture.origin).toBe('https://artlens.dev');
  expect((await request.get(picture.pathname)).status()).toBe(200);
});

test('every page has the strict headers: only the servers it needs, and no camera', async ({ request }) => {
  for (const path of ['/', '/dashboard', '/models', '/team', '/no-such-page']) {
    const headers = (await request.get(path)).headers();
    const csp = headers['content-security-policy'];
    expect(callable(csp), path).toEqual([
      "'self'",
      API,
      'https://app.glitchtip.com',
      'https://api.github.com/repos/Kishor-git22/image-regonization/releases',
      'https://api.github.com/repos/Kishor-git22/image-regonization/issues',
      'https://artlens.betteruptime.com/index.json',
    ]);
    expect(csp, path).toContain("default-src 'none'; script-src 'self';");
    expect(csp, path).not.toContain('manifest-src'); // no page has a manifest
    expect(headers['permissions-policy'], path).toBe('camera=(), microphone=(), geolocation=(), payment=(), usb=()');
  }
  expect((await request.get('/icon.png')).status()).toBe(200); // the picture a shared link shows
});

test("the header shows the app's own icon, in its own colours", async ({ page }) => {
  await openSite(page);
  const icon = page.locator('.brand img');
  await expect(icon).toHaveCSS('filter', 'none');
  await expect.poll(() => icon.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThanOrEqual(90); // sharp on fine screens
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
  expect(columns).toBe(1); // one large picture card after the other
});

test('the header links to the public status page, opened safely', async ({ page }) => {
  await openSite(page);
  await openMenu(page);
  const status = page.getByRole('banner').getByRole('link', { name: 'App status' });
  await expect(status).toHaveAttribute('href', 'https://artlens.betteruptime.com/');
  await expect(status).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(page.getByRole('banner').getByRole('link')).toHaveText(['ArtLens', 'Downloads', 'Artworks', 'Dashboards', 'Models', 'Releases', 'App status', '']);
  // The GitHub icon is in the right corner, inside the page's margin.
  const github = page.getByRole('banner').getByRole('link', { name: 'ArtLens on GitHub (opens in a new tab)' });
  await expect(github).toHaveAttribute('href', 'https://github.com/Kishor-git22/image-regonization');
  await expect(github).toHaveAttribute('target', '_blank');
  await expect(github).toHaveAttribute('rel', 'noopener noreferrer');
  const margin = await github.evaluate((link) => window.innerWidth - link.getBoundingClientRect().right);
  expect(margin).toBeGreaterThanOrEqual(15);
  expect(margin).toBeLessThanOrEqual(33);
  for (const link of await page.getByRole('banner').getByRole('link').all()) await expect(link).toBeInViewport({ ratio: 1 });
});

for (const path of ['/#catalogue', '/dashboard', '/models', '/team']) {
  test(`${path} has no footer and no scan button in a header`, async ({ page }) => {
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
    await mockGitHub(page);
    await mockApi(page);
    await page.goto(path);
    await expect(page.locator('footer')).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Scan an artwork' })).toHaveCount(0);
  });
}

test('the artworks credit the museums for their pictures', async ({ page }) => {
  await openSite(page);
  await expect(page.locator('#catalogue .lead')).toContainText('The Met and the Art Institute of Chicago, open access (CC0)');
});

const CHOICES = ['Downloads', 'Artworks', 'Dashboards', 'Models', 'Releases', 'App status'];

test('the start screen is one full screen: the headline, a painting and the six choices', async ({ page }) => {
  const errors: string[] = [];
  const lists: string[] = [];
  page.on('request', (request) => request.url().includes('catalogue.json') && lists.push(request.url()));
  await openSite(page, '', errors);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Point your phone at a painting. Know what it is.');
  const choices = page.getByRole('navigation', { name: 'Explore ArtLens' }).getByRole('link');
  await expect(choices.locator('b')).toHaveText(CHOICES);
  await expect(page.locator('.seen figcaption b')).toHaveText(/\S/);
  for (const link of await choices.all()) await expect(link).toBeInViewport({ ratio: 1 });
  await expect(page.locator('.view:visible')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  expect(lists).toEqual([]); // the long list waits until the artworks are opened
  expect(errors).toEqual([]);
});

// The last six are screens so short that the line under the headline gives way: the tile says it there.
for (const [width, height] of [[320, 740], [390, 844], [768, 1024], [1440, 900], [844, 390], [320, 568], [375, 553], [320, 480], [480, 440], [550, 500], [568, 320]]) {
  test(`the start screen says the app is for Android, ${width} by ${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="1200"/>' }));
    await mockGitHub(page);
    await page.goto('/');
    await expect(page.locator('.seen figcaption b')).toHaveText(/\S/);
    const says = page.locator('.start').getByText('Android').filter({ visible: true }).first();
    await expect(says).toBeInViewport({ ratio: 1 });
    expect(await says.evaluate((node) => [node.scrollWidth <= node.clientWidth, node.parentElement!.scrollWidth <= node.parentElement!.clientWidth])).toEqual([true, true]);
    const [over, tall] = await page.evaluate(() => [document.documentElement.scrollWidth - window.innerWidth, document.documentElement.scrollHeight - window.innerHeight]);
    expect(over, 'sideways').toBeLessThanOrEqual(0);
    expect(tall, 'down').toBeLessThanOrEqual(0);
  });
}

for (const [name, id] of [
  ['Downloads', 'download'],
  ['Artworks', 'catalogue'],
  ['Releases', 'updates'],
]) {
  test(`choosing ${name} shows only that, marks it in the header, and Back returns to the start`, async ({ page }) => {
    await openSite(page, '');
    await page.getByRole('navigation', { name: 'Explore ArtLens' }).getByRole('link', { name }).click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(name); // the only h1 on screen
    await expect(page.locator('.view:visible')).toHaveAttribute('id', id);
    await expect(page.locator('.start')).toBeHidden();
    await expect(page).toHaveTitle(`${name} · ArtLens`);
    await expect(page.locator('.board-bar nav [aria-current="page"]')).toHaveText(name);
    await expect(page.locator('#main')).toBeFocused();
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
    await page.goBack();
    await expect(page.locator('.start')).toBeVisible();
    await expect(page.locator('.view:visible')).toHaveCount(0);
    await expect(page).toHaveTitle('ArtLens — point your phone at a painting');
  });
}

test('Dashboards, Models and App status lead to their own pages', async ({ page }) => {
  await openSite(page, '');
  const choices = page.getByRole('navigation', { name: 'Explore ArtLens' });
  await expect(choices.getByRole('link', { name: 'Dashboards' })).toHaveAttribute('href', '/dashboard');
  await expect(choices.getByRole('link', { name: 'Models' })).toHaveAttribute('href', '/models');
  const status = choices.getByRole('link', { name: 'App status' });
  await expect(status).toHaveAttribute('href', 'https://artlens.betteruptime.com/');
  await expect(status).toHaveAttribute('rel', 'noopener noreferrer');
});

test('the painting on the start screen changes when it is pressed, and each is one ArtLens knows', async ({ page }) => {
  await openSite(page, '');
  const title = page.locator('.seen figcaption b');
  const seen = new Set<string>();
  for (let i = 0; i < 7; i += 1) {
    await expect(title).toHaveText(/\S/);
    const now = (await title.textContent())!;
    seen.add(now);
    const image = await page.locator('.seen img').getAttribute('src');
    const known = CATALOGUE.find((a) => a.image === image);
    expect(known?.title, image!).toContain(now);
    await page.getByRole('button', { name: 'Show another artwork' }).click();
    await expect(title).not.toHaveText(now);
  }
  expect(seen.size).toBe(7);
});

test('without the painting, the start screen still works', async ({ page }) => {
  await page.route(PICTURES, (route) => route.abort());
  const failed = page.waitForEvent('requestfailed');
  await page.goto('/');
  await failed;
  await expect(page.locator('.seen')).toBeHidden();
  await expect(page.getByRole('navigation', { name: 'Explore ArtLens' }).getByRole('link')).toHaveCount(6);
});

test('the skip link goes to the content and leaves the open view open', async ({ page }) => {
  await openSite(page, '#updates');
  await page.locator('.skip').focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#main')).toBeFocused();
  await expect(page.locator('#updates')).toBeVisible();
});

test('going back closes an open artwork', async ({ page }) => {
  await openSite(page, '');
  await page.getByRole('navigation', { name: 'Explore ArtLens' }).getByRole('link', { name: 'Artworks' }).click();
  await page.locator('#grid .card').first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.goBack();
  await expect(page.locator('.start')).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
});

for (const [width, height] of [
  [1440, 900],
  [1470, 837], // a MacBook with the browser's bars showing
  [1000, 800],
  [1280, 640],
  [390, 844],
  [390, 664], // an iPhone with Safari's bars showing
  [360, 640],
]) {
  test(`the downloads fit on one ${width} by ${height} screen, without scrolling`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await openSite(page, '#download');
    await expect(page.locator('#android-details')).toHaveText(/ MB · Android 7 or newer$/);
    const size = await page.evaluate(() => [document.documentElement.scrollHeight, document.documentElement.scrollWidth]);
    expect(size[0]).toBeLessThanOrEqual(height);
    expect(size[1]).toBeLessThanOrEqual(width);
    // Tips fill the room that a larger screen has left.
    await expect(page.getByRole('heading', { name: 'Tips for a good scan' })).toBeVisible({ visible: width >= 1200 && height >= 800 });
  });
}

for (const [width, height] of [
  [1280, 720],
  [390, 844],
  [390, 664], // an iPhone with Safari's bars showing
  [360, 640],
]) {
  test(`the start screen fits a ${width} by ${height} screen without scrolling`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await openSite(page, '');
    await expect(page.locator('.seen')).toBeVisible();
    // A wide picture, as tall as the screen allows.
    await page.locator('.seen img').evaluate((image) => {
      image.style.aspectRatio = '4 / 3';
      image.style.height = '100vh';
    });
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThanOrEqual(height);
  });
}

test('the team page looks like the other pages, and its card stays clear of the edges', async ({ page }) => {
  await mockApi(page);
  await page.goto('/dashboard');
  const wall = await page.locator('html').evaluate((html) => getComputedStyle(html).backgroundColor);
  await page.goto('/team');
  await expect(page.locator('html')).toHaveCSS('background-color', wall);
  expect((await page.locator('#sign-in').boundingBox())!.x).toBeGreaterThanOrEqual(16);
});

test('every page is white with black text, and tells the browser so', async ({ page }) => {
  await page.route(PICTURES, (route) => route.abort());
  await mockGitHub(page);
  await mockApi(page);
  for (const path of ['/', '/dashboard', '/models', '/team', '/no-such-page']) {
    await page.goto(path);
    await expect(page.locator('html')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
    await expect(page.locator('h1').first()).toHaveCSS('color', 'rgb(17, 17, 17)');
    await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#ffffff');
  }
});

for (const [width, height] of [[390, 844], [690, 829], [768, 1024], [901, 1100], [950, 1300], [1024, 1366], [1280, 720], [1920, 1080], [2560, 1440]]) {
  test(`every page fills a ${width} by ${height} screen`, async ({ page }) => {
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="700"/>' }));
    await mockApi(page);
    await page.setViewportSize({ width, height });
    // What reaches the lowest on each page ends in the lowest eighth of the screen, or below it.
    for (const [path, lowest] of [['/', '.choices a:last-child'], ['/#download', '#download .download, .try li, #download .tips'], ['/#catalogue', '#grid'], ['/team', '#sign-in']]) {
      await page.goto('about:blank');
      await page.goto(path);
      await expect(page.locator(lowest).first()).toBeVisible();
      const bottom = () => page.locator(lowest).evaluateAll((all) => Math.max(...all.map((one) => one.getBoundingClientRect().bottom)));
      await expect.poll(bottom, path).toBeGreaterThan(height * 0.875);
      if (path !== '/#catalogue') expect(await page.evaluate(() => document.documentElement.scrollHeight), `${path} down`).toBeLessThanOrEqual(height);
    }
  });
}

test('the artwork cards fill the width in as many columns as fit', async ({ page }) => {
  await openSite(page);
  for (const [width, columns] of [[390, 1], [768, 2], [1024, 3], [1440, 4], [2560, 6]]) {
    await page.setViewportSize({ width, height: 900 });
    const grid = page.locator('#grid');
    expect(await grid.evaluate((list) => getComputedStyle(list).gridTemplateColumns.split(' ').length), `${width}`).toBe(columns);
    const [list, last] = [await grid.boundingBox(), await grid.locator('> li').nth(columns - 1).boundingBox()];
    expect(Math.abs(list!.x + list!.width - last!.x - last!.width), `${width}`).toBeLessThan(1);
  }
});

test('the search and the museum filter stand beside the title, and go full width below it on a phone', async ({ page }) => {
  await openSite(page);
  const boxes = async () => [(await page.locator('#catalogue-title').boundingBox())!, (await page.getByLabel('Search title or artist').boundingBox())!];
  await page.setViewportSize({ width: 1280, height: 800 });
  let [title, search] = await boxes();
  expect(search.y).toBeLessThan(title.y + title.height);
  expect(search.x).toBeGreaterThan(title.x + title.width);
  await page.setViewportSize({ width: 390, height: 844 });
  [title, search] = await boxes();
  expect(search.y).toBeGreaterThanOrEqual(title.y + title.height);
  expect([search.x, search.width]).toEqual([16, 390 - 32]);
  const museum = (await page.locator('#museum').boundingBox())!;
  expect([museum.x, museum.width]).toEqual([16, 390 - 32]);
  expect(museum.y).toBeGreaterThanOrEqual(search.y + search.height);
});

test('Downloads offers paintings to scan where there is room, and loads none where there is not', async ({ page }) => {
  const asked: string[] = [];
  page.on('request', (request) => request.url().startsWith('https://images.metmuseum.org/') && asked.push(request.url()));
  await page.setViewportSize({ width: 390, height: 844 });
  await openSite(page, '#download');
  await expect(page.locator('#try')).toBeHidden();
  expect(asked).toEqual([]);
  // Whole, and large enough for the app to recognise from the screen.
  for (const [width, height, many] of [[1920, 1080, 6], [1470, 836, 3], [1280, 720, 3], [1200, 800, 2], [1100, 1000, 2], [768, 1024, 3], [1024, 1366, 6], [2560, 1440, 6], [3840, 2160, 6]]) {
    await page.setViewportSize({ width, height });
    await expect(page.locator('#try > li').filter({ visible: true })).toHaveCount(many);
    const picture = page.locator('#try img').first();
    await expect(picture).toHaveCSS('object-fit', 'contain');
    expect((await picture.boundingBox())!.height, `${width}×${height}`).toBeGreaterThanOrEqual(130);
    expect((await picture.boundingBox())!.width, `${width}×${height}`).toBeGreaterThanOrEqual(180);
  }
  await expect.poll(() => asked.length).toBeGreaterThanOrEqual(5);
});

test('the dashboard tiles leave no gap at the end of a row on a tablet', async ({ page }) => {
  await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.goto('/dashboard');
  const [row, last] = [page.locator('#tiles'), page.locator('#tiles > *').last()];
  await expect(last).toBeVisible();
  const right = async (part: typeof row) => { const box = (await part.boundingBox())!; return box.x + box.width; };
  // The tiles are drawn again as more data arrives, so a tile can be gone for a moment: try again.
  await expect(async () => {
    expect(Math.abs((await right(row)) - (await right(last)))).toBeLessThan(1);
  }).toPass({ timeout: 5_000 });
});

for (const [width, height] of [[1024, 600], [1440, 900], [844, 390], [667, 375]]) {
  test(`the start painting has no blank strip beside it at ${width}×${height}`, async ({ page }) => {
    const tall = '<svg xmlns="http://www.w3.org/2000/svg" width="534" height="600"><rect width="534" height="600"/></svg>';
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/svg+xml', body: tall }));
    await page.setViewportSize({ width, height });
    await page.goto('/'); // not openSite: it answers with a picture of one pixel
    await expect(page.locator('.seen')).toBeVisible();
    await page.locator('.seen b').evaluate((title) => (title.textContent = 'Young Woman with a Water Pitcher'));
    const { card, picture, left, bare } = await page.locator('.seen').evaluate((seen) => {
      const [a, b] = [seen, seen.querySelector('img')!].map((part) => part.getBoundingClientRect());
      return { card: a.width, picture: b.width, left: b.left - a.left, bare: getComputedStyle(seen).boxShadow === 'none' };
    });
    // Either the picture fills the card, or there is no card and the picture stands in the middle.
    if (bare) expect(Math.abs(left - (card - picture) / 2)).toBeLessThan(1.5);
    else expect(card - picture).toBeLessThan(1);
    expect(bare).toBe(height <= 700);
    expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBeLessThanOrEqual(height);
  });
}

test('in high-contrast mode the chosen filter and the open page still stand out', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ forcedColors: 'active' });
  await openSite(page);
  const look = (selector: string, property: string) =>
    page.locator(selector).first().evaluate((part, name) => getComputedStyle(part).getPropertyValue(name), property);
  expect(await look('.kind[aria-pressed="true"]', 'background-color')).not.toBe(await look('.kind[aria-pressed="false"]', 'background-color'));
  expect(await look('#updates .pick label:has(:checked)', 'background-color')).not.toBe(await look('#updates .pick label:not(:has(:checked))', 'background-color'));
  expect(await look('nav a[aria-current]', 'border-bottom-color')).not.toBe(await look('nav a:not([aria-current])', 'border-bottom-color'));
});

test('every page has the very same header', async ({ page }) => {
  await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
  await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
  await mockGitHub(page);
  await mockApi(page);
  const seen: object[] = [];
  for (const path of ['/', '/#download', '/#catalogue', '/#updates', '/dashboard', '/models', '/team', '/no-such-page']) {
    await page.goto('about:blank');
    await page.goto(path);
    await openMenu(page);
    const links = page.getByRole('banner').getByRole('link');
    await expect(links, path).toHaveText(['ArtLens', 'Downloads', 'Artworks', 'Dashboards', 'Models', 'Releases', 'App status', '']);
    for (const link of await links.all()) await expect(link, path).toBeInViewport({ ratio: 1 });
    seen.push(
      await links.evaluateAll((all) =>
        all.map((link) => {
          const { x, y, width, height } = link.getBoundingClientRect();
          return { href: link.getAttribute('href'), font: getComputedStyle(link).font, box: [x, y, width, height].map(Math.round) };
        }),
      ),
    );
  }
  for (const header of seen) expect(header).toEqual(seen[0]);
});

for (const path of ['/#download', '/#catalogue', '/#updates', '/dashboard', '/models', '/team']) {
  test(`${path} goes from edge to edge on a wide screen`, async ({ page }) => {
    await page.setViewportSize({ width: 1920, height: 1000 });
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
    await mockGitHub(page);
    await mockApi(page);
    await page.goto(path);
    const box = await page.locator(path.startsWith('/#') ? path.slice(1) : 'main').boundingBox();
    expect([box!.x, box!.width]).toEqual([0, await page.evaluate(() => document.documentElement.clientWidth)]);
  });
}

/** Phones, flips, folds, tablets and computers, upright and sideways (CSS pixels). */
const SCREENS: [string, number, number][] = [
  ['small iPhone', 320, 568],
  ['closed fold', 344, 882],
  ['flip cover', 360, 380],
  ['Android phone', 360, 800],
  ['iPhone SE', 375, 667],
  ['iPhone', 393, 852],
  ['open flip', 412, 915],
  ['large iPhone', 440, 956],
  ['two-screen phone', 540, 720],
  ['iPhone SE sideways', 667, 375],
  ['open fold', 690, 829],
  ['iPad mini', 744, 1133],
  ['iPad', 820, 1180],
  ['open fold sideways', 829, 690],
  ['iPhone sideways', 852, 393],
  ['large iPhone sideways', 956, 440],
  ['iPad Pro', 1024, 1366],
  ['iPad sideways', 1180, 820],
  ['laptop', 1366, 768],
  ['4K screen', 3840, 2160],
];
for (const [name, width, height] of SCREENS) {
  test(`every page fits a ${name} (${width} by ${height}), and the start screen and Downloads need no scrolling`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900"/>' }));
    await mockGitHub(page);
    await mockApi(page);
    for (const path of ['/', '/#download', '/#catalogue', '/#updates', '/dashboard', '/models', '/team']) {
      await page.goto('about:blank');
      await page.goto(path);
      if (path === '/') await expect(page.locator('.seen img')).toHaveAttribute('src', /^https/);
      if (path === '/#catalogue') await expect(page.locator('#grid > li').first()).toBeVisible();
      if (path === '/dashboard') await expect(page.locator('#dash-status')).toHaveText(/^Updated/);
      if (path === '/models') await expect(page.locator('#models-status')).toHaveText(/^Updated/);
      const [over, tall] = await page.evaluate(() => [document.documentElement.scrollWidth - window.innerWidth, document.documentElement.scrollHeight - window.innerHeight]);
      expect(over, `${path} sideways`).toBeLessThanOrEqual(0);
      if (path === '/' || path === '/#download') expect(tall, `${path} down`).toBeLessThanOrEqual(0);
    }
  });
}

// Android, Linux and Windows use wider fonts than a Mac, and people choose their own.
test('the start screen, the downloads and the header still fit in a wide font', async ({ page }) => {
  await openSite(page, '');
  // A real painting's size, wide and tall by turns: the 1 px stand-in would leave the page room it does not have.
  let tallOne = false;
  await page.route(PICTURES, (route) => {
    const size = tallOne ? 'width="900" height="1200"' : 'width="1200" height="900"';
    return route.fulfill({ contentType: 'image/svg+xml', body: `<svg xmlns="http://www.w3.org/2000/svg" ${size}/>` });
  });
  for (const [width, height] of [[320, 740], [360, 640], [360, 800], [375, 667], [390, 664], [667, 375], [690, 829], [744, 1133]]) {
    await page.setViewportSize({ width, height });
    for (const [hash, upright] of [['', false], ['', true], ['#download', false]] as const) {
      tallOne = upright;
      await page.goto('about:blank');
      await page.goto(`/${hash}`);
      if (!hash) await expect.poll(() => page.locator('.seen img').evaluate((img: HTMLImageElement) => img.naturalHeight)).toBe(upright ? 1200 : 900);
      const [over, tall] = await page.evaluate(() => {
        document.documentElement.style.fontFamily = "Verdana, 'DejaVu Sans'";
        document.querySelector('.seen b')!.textContent = 'Young Woman with a Water Pitcher'; // the longest name
        return [document.documentElement.scrollWidth - window.innerWidth, document.documentElement.scrollHeight - window.innerHeight];
      });
      expect(over, `${width} by ${height} /${hash} sideways`).toBeLessThanOrEqual(0);
      if (!hash) {
        const gap = await page.evaluate(() => document.querySelector('.choices')!.getBoundingClientRect().top - document.querySelector('.seen figcaption')!.lastElementChild!.getBoundingClientRect().bottom);
        expect(gap, `${width} by ${height} caption above the tiles`).toBeGreaterThanOrEqual(0);
        const spills = await page.locator('.choices a').evaluateAll((tiles) => tiles.filter((tile) => tile.scrollWidth > tile.clientWidth).length);
        expect(spills, `${width} by ${height} tile names`).toBe(0);
      }
      expect(tall, `${width} by ${height} /${hash} down`).toBeLessThanOrEqual(0);
    }
  }
});

for (const width of [320, 360, 390, 430, 641, 760, 1024]) {
  test(`all six header links fit a ${width} wide screen, big enough to read and tap`, async ({ page }) => {
    await page.setViewportSize({ width, height: 740 });
    await openSite(page, '#download');
    await openMenu(page);
    const links = page.getByRole('banner').getByRole('navigation').getByRole('link');
    await expect(links).toHaveCount(6);
    for (const link of await links.all()) {
      await expect(link).toBeInViewport({ ratio: 1 });
      expect(await link.evaluate((a) => [parseFloat(getComputedStyle(a).fontSize) >= 13, a.getBoundingClientRect().height >= 24])).toEqual([true, true]);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}

test('an old artwork list kept by the browser is replaced by the current one, so the filters show', async ({ page }) => {
  await page.addInitScript(() => {
    const real = window.fetch;
    window.fetch = (input, init) => {
      (window as unknown as { modes: Record<string, unknown> }).modes ??= {};
      (window as unknown as { modes: Record<string, unknown> }).modes[String(input)] = init?.cache;
      return real(input, init);
    };
  });
  await openSite(page);
  expect(await page.evaluate(() => (window as unknown as { modes: Record<string, unknown> }).modes['/data/catalogue.json'])).toBe('no-cache');
  await expect(page.locator('#kinds')).toBeVisible();
});

test('the famous works open the list, and cards name the museum only where there are several', async ({ page }) => {
  expect(WELL_KNOWN.filter((id) => !DATA.some((a) => a.id === id))).toEqual([]);
  await openSite(page);
  await expect(page.locator('#grid .title').first()).toHaveText('Wheat Field with Cypresses');
  await expect(page.locator('#grid .meta').first()).toHaveText('Vincent van Gogh · 1889 · The Met');
  await page.locator('#grid .card').first().click();
  await expect(page.locator('#viewer-meta')).toContainText('The Met');
});

test('the search and the museum filter end at the right edge of the pictures', async ({ page }) => {
  await openSite(page);
  const right = (selector: string) => page.locator(selector).first().evaluate((node) => node.getBoundingClientRect().right);
  expect(Math.abs((await right('#museum')) - (await right('#catalogue .page-head')))).toBeLessThanOrEqual(1);
});

test('the large view steps through the list as filtered, with buttons or arrow keys, and stops at both ends', async ({ page }) => {
  const sample = ['A', 'B', 'C'].map((title, i) => ({ id: `x:${i}`, title, artist: i < 2 ? 'Both' : 'Other', date: null, museum: 'The Met', page: null, image: `https://images.metmuseum.org/${i}.jpg` }));
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ json: sample }));
  await openSite(page);
  await page.getByLabel('Search title or artist').fill('both');
  await expect(page.getByRole('status')).toHaveText('2 artworks');
  await page.locator('#grid .card').first().click();
  const [title, before, after] = [page.locator('#viewer-title'), page.getByRole('button', { name: 'Previous artwork' }), page.getByRole('button', { name: 'Next artwork' })];
  await expect(page.locator('#viewer-place')).toHaveText('1 of 2');
  await expect(before).toBeDisabled();
  await after.click();
  await expect(title).toHaveText('B');
  await expect(page.locator('#viewer-image')).toHaveAttribute('src', /1\.jpg$/);
  await expect(page.locator('#viewer-spoken')).toHaveText('B, 2 of 2'); // said aloud: the focus did not move
  await expect(after).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Close' })).toBeFocused();
  await page.keyboard.press('ArrowRight'); // already the last
  await expect(title).toHaveText('B');
  await page.keyboard.press('ArrowLeft');
  await expect(title).toHaveText('A');
  // Close is at the top, so a long picture never hides it.
  const [close, picture] = [await page.getByRole('button', { name: 'Close' }).boundingBox(), await page.locator('#viewer-image').boundingBox()];
  expect(close!.y).toBeLessThan(picture!.y);
});

test('releases can show only what changed in the app, and a refresh keeps the choice', async ({ page }) => {
  await mockGitHub(page, [note('3.0.0', '2026-12-24', '### Features\n\n* **website:** a new look'), note('2.9.0', '2026-12-23', '### Bug Fixes\n\n* **api:** answer\n* **app:** follow the frame\n* **api:** follow the frame')]);
  await page.goto('/#updates');
  await expect(page.locator('.release h3')).toHaveText(['Release 3.0.0', 'Release 2.9.0']);
  await page.getByLabel('App changes only').check();
  await expect(page.locator('.release h3')).toHaveText(['Release 2.9.0']);
  await expect(page.locator('.release ul li')).toHaveText(['Bug fix – Follow the frame']);
  await page.reload();
  await expect(page.locator('.release h3')).toHaveText(['Release 2.9.0']);
  // Still chosen after a look at another part and a refresh.
  await page.evaluate(() => (location.hash = '#download'));
  await expect(page).toHaveTitle('Downloads · ArtLens');
  await page.evaluate(() => (location.hash = '#updates'));
  await expect(page).toHaveTitle('Releases · ArtLens');
  await page.reload();
  await expect(page.getByLabel('App changes only')).toBeChecked();
  await page.getByLabel('All changes').check();
  await expect(page.locator('.release h3')).toHaveCount(2);
});

test('it says so when no recent release changed the app', async ({ page }) => {
  await page.route('**/data/updates.json', (route) => route.fulfill({ json: [{ version: '1.2.3', date: '2026-12-22', changes: [{ kind: 'fix', text: 'ai: follow it' }] }] }));
  await openSite(page, '#updates');
  await page.getByLabel('App changes only').check();
  await expect(page.locator('#releases')).toHaveText('The newest releases changed nothing in the app.');
});

test('Downloads leaves no empty half: the card and the paintings stand side by side on a computer', async ({ page }) => {
  await openSite(page, '#download');
  for (const [width, height, beside] of [[1470, 836, true], [1280, 800, true], [1440, 829, true], [1440, 830, true], [1000, 501, true], [1000, 540, true], [1000, 541, true], [1280, 720, true], [1000, 641, true], [1000, 721, true], [1000, 751, true], [1001, 1000, true], [1000, 1000, false], [820, 1180, false], [1024, 1366, false]] as const) {
    await page.setViewportSize({ width, height });
    const [view, card, paintings] = await Promise.all(['#download', '#download .download', '#download .try'].map(async (part) => (await page.locator(part).boundingBox())!));
    const [left, right] = [card.x - view.x, view.x + view.width - paintings.x - paintings.width];
    expect(Math.abs(left - right), `${width} edges`).toBeLessThan(1);
    if (beside) {
      expect(Math.abs(card.width - paintings.width), `${width} halves`).toBeLessThan(1);
      expect([card.y, Math.round(card.height)], `${width} level`).toEqual([paintings.y, Math.round(paintings.height)]);
      expect(paintings.x - card.x - card.width, `${width} gap`).toBeLessThanOrEqual(32);
    } else expect(paintings.y, `${width} below`).toBeGreaterThanOrEqual(card.y + card.height);
    expect(await page.evaluate(() => document.documentElement.scrollHeight), `${width} down`).toBeLessThanOrEqual(height);
    // All the card's words stay, and the tips wherever the page had them before.
    for (const words of await page.locator('#download .download > p').all()) await expect(words, `${width} by ${height}`).toBeVisible();
    await expect(page.locator('#download .tips')).toBeVisible({ visible: width >= 1200 && height >= 800 });
  }
  for (const [width, height] of [[1280, 500], [999, 800]] as const) {
    await page.setViewportSize({ width, height });
    await expect(page.locator('#download .try')).toBeHidden();
    expect(await page.evaluate(() => document.documentElement.scrollHeight), `${width} by ${height}`).toBeLessThanOrEqual(height);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  const [row, card] = await Promise.all(['.downloads', '.download'].map(async (part) => (await page.locator(`#download ${part}`).boundingBox())!));
  expect(Math.abs(row.width - card.width)).toBeLessThan(1);
});

test('an address that does not exist gets our own page, with the way back', async ({ page }) => {
  const response = await page.goto('/no-such-page');
  expect(response!.status()).toBe(404);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('This wall is empty');
  await expect(page.locator('main').getByRole('link', { name: 'Go to the start' })).toHaveAttribute('href', '/');
  await expect(page.locator('main').getByRole('link', { name: 'Browse the artworks' })).toHaveAttribute('href', '/#catalogue');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test('the phone menu opens, goes to another part of the page and closes; Escape closes it too', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSite(page, '#download');
  const menu = page.locator('#menu');
  await expect(menu).toBeHidden();
  await openMenu(page);
  await expect(menu.getByRole('link')).toHaveText(CHOICES);
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  await openMenu(page);
  await menu.getByRole('link', { name: 'Releases' }).click();
  await expect(page.locator('#updates')).toBeVisible();
  await expect(menu).toBeHidden();
  await openMenu(page);
  await menu.getByRole('link', { name: 'Releases' }).click(); // where the reader already is
  await expect(menu).toBeHidden();
});

for (const path of ['/', '/dashboard', '/team']) {
  test(`${path} uses the site's own letters, allowed by the security rules`, async ({ page }) => {
    await page.route(PICTURES, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
    await mockGitHub(page);
    await mockApi(page);
    await page.goto(path);
    await expect.poll(() => page.evaluate(() => [...document.fonts].some((font) => font.family.includes('Figtree') && font.status === 'loaded'))).toBe(true);
  });
}

test('a click anywhere in the large view keeps it open; one beside it closes it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openSite(page);
  await page.locator('#grid .card').first().click();
  const viewer = page.getByRole('dialog');
  const box = (await viewer.boundingBox())!;
  await page.mouse.click(box.x + box.width - 100, box.y + 200); // above the label
  await expect(viewer).toBeVisible();
  await page.mouse.click(box.x / 2, 450);
  await expect(viewer).toBeHidden();
});

test('the phone menu closes when the phone is turned sideways', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSite(page, '#download');
  await openMenu(page);
  await expect(page.locator('#menu:popover-open')).toHaveCount(1);
  await page.setViewportSize({ width: 844, height: 390 });
  await expect(page.locator('#menu:popover-open')).toHaveCount(0);
  await expect(page.locator('#menu').getByRole('link').first()).toBeInViewport();
});
