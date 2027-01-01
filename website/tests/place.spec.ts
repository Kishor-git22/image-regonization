// A refresh, or Back, returns to what the reader had open, chosen and scrolled to (place.js).
import { expect, test, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { mockLive } from './live';
import { openMenu } from './menu';
import { recordCoverage } from './record-coverage';

recordCoverage('/place.js', '/app.js');

const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
const KPI = readFileSync(new URL('./kpi-fixture.json', import.meta.url), 'utf8');

test.beforeEach(async ({ page }) => {
  await mockLive(page);
  await page.route(/^https:\/\/(images\.metmuseum\.org|kishor-git22\.github\.io)\//, (route) => route.fulfill({ contentType: 'image/png', body: PIXEL }));
  await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
  await page.route('https://api.github.com/**', (route) => route.abort());
});

const scrollY = (page: Page) => page.evaluate(() => Math.round(window.scrollY));

/** Scrolls like a reader, and waits until the page has kept the new position. */
async function scrollTo(page: Page, y: number) {
  await page.evaluate((top) => window.scrollTo({ top, behavior: 'instant' }), y);
  await expect.poll(() => page.evaluate(() => history.state?.place?.y)).toBe(y);
}

// Downloads is short, so only a very low window scrolls it.
for (const [path, height, least, y] of [['/#download', 200, 350, 100], ['/dashboard', 340, 600, 250], ['/models', 340, 600, 250]] as const) {
  test(`a refresh on ${path} stays where the reader was`, async ({ page }) => {
    await page.setViewportSize({ width: 320, height });
    await page.goto(path);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight)).toBeGreaterThanOrEqual(least);
    await page.waitForLoadState('networkidle');
    await scrollTo(page, y);
    await page.reload();
    await expect.poll(() => scrollY(page)).toBe(y);
    await expect(page).toHaveURL(new RegExp(`${path.replace('/', '')}$`));
  });
}

test('a refresh in the artworks keeps the filter, the search, the length of the list and the place in it', async ({ page }) => {
  await page.goto('/#catalogue');
  await page.getByRole('button', { name: /^Oil / }).click();
  const status = page.getByRole('status');
  await expect(page.getByRole('button', { name: /^Oil / })).toHaveAttribute('aria-pressed', 'true');
  const all = (await status.textContent())!;
  await page.getByLabel('Search title or artist').fill('portrait');
  await expect(status).not.toHaveText(all);
  const count = await page.getByRole('status').textContent();
  const cards = page.locator('#grid > li');
  await expect(async () => {
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    expect(await cards.count()).toBeGreaterThan(140);
  }).toPass();
  await scrollTo(page, 5000);
  const seen = await cards.evaluateAll((all) => all.find((item) => item.getBoundingClientRect().top > 200)!.textContent);

  await page.reload();
  await expect(page.getByRole('button', { pressed: true })).toHaveText(/^Oil /);
  await expect(page.getByLabel('Search title or artist')).toHaveValue('portrait');
  await expect(page.getByRole('status')).toHaveText(count!);
  await expect.poll(() => scrollY(page)).toBe(5000);
  expect(await cards.evaluateAll((all) => all.find((item) => item.getBoundingClientRect().top > 200)!.textContent)).toBe(seen);
});

test('a refresh keeps the artwork that is open, and not one that was closed', async ({ page }) => {
  await page.goto('/#catalogue');
  await page.locator('#grid .card').nth(3).click();
  const title = await page.locator('#viewer-title').textContent();
  await page.reload();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.locator('#viewer-title')).toHaveText(title!);
  await page.getByRole('button', { name: 'Close' }).click();
  await expect(page.getByRole('dialog')).toBeHidden();
  await expect.poll(() => page.evaluate(() => history.state.place.open)).toBeNull();
  await page.reload();
  await expect(page.locator('#grid .card').first()).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
});

test('the filters are still there after looking at another view and refreshing', async ({ page }) => {
  const header = page.getByRole('banner');
  await page.goto('/#catalogue');
  await page.getByRole('button', { name: /^Fresco / }).click();
  await openMenu(page);
  await header.getByRole('link', { name: 'Releases' }).click();
  await expect(page).toHaveTitle('Releases · ArtLens');
  await openMenu(page);
  await header.getByRole('link', { name: 'Artworks' }).click();
  await expect(page).toHaveTitle('Artworks · ArtLens');
  await page.reload();
  await expect(page.getByRole('button', { pressed: true })).toHaveText(/^Fresco /);
});

test('Back returns to the same place in the artworks, and a new visit starts at the top', async ({ page }) => {
  await page.goto('/#catalogue');
  await page.locator('#grid .card').first().waitFor();
  await scrollTo(page, 900);
  const header = page.getByRole('banner');
  await page.evaluate(() => (document.querySelector('.board-bar a[href="/#updates"]') as HTMLElement).click());
  await expect(page.locator('#updates')).toBeVisible();
  expect(await scrollY(page)).toBe(0);
  await page.goBack();
  await expect.poll(() => scrollY(page)).toBe(900);
  await page.evaluate(() => (document.querySelector('.board-bar a[href="/dashboard"]') as HTMLElement).click());
  await expect(page).toHaveURL(/dashboard$/);
  await page.goBack(); // from another page
  await expect.poll(() => scrollY(page)).toBe(900);
  await page.goto('/dashboard');
  await openMenu(page);
  await header.getByRole('link', { name: 'Artworks' }).click();
  await expect(page.locator('#grid .card').first()).toBeVisible();
  expect(await scrollY(page)).toBe(0);
});

test('a refresh keeps the dates and the graph choice on the dashboard, and the graph choice on Models', async ({ page }) => {
  await page.goto('/dashboard');
  await expect(page.locator('#dash-status')).toHaveText(/^Updated/);
  await page.getByLabel('From', { exact: true }).fill('2026-11-20');
  await page.getByLabel('Date', { exact: true }).check();
  await page.reload();
  await expect(page.locator('#dash-status')).toHaveText(/^Updated/);
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-11-20');
  await expect(page.getByLabel('Date', { exact: true })).toBeChecked();
  await page.goto('/models');
  await page.getByLabel('Date', { exact: true }).check();
  await page.reload();
  await expect(page.getByLabel('Date', { exact: true })).toBeChecked();
});

test('dates that no longer fit are dropped for the full range', async ({ page }) => {
  await page.goto('/dashboard');
  await page.evaluate(() => history.replaceState({ place: { 'field:from': '2031-01-01', 'field:to': '2020-01-01' } }, ''));
  await page.reload();
  await expect(page.locator('#dash-status')).toHaveText(/^Updated/);
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-11-10');
  await expect(page.locator('#dates-error')).toHaveText('');
});

test('a refresh on the start screen shows the same painting', async ({ page }) => {
  await page.goto('/');
  const title = page.locator('.seen figcaption b');
  await page.getByRole('button', { name: 'Show another artwork' }).click();
  await expect(title).toHaveText(/\S/);
  await page.waitForLoadState('networkidle');
  const before = await title.textContent();
  for (let i = 0; i < 3; i += 1) {
    await page.reload();
    await expect(title).toHaveText(before!);
  }
});

test('a reader who scrolls while the page is still loading is not pulled back', async ({ page }) => {
  await page.goto('/models');
  await page.waitForLoadState('networkidle');
  await scrollTo(page, 1200);
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/data/kpi.json', async (route) => {
    await held;
    await route.fulfill({ contentType: 'application/json', body: KPI });
  });
  await page.reload({ waitUntil: 'commit' });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  // place.js is on its way down already, as far as the unfinished page goes.
  await expect.poll(() => scrollY(page)).toBeGreaterThan(0);
  expect(await scrollY(page)).toBeLessThan(1200);
  await page.keyboard.press('Home');
  await expect.poll(() => scrollY(page)).toBe(0);
  release();
  await expect(page.locator('#models-status')).toHaveText(/^Updated/);
  expect(await scrollY(page)).toBe(0);
});

test('after a refresh, moving on without wheel, touch or keys (a scrollbar, a screen reader) is not undone', async ({ page }) => {
  await page.goto('/#catalogue');
  await page.locator('#grid .card').first().waitFor();
  await scrollTo(page, 1500);
  await page.reload();
  await expect.poll(() => scrollY(page)).toBe(1500);
  const cards = page.locator('#grid > li');
  const before = await cards.count();
  await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
  await expect.poll(() => cards.count()).toBeGreaterThan(before); // the list grew
  const y = await scrollY(page);
  expect(y).toBeGreaterThan(1500);
  await expect.poll(() => page.evaluate(() => history.state.place.y)).toBeGreaterThan(1500);
});

test('an artwork closed by going Back does not open again after Forward and a refresh', async ({ page }) => {
  await page.goto('/#updates');
  await openMenu(page);
  await page.getByRole('banner').getByRole('link', { name: 'Artworks' }).click();
  await page.locator('#grid .card').first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.goBack();
  await expect(page.locator('#updates')).toBeVisible();
  await page.goForward();
  await expect(page.locator('#grid .card').first()).toBeVisible();
  await page.reload();
  await expect(page.locator('#grid .card').first()).toBeVisible();
  await expect(page.getByRole('dialog')).toBeHidden();
});

test('leaving the artworks before the list has arrived does not lose the filter', async ({ page }) => {
  await page.goto('/#catalogue');
  await page.getByRole('button', { name: /^Oil / }).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/data/catalogue.json', async (route) => {
    await held;
    await route.continue();
  });
  await page.reload({ waitUntil: 'commit' });
  await expect(page).toHaveTitle('Artworks · ArtLens');
  await openMenu(page);
  await page.getByRole('banner').getByRole('link', { name: 'Releases' }).click();
  await expect(page).toHaveTitle('Releases · ArtLens');
  release();
  await expect(page.locator('#grid > li')).not.toHaveCount(0);
  await page.goBack();
  await expect(page.getByRole('button', { pressed: true })).toHaveText(/^Oil /);
  await page.reload();
  await expect(page.getByRole('button', { pressed: true })).toHaveText(/^Oil /);
});

for (const path of ['/dashboard', '/models', '/team']) {
  test(`the skip link on ${path} moves the focus and keeps the place`, async ({ page }) => {
    await page.goto(path);
    await page.evaluate(() => history.replaceState({ place: { mark: 1 } }, ''));
    await page.locator('.skip').focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('main')).toBeFocused();
    expect(await page.evaluate(() => history.state.place.mark)).toBe(1);
    await expect(page).toHaveURL(new RegExp(`${path}$`));
  });
}

test('unusable kept values, and a browser that refuses to keep any, never stop the page', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/#catalogue');
  await page.evaluate(() => history.replaceState({ place: { y: 'x', kind: '<b>', artworks: -5, open: 7, painting: 99, 'field:search': 3 } }, ''));
  await page.addInitScript(() => {
    history.replaceState = () => {
      throw new DOMException('too often', 'SecurityError');
    };
  });
  await page.reload();
  await expect(page.locator('#grid > li').first()).toBeVisible();
  await expect(page.getByRole('button', { pressed: true })).toHaveText(/^All /);
  await page.getByRole('button', { name: /^Oil / }).click();
  await expect(page.getByRole('status')).toHaveText(/^\d,\d{3} artworks$/); // some thousands, not all of them
  expect(errors).toEqual([]);
});
