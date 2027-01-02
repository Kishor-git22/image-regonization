import { expect, type Page, type Route, test } from '@playwright/test';
import { API } from './api.mjs';
import { recordCoverage } from './record-coverage';
import { tapHeight } from './tap';

recordCoverage('/steps.js');

// Next steps and open risks on the team dashboard (#374). GitHub and the team API are mocked.
const KEY = 'team-key-for-tests-0123456789abcdefghij';
const CORS = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Team-Key' };
const NOW = new Date('2026-12-31T12:00:00Z');
const BOT = { login: 'github-actions[bot]' };

const issue = (number: number, title: string, labels: string[] = [], more = {}) => ({ number, title, labels: labels.map((name) => ({ name })), user: { login: 'someone' }, body: '', html_url: 'https://evil.example/', ...more });
const error = (number: number, due: string, more = {}) => issue(number, `Server error ${number}`, ['glitchtip', 'bug', 'priority: high'], { user: BOT, body: `<!-- glitchtip:${number} due:${due} -->\ntext`, ...more });

const ISSUES = [
  error(610, '2027-01-02T09:00:00+00:00'),
  error(600, '2027-01-03T09:00:00+00:00'),
  issue(601, 'A pull request', [], { pull_request: {} }),
  issue(531, 'Move the API', ['priority: high', 'status: next']),
  issue(490, 'Smaller download', ['status: in progress']),
  issue(274, 'ArtLens status', ['priority: high']),
  issue(59, 'Oracle hosting', ['status: blocked']),
  issue(30, 'Old plan', ['priority: medium', 'status: blocked']),
];

test.use({ timezoneId: 'Asia/Kolkata' });

async function open(page: Page, handler: (route: Route) => unknown) {
  await page.clock.install({ time: NOW });
  const errors: string[] = [];
  page.on('pageerror', (problem) => errors.push(problem.message));
  await page.route(`${API}/**`, (route) => {
    const photos = route.request().url().includes('/photos');
    return route.fulfill({ status: photos ? 403 : 200, headers: CORS, json: {} });
  });
  await page.route('https://api.github.com/**', handler);
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.locator('#team-status')).toHaveText(/^Updated /);
  return errors;
}
const answer = (json: unknown) => (route: Route) => route.fulfill({ headers: CORS, json });
const group = (page: Page, name: string) => page.locator('#steps h3', { hasText: name }).locator('xpath=following-sibling::ul[1]').locator('a');

test('lists risks, next steps in order and what waits, each linked to its issue', async ({ page }) => {
  const asked: { url: string; headers: Record<string, string> }[] = [];
  const errors = await open(page, (route) => {
    asked.push({ url: route.request().url(), headers: route.request().headers() });
    return answer(ISSUES)(route);
  });
  await expect(page.locator('#steps h3')).toHaveText(['Open risks (3)', 'Next steps (4)', 'Waiting (2)']);
  await expect(group(page, 'Open risks')).toHaveText(['#610 Server error 610', '#600 Server error 600', '#531 Move the API']);
  await expect(group(page, 'Next steps')).toHaveText(['#610 Server error 610', '#600 Server error 600', '#490 Smaller download', '#531 Move the API']);
  await expect(group(page, 'Waiting')).toHaveText(['#30 Old plan', '#59 Oracle hosting']);
  await expect(group(page, 'Next steps').last()).toHaveAttribute('href', 'https://github.com/Kishor-git22/image-regonization/issues/531');
  await expect(page.locator('#steps li').first()).toContainText('Fix by 2 Jan, 14:30 · high priority');
  await expect(page.locator('#steps li').nth(2)).toContainText('High priority · next');
  // Once, without the team key.
  expect(asked.map((request) => request.url)).toEqual(['https://api.github.com/repos/Kishor-git22/image-regonization/issues?state=open&per_page=100']);
  expect(JSON.stringify(asked[0].headers)).not.toContain(KEY);
  expect(asked[0].headers.referer).toBeUndefined();
  expect(errors).toEqual([]);
});

test('an error past its fix-by time, or with the overdue label, is overdue', async ({ page }) => {
  await open(page, answer([error(1, '2026-12-31T11:59:00+00:00'), issue(2, 'Late', ['overdue'])]));
  await expect(page.locator('#steps li', { hasText: 'Overdue' })).toHaveCount(4); // each is a risk and a next step
});

test("a fix-by time in someone else's issue does not count", async ({ page }) => {
  await open(page, answer([error(1, '2026-12-01T00:00:00+00:00', { user: { login: 'stranger' } }), issue(2, 'Copied', [], { body: '<!-- glitchtip:9 due:2026-12-01T00:00:00+00:00 -->' })]));
  await expect(page.locator('#steps li')).toHaveCount(3);
  await expect(page.locator('#steps')).not.toContainText('Fix by');
  await expect(page.locator('#steps')).not.toContainText('Overdue');
});

test('titles and labels are text, never HTML, and links go only to our issues', async ({ page }) => {
  await open(page, answer([issue(7, '<img src=x onerror=alert(1)><b>bold</b>', ['priority: <i>high</i>'])]));
  await expect(group(page, 'Next steps')).toHaveText('#7 <img src=x onerror=alert(1)><b>bold</b>');
  await expect(page.locator('#steps :is(img, b, i)')).toHaveCount(0);
  for (const link of await page.locator('#steps a').all()) await expect(link).toHaveAttribute('href', 'https://github.com/Kishor-git22/image-regonization/issues/7');
});

test('entries that are not issues are skipped', async ({ page }) => {
  const errors = await open(page, answer([null, 'x', {}, issue(-1, 'minus'), { ...issue(3, 'x'), number: '3/../../evil' }, { ...issue(4, 'x'), title: 5 }, { ...issue(5, 'x'), labels: 'x' }, { ...issue(6, 'Odd labels'), labels: [null, { name: 1 }, 'x'], body: null }]));
  await expect(page.locator('#steps a')).toHaveText(['#6 Odd labels']);
  expect(errors).toEqual([]);
});

test('no open issues is said', async ({ page }) => {
  await open(page, answer([]));
  await expect(page.locator('#steps')).toContainText('Nothing to do right now.');
  await expect(page.locator('#steps-note')).toBeHidden();
});

test('a full page of issues says that older ones can be missing', async ({ page }) => {
  await open(page, answer(Array.from({ length: 100 }, (_, i) => issue(i + 1000, 'x'))));
  await expect(page.locator('#steps-note')).toHaveText(/Only the newest 100/);
});

for (const [name, handler] of [
  ['no connection', (route: Route) => route.abort()],
  ['too many requests', (route: Route) => route.fulfill({ status: 403, headers: CORS, json: { message: 'API rate limit exceeded' } })],
  ['not JSON', (route: Route) => route.fulfill({ headers: CORS, contentType: 'application/json', body: '<html>' })],
  ['not a list', answer({ message: 'x' })],
] as const) {
  test(`${name}: only this list says so, and the member stays signed in`, async ({ page }) => {
    const errors = await open(page, handler);
    await expect(page.locator('#steps-note')).toHaveText(/can't be read from GitHub right now/);
    await expect(page.locator('#steps')).toBeEmpty();
    await expect(page.locator('#signed-in')).toBeVisible();
    await expect(page.locator('#team-error')).toBeEmpty();
    expect(errors).toEqual([]);
  });
}

for (const [name, late] of [['an answer', answer(ISSUES)], ['a failure', (route: Route) => route.abort()]] as const) {
  test(`${name} after signing out is dropped`, async ({ page }) => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await open(page, async (route) => {
      await held;
      await late(route);
    });
    await expect(page.locator('#steps-note')).toHaveText('Asking GitHub…'); // the rest did not wait for it
    await page.getByRole('button', { name: 'Sign out' }).click();
    const done = page.waitForEvent('requestfinished').catch(() => null);
    const failed = page.waitForEvent('requestfailed').catch(() => null);
    release();
    await Promise.race([done, failed]);
    for (let i = 0; i < 3; i += 1) await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
    await expect(page.locator('#steps')).toBeEmpty();
    await expect(page.locator('#steps-note')).toBeHidden();
  });
}

test('nothing is asked before signing in', async ({ page }) => {
  let asked = 0;
  await page.route('https://api.github.com/**', (route) => {
    asked += 1;
    return route.abort();
  });
  await page.goto('/team');
  await expect(page.locator('#sign-in-title')).toBeFocused();
  expect(asked).toBe(0);
});

test('a very long title wraps on a narrow phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await open(page, answer([issue(8, 'x'.repeat(250), ['priority: high'])]));
  await expect(page.locator('#steps a').first()).toBeVisible();
  const [box, inside] = await page.locator('#steps').evaluate((list) => [list.clientWidth, list.scrollWidth]);
  expect(inside).toBeLessThanOrEqual(box);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
});

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 800 } });
  test('the links to the issues are at least 44 pixels high to a finger', async ({ page }) => {
    await open(page, answer(ISSUES));
    const links = page.locator('#steps li a');
    await expect(links).toHaveCount(9);
    for (const link of await links.all()) expect(await tapHeight(link), (await link.textContent())!).toBeGreaterThanOrEqual(43);
  });
});
