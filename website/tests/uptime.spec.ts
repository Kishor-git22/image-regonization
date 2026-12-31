import { expect, type Page, type Route, test } from '@playwright/test';
import { mockLive, uptimeAnswer } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/uptime.js');

// The dashboard's Server status (#374), from Better Stack's public status page. Never the real one.
const ADDRESS = 'https://artlens.betteruptime.com/index.json';
const CORS = { 'Access-Control-Allow-Origin': '*' };
const OPERATIONAL = { status: 'operational', downtime_duration: 0 };

async function open(page: Page, handler: (route: Route) => unknown) {
  await page.clock.install({ time: new Date('2026-12-11T12:00:00Z') });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await mockLive(page);
  await page.route('https://artlens.betteruptime.com/**', handler);
  await page.goto('/dashboard');
  return errors;
}
const answer = (json: unknown) => (route: Route) => route.fulfill({ headers: CORS, json });
const values = (page: Page) => page.locator('#uptime-tiles .tile-value');
const note = (page: Page) => page.locator('#uptime-note');

async function expectUnknown(page: Page) {
  await expect(note(page)).toHaveText(/can't be read right now/);
  await expect(values(page)).toHaveText(['–', '–']);
  await expect(page.locator('#status')).not.toContainText('Working');
  await expect(page.locator('#status').getByRole('link', { name: 'Full status page' })).toHaveAttribute('href', 'https://artlens.betteruptime.com/');
}

test('shows that the server works, its uptime and since when', async ({ page }) => {
  const asked: { url: string; headers: Record<string, string> }[] = [];
  const errors = await open(page, (route) => {
    asked.push({ url: route.request().url(), headers: route.request().headers() });
    return answer(uptimeAnswer())(route);
  });
  await expect(values(page)).toHaveText(['Working', '81.6%']);
  await expect(page.locator('#uptime-tiles')).toContainText('since 10 Dec 2026');
  await expect(note(page)).toHaveText(/^Checked from outside by Better Stack, every few minutes\. Read at \d\d:\d\d\.$/);
  await expect(page.locator('#uptime-tiles .info')).toHaveCount(2);
  expect(asked.map((request) => request.url)).toEqual([ADDRESS]); // once, and only this address
  expect(asked[0].headers.referer).toBeUndefined();
  expect(asked[0].headers.cookie).toBeUndefined();
  expect(errors).toEqual([]);
});

for (const [status, words, tone] of [['downtime', 'Not working', /bad/], ['degraded', 'Partly working', /bad/], ['maintenance', 'Being updated', /tile/]] as const) {
  test(`${status} is said in plain words`, async ({ page }) => {
    await open(page, answer(uptimeAnswer({ status })));
    await expect(values(page).first()).toHaveText(words);
    await expect(page.locator('#uptime-tiles .tile').first()).toHaveClass(tone);
  });
}

test('until there is an answer nothing is called working', async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await open(page, async (route) => {
    await held;
    await answer(uptimeAnswer())(route);
  });
  await expect(values(page)).toHaveText(['–', '–']);
  release();
  await expect(values(page).first()).toHaveText('Working');
});

test('uptime is rounded down, so 100% means never down', async ({ page }) => {
  await open(page, answer(uptimeAnswer({ availability: 0.99999 })));
  await expect(values(page).last()).toHaveText('99.9%');
});

test('once every listed day was checked, the uptime is worked out from those days', async ({ page }) => {
  const day = (name: string, downtime_duration: number) => ({ day: name, status: 'downtime', downtime_duration });
  // A full day with 6 hours down and half of today with 3 hours down: 9 of 36 hours. The paused day is left out.
  const status_history = [day('2026-12-09', 21600), { day: '2026-12-10', status: 'not_monitored', downtime_duration: 0 }, day('2026-12-11', 10800)];
  await open(page, answer(uptimeAnswer({ status_history, availability: 0.5 })));
  await expect(values(page).last()).toHaveText(/^(75\.0|74\.9)%$/); // the page's clock moves on a little
  await expect(page.locator('#uptime-tiles')).toContainText('since 9 Dec 2026');
});

for (const [name, handler] of [
  ['no connection', (route: Route) => route.abort()],
  ['an error', (route: Route) => route.fulfill({ status: 500, headers: CORS, json: uptimeAnswer() })],
  ['not JSON', (route: Route) => route.fulfill({ headers: CORS, contentType: 'application/json', body: '<html>' })],
  ['null', answer(null)],
  ['a list', answer([])],
  ['no server in it', answer({ included: [null, { type: 'other' }] })],
  ['no details', answer({ included: [{ type: 'status_page_resource' }] })],
  ['an unknown status', answer(uptimeAnswer({ status: 'constructor' }))],
  ['a status that is a list', answer(uptimeAnswer({ status: ['operational'] }))],
  ['a status that is no longer updated', answer(uptimeAnswer({ status_not_updated_since: '2026-12-10T00:00:00Z' }))],
] as const) {
  test(`${name}: says the status can't be read, never "Working"`, async ({ page }) => {
    const errors = await open(page, handler);
    await expectUnknown(page);
    expect(errors).toEqual([]);
  });
}

test('no answer in time counts as unreadable', async ({ page }) => {
  await open(page, () => {}); // never answered
  await expect(values(page)).toHaveText(['–', '–']);
  await page.clock.fastForward(8001);
  await expectUnknown(page);
});

for (const [name, api] of [
  ['text', { availability: '<img src=x onerror=alert(1)>' }],
  ['above 1', { availability: 81.6 }],
  ['no days', { status_history: 'x' }],
  ['never checked', { status_history: [{ day: '2026-12-10', status: 'not_monitored' }] }],
  ['hostile day', { status_history: [{ day: '<b>2026-12-10</b>', status: 'x' }] }],
  ['impossible day', { status_history: [{ day: '2026-13-45', ...OPERATIONAL }] }],
  ['broken day', { status_history: [null] }],
  ['no downtime', { status_history: [{ day: '2026-12-10', status: 'downtime' }] }],
] as const) {
  test(`an uptime that makes no sense (${name}) is left out`, async ({ page }) => {
    await open(page, answer(uptimeAnswer(api)));
    await expect(values(page)).toHaveText(['Working', '–']);
    await expect(page.locator('#uptime-tiles :is(b, img)')).toHaveCount(0);
  });
}

test('fits a narrow phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await open(page, answer(uptimeAnswer({ status: 'degraded' })));
  await expect(values(page).first()).toHaveText('Partly working');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  for (const tile of await page.locator('#uptime-tiles .tile').all()) expect(await tile.evaluate((box) => box.scrollWidth <= box.clientWidth)).toBe(true);
});
