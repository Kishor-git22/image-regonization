import { expect, type Page, type Route, test } from '@playwright/test';
import { mockLive, NOTHING_NEW } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/updates.js');

// What is new before a merge (#434), from the API's public /updates. Never the real one.
const ADDRESS = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech/updates';
const CORS = { 'Access-Control-Allow-Origin': '*' };
const RUN = { kind: 'test', source: 'eval', at: '2026-12-31T05:49:36Z', scans: 1600, p50_ms: 98.7, p95_ms: 1309.3, recall: 0.937, wrong: 0, artworks: 10046 };
const PHONE = { kind: 'test', source: 'phone', at: '2026-12-30T10:00:00Z', scans: 12, p50_ms: 227, p95_ms: 378, recall: null, wrong: null, artworks: null };
const MODEL = { kind: 'model', name: 'dinov3-strong', label: 'DINOv3 strong', at: '2026-12-31T08:00:00Z', photos: 1400, right: 1330, sure: 1262, wrong: 1, unknown_photos: 200, unknown_wrong: 0, unseen_photos: 197, unseen_right: 187, verdict: 'better', baseline_at: '2026-12-22T08:43:50Z' };
const NEWS = { checks: { state: 'passed', at: '2026-12-31T09:56:39Z' }, release: { tag: 'v9.0.0', date: '2026-12-31' }, results: [PHONE, RUN, MODEL] };

const views = { full: { photos: 10, right: 10 } };
const evaluation = { date: '2026-12-22', at: '2026-12-22T08:43:50Z', photos: 10, right: 9, sure: 9, wrong: 0, unknown_photos: 5, unknown_wrong: 0, unseen: { photos: 4, right: 3 }, views };
const training = { base: '', options: '', rounds: [] };
const CURRENT = { name: 'current', label: 'ArtLens Logic', in_use: true, size_bytes: 1, training, evaluation, against_current: null, timing: null };
const DINO = { ...CURRENT, name: 'dinov3-strong', label: 'DINOv3 strong', in_use: false };
const saved = (more = {}) => ({
  generated: '2026-12-30T06:00:00Z',
  speed: [],
  recognition: [{ date: '2026-12-29', at: '2026-12-29T00:00:00Z', recall_overall: 0.91, queries: 1600 }],
  tests: [],
  releases: [{ tag: 'v1.0.0', date: '2026-12-29' }],
  models: [CURRENT, DINO],
  quality: { runs: { passed: 9, total: 10 } },
  ...more,
});

async function open(page: Page, news: unknown | ((route: Route) => unknown) = NEWS, path = '/dashboard', kpi: unknown = saved()) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await mockLive(page);
  await page.route('**/updates', typeof news === 'function' ? (news as (route: Route) => unknown) : (route) => route.fulfill({ headers: CORS, json: news }));
  await page.route('**/data/kpi.json', (route) => route.fulfill({ json: kpi }));
  await page.goto(path);
  await expect(page.getByRole('status')).toHaveText('Updated 2026-12-30');
  return errors;
}
const rows = (page: Page) => page.locator('#new-results tbody tr');

test('the dashboard shows new results, newest first, each marked as not merged yet', async ({ page }) => {
  const asked: { url: string; headers: Record<string, string> }[] = [];
  const errors = await open(page, (route: Route) => {
    asked.push({ url: route.request().url(), headers: route.request().headers() });
    return route.fulfill({ headers: CORS, json: NEWS });
  });
  await expect(page.getByRole('heading', { name: 'New results' })).toBeVisible();
  await expect(rows(page)).toHaveText([
    'Test runNot merged yet31 Dec, 05:491,60093.7%00.10 s1.31 s10,046',
    'Phone scansNot merged yet30 Dec, 10:0012––0.23 s0.38 s–',
    'DINOv3 strongNot merged yet31 Dec, 08:001,40095.0%187 of 19710 of 200Better',
  ]);
  await expect(page.locator('.unmerged')).toHaveCount(3);
  await expect(page.getByRole('link', { name: 'New', exact: true })).toBeVisible();
  // The merged figures stay as they are.
  await expect(page.locator('#tiles .tile').first()).toContainText('91%');
  expect(asked.map((request) => request.url)).toEqual([ADDRESS]); // once per visit
  expect(asked[0].headers.referer).toBeUndefined();
  expect(asked[0].headers.cookie).toBeUndefined();
  expect(errors).toEqual([]);
});

test('the models page shows new model results only', async ({ page }) => {
  const errors = await open(page, NEWS, '/models');
  await expect(rows(page)).toHaveText(['DINOv3 strongNot merged yet31 Dec, 08:001,40095.0%187 of 19710 of 200Better']);
  await expect(page.locator('#summary')).not.toContainText('Not merged yet');
  expect(errors).toEqual([]);
});

test('the model in use keeps its name and says so', async ({ page }) => {
  await open(page, { ...NEWS, results: [{ ...MODEL, name: 'current', label: 'other', verdict: null, baseline_at: null }] }, '/models');
  await expect(rows(page)).toHaveText([/^ArtLens LogicNot merged yet.*In use$/]);
});

test('a verdict is shown only against the results on the page', async ({ page }) => {
  for (const change of [
    { baseline_at: '2026-12-31T07:00:00Z' }, // compared with a test of the model in use that is not merged
    { verdict: null, baseline_at: null }, // other photos, or a model sent as the new one in use before the merge
  ]) {
    await open(page, { ...NEWS, results: [{ ...MODEL, ...change }] }, '/models');
    await expect(rows(page)).toHaveText([/^DINOv3 strongNot merged yet.*Not compared yet$/]);
    await page.unrouteAll();
  }
});

test('a new result shows without any merged figures, and without photos the models never trained on', async ({ page }) => {
  const nothing = { generated: '2026-12-30T06:00:00Z', tests: [], releases: [] };
  const errors = await open(page, { ...NEWS, results: [PHONE, RUN, { ...MODEL, unseen_photos: 0, unseen_right: 0 }] }, '/dashboard', nothing);
  await expect(rows(page)).toHaveCount(3);
  await expect(rows(page).last().locator('td, th').nth(4)).toHaveText('–');
  expect(errors).toEqual([]);
});

test('once merged, the results lose their mark', async ({ page }) => {
  const merged = saved({
    recognition: [{ date: '2026-12-31', at: RUN.at, recall_overall: 0.937, queries: 1600 }],
    speed: [{ date: '2026-12-30', at: PHONE.at, source: 'phone', all_p50_ms: 227 }],
    models: [CURRENT, { ...DINO, evaluation: { ...evaluation, at: MODEL.at } }],
  });
  for (const path of ['/dashboard', '/models']) {
    await open(page, NEWS, path, merged);
    if (path === '/dashboard') await expect(page.locator('#checks-now')).toBeVisible(); // the answer has arrived
    else await page.waitForLoadState('networkidle');
    await expect(page.locator('#new')).toBeHidden();
    await expect(page.locator('.unmerged')).toHaveCount(0);
    await page.unrouteAll();
  }
});

for (const [name, news] of Object.entries<unknown | ((route: Route) => unknown)>({
  'cannot be reached': (route: Route) => route.abort(),
  'gives an error': (route: Route) => route.fulfill({ status: 503, headers: CORS, json: NEWS }),
  'answers something else than JSON': (route: Route) => route.fulfill({ headers: CORS, contentType: 'application/json', body: '<html>' }),
  'answers null': null,
  'answers a list': [NEWS],
  'has nothing new': NOTHING_NEW,
  'answers nonsense': { checks: { state: 'constructor', at: NEWS.checks.at }, release: { tag: '<b>v9</b>', date: 'x' }, results: 'x' },
  'has checks without a time': { checks: { state: 'failed', at: 'now' }, release: null, results: { length: 1 } },
  'has impossible results': {
    checks: null,
    release: { tag: 'v9.0.0', date: '2026-13-45' },
    results: [
      null, 7, {}, { ...RUN, recall: 2 }, { ...RUN, recall: null }, { ...RUN, scans: 0 }, { ...RUN, p50_ms: '<b>1</b>' }, { ...RUN, p95_ms: 1 }, { ...RUN, at: '2026-13-45T00:00:00Z' }, { ...RUN, source: 'toString' },
      { ...MODEL, right: 1401 }, { ...MODEL, verdict: 'constructor' }, { ...MODEL, baseline_at: null }, { ...MODEL, baseline_at: '<b>x</b>' }, { ...MODEL, verdict: null }, { ...MODEL, label: 7 }, { ...MODEL, label: 'x'.repeat(41) }, { ...MODEL, wrong: -1 },
    ],
  },
})) {
  for (const path of ['/dashboard', '/models']) {
    test(`${path} keeps its saved figures when the API ${name}`, async ({ page }) => {
      const errors = await open(page, news, path);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('#new')).toBeHidden();
      if (path === '/dashboard') {
        await expect(page.locator('#new-jump')).toBeHidden();
        await expect(page.locator('#checks-now')).toBeHidden();
        await expect(page.locator('#tiles .tile').last()).toHaveText('Latest releasev1.0.0on 2026-12-29');
      }
      expect(errors).toEqual([]);
    });
  }
}

test('text from the API is never read as HTML', async ({ page }) => {
  await open(page, { ...NEWS, results: [{ ...MODEL, name: 'x', label: '<img src=x onerror=alert(1)>' }] });
  await expect(rows(page)).toContainText(['<img src=x onerror=alert(1)>']);
  await expect(page.locator('#new img, #new b')).toHaveCount(0);
});

test('the last checks say passed or not, and never why', async ({ page }) => {
  await open(page);
  const line = page.locator('#checks-now');
  await expect(line).toHaveText('The last checks passed: 31 Dec, 09:56 UTC');
  await expect(line).not.toHaveClass(/warn/);
  await page.unrouteAll();
  await open(page, { ...NEWS, checks: { state: 'failed', at: NEWS.checks.at, reason: 'secret test' } });
  await expect(line).toHaveText('The last checks did not pass: 31 Dec, 09:56 UTC');
  await expect(line).toHaveClass(/warn/);
  await expect(page.locator('body')).not.toContainText('secret');
});

test("the server's latest release is used when GitHub refuses the reader", async ({ page }) => {
  await open(page);
  await expect(page.locator('#tiles .tile').last()).toHaveText('Latest releasev9.0.0on 2026-12-31');
  await expect(page.locator('#releases li').first()).toHaveText('v9.0.0 · 2026-12-31');
});

test('fits a narrow phone, with the mark in view and its meaning one tap away', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  for (const path of ['/dashboard', '/models']) {
    await open(page, NEWS, path);
    await expect(rows(page).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    const wrap = page.locator('#new-results .table-wrap').first();
    await wrap.scrollIntoViewIfNeeded();
    await wrap.evaluate((box) => box.scrollTo({ left: box.scrollWidth, behavior: 'instant' }));
    await expect(wrap.locator('.unmerged').first()).toBeInViewport({ ratio: 1 });
    await page.locator('#new-title .info').click();
    await expect(page.locator('.bubble')).toContainText('approved');
    await page.unrouteAll();
  }
});

test('a refresh keeps the place on the page', async ({ page }) => {
  await open(page);
  await expect(rows(page).first()).toBeVisible();
  await page.locator('#speed').scrollIntoViewIfNeeded();
  await page.waitForTimeout(400); // place.js notes the scroll shortly after it ends
  const before = await page.evaluate(() => window.scrollY);
  expect(before).toBeGreaterThan(200);
  await page.reload();
  await expect(rows(page).first()).toBeVisible();
  await expect.poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - before)).toBeLessThan(5);
});
