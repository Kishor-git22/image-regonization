import { expect, type Page, test } from '@playwright/test';
import { LIVE, mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/live.js');

// The dashboard's Live section (#430).
type Answer = { status?: number; body?: unknown };

async function open(page: Page, answer: () => Answer = () => ({})) {
  await page.clock.install({ time: new Date('2026-12-22T10:20:31Z') });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const calls = await mockLive(page, answer);
  await page.goto('/dashboard');
  return { calls, errors };
}

const values = (page: Page) => page.locator('#live-tiles .tile-value');
const status = (page: Page) => page.locator('#live-status');

test.use({ timezoneId: 'Asia/Kolkata' });

test("shows today's totals, the model in use and when they were worked out", async ({ page }) => {
  const { errors } = await open(page);
  await expect(values(page)).toHaveText(['1,234', '83%', '0.25 s', '0.90 s', '3', 'ArtLens Logic']);
  await expect(page.locator('#live-tiles')).toContainText('since 05:30 your time');
  await expect(page.locator('#live-tiles')).toContainText('ArtLens-1, version 0155c624dec8');
  await expect(status(page)).toHaveText('Last updated at 15:50:30. Refreshes every 30 seconds.');
  expect(errors).toEqual([]);
});

test('refreshes every 30 seconds', async ({ page }) => {
  let scans = 100;
  const { calls } = await open(page, () => ({ body: { ...LIVE, scans } }));
  await expect(values(page).first()).toHaveText('100');
  scans = 101;
  await page.clock.runFor(29000);
  expect(calls.count).toBe(1);
  await page.clock.runFor(2000);
  await expect(values(page).first()).toHaveText('101');
  expect(calls.count).toBe(2);
});

test('stops asking while the page is hidden and asks at once when it is back', async ({ page }) => {
  const { calls } = await open(page);
  await expect(values(page).first()).toHaveText('1,234');
  const hide = (hidden: boolean) =>
    page.evaluate((value) => {
      Object.defineProperty(document, 'hidden', { configurable: true, value });
      document.dispatchEvent(new Event('visibilitychange'));
    }, hidden);
  await hide(true);
  await page.clock.runFor(120000);
  expect(calls.count).toBe(1);
  await hide(false);
  await expect.poll(() => calls.count).toBe(2);
});

test('too few scans leaves the rate and the times out and says why', async ({ page }) => {
  await open(page, () => ({ body: { ...LIVE, scans: 4, errors: 0, match_rate: null, p50_ms: null, p95_ms: null } }));
  await expect(values(page)).toHaveText(['4', '–', '–', '–', '0', 'ArtLens Logic']);
  await expect(page.locator('#live-tiles').getByText('Shown from 20 scans')).toHaveCount(3);
});

test('no model in use shows a dash', async ({ page }) => {
  await open(page, () => ({ body: { ...LIVE, model: null } }));
  await expect(values(page).last()).toHaveText('–');
});

for (const [name, answer] of Object.entries<Answer>({
  'an error': { status: 503, body: { detail: 'x' } },
  'a broken answer': { body: '{broken' },
  'an answer with no figures': { body: {} },
  'an empty answer': { body: 'null' },
})) {
  test(`${name} from the API says the numbers can't be reached`, async ({ page }) => {
    await open(page, () => answer);
    await expect(status(page)).toHaveText("The live numbers can't be reached right now. Trying again every 30 seconds.");
    await expect(values(page)).toHaveText(['–', '–', '–', '–', '–', '–']);
    // The rest of the dashboard doesn't depend on it.
    await expect(page.getByRole('status')).toHaveText(/^Updated /);
  });
}

test('an outage keeps the last numbers with their time, then recovers', async ({ page }) => {
  let down = false;
  await open(page, () => (down ? { status: 503 } : {}));
  await expect(values(page).first()).toHaveText('1,234');
  down = true;
  await page.clock.runFor(31000);
  await expect(status(page)).toHaveText("The live numbers can't be reached right now. These are from 15:50:30. Trying again every 30 seconds.");
  await expect(values(page).first()).toHaveText('1,234');
  await expect(page.locator('#live-spoken')).toHaveText("The live numbers can't be reached right now.");
  down = false;
  await page.clock.runFor(31000);
  await expect(status(page)).toHaveText(/^Last updated at/);
  await expect(page.locator('#live-spoken')).toHaveText('The live numbers are back.');
});

test('screen readers are not told about every refresh', async ({ page }) => {
  const { calls } = await open(page);
  await expect(values(page).first()).toHaveText('1,234');
  await page.clock.runFor(31000);
  await expect.poll(() => calls.count).toBeGreaterThan(1);
  await expect(page.locator('#live-spoken')).toHaveText('');
});

test("yesterday's numbers are never left under Live today", async ({ page }) => {
  let down = false;
  await open(page, () => (down ? { status: 503 } : {}));
  await expect(values(page).first()).toHaveText('1,234');
  down = true;
  await page.clock.fastForward('14:00:00');
  await expect(values(page).first()).toHaveText('–');
  await expect(status(page)).toHaveText("The live numbers can't be reached right now. Trying again every 30 seconds.");
});

test('text from the API is never read as HTML', async ({ page }) => {
  await open(page, () => ({ body: { ...LIVE, model: { name: '<b>x</b>', version: '<i>y</i>' } } }));
  await expect(page.locator('#live-tiles')).toContainText('<b>x</b>, version <i>y</i>');
  await expect(page.locator('#live-tiles b, #live-tiles i')).toHaveCount(0);
});

test('before the first scan of the day it says so, and stops once there is one', async ({ page }) => {
  let scans = 0;
  await open(page, () => ({ body: { ...LIVE, scans, errors: 0, match_rate: null, p50_ms: null, p95_ms: null } }));
  const empty = page.getByText('No scans yet today.');
  await expect(empty).toBeVisible();
  scans = 1;
  await page.clock.runFor(31000);
  await expect(values(page).first()).toHaveText('1');
  await expect(empty).toBeHidden();
});
