import { expect, type Page, test } from '@playwright/test';
import { mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/charts.js', '/models.js');

// The model comparison (#429). Fixed figures, so the tests never depend on the real results.
const views = (zoomed: number) => ({ full: { photos: 10, right: 10 }, zoomed: { photos: 10, right: zoomed } });
const result = (zoomed: number) => ({ date: '2026-12-22', photos: 20, right: 10 + zoomed, sure: 9 + zoomed, wrong: 1, unknown_photos: 5, unknown_wrong: 0, unseen: { photos: 4, right: 3 }, views: views(zoomed) });
const none = { base: '', options: '', rounds: [] };
const rounds = [
  { round: 1, at: '2026-12-21T05:18:56Z', loss: 0.244, steps: 306, seconds: 2771 },
  { round: 2, at: '2026-12-21T06:06:36Z', loss: 0.156, steps: 306, seconds: 1981 },
];
const CURRENT = { name: 'current', label: 'Current model', in_use: true, size_bytes: 88429745, training: none, evaluation: result(6), against_current: null, timing: null };
const NEXT = { name: 'next', label: 'Next <b>one</b>', in_use: false, size_bytes: 86741092, training: { base: 'dinov3', options: '--epochs 2', rounds }, evaluation: result(8), against_current: { gained: 2, lost: 0, unseen_gained: 1, unseen_lost: 0, chance: 0.5, verdict: 'same' }, timing: null };
const WAITING = { ...NEXT, name: 'waiting', label: 'Waiting', evaluation: null, against_current: null };
const MODELS = [CURRENT, NEXT, WAITING];

async function open(page: Page, models: unknown = MODELS, path = '/models', status = 200) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error' && status === 200) errors.push(message.text());
  });
  const body = { generated: '2026-12-22T06:00:00Z', speed: [], recognition: [], tests: [], releases: [], models };
  await mockLive(page);
  await page.route('**/data/kpi.json', (route) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) }));
  await page.goto(path);
  return errors;
}

test('compares results, photo types and training rounds', async ({ page }) => {
  const errors = await open(page);
  await expect(page.getByRole('status')).toHaveText('Updated 2026-12-22');
  await expect(page.locator('#model-tiles .tile')).toHaveText(['Current model80.0%In use', 'Next <b>one</b>90.0%No clear difference', 'Waiting–Being tested']);
  const row = page.locator('#summary tbody tr').nth(1);
  await expect(row.locator('td')).toHaveText(['2026-12-22', '90.0% of 20', '3 of 4', '85.0%', '1', '0 of 5', '2 (1 never trained on)', '0 (0 never trained on)', '50% of the time', '86.7 MB']);
  await expect(page.locator('#views tbody tr').nth(1)).toHaveText('Zoomed60.0% (4 missed)80.0% (2 missed)');
  await expect(page.locator('#training tbody tr').first()).toContainText('79 min');
  await expect(page.getByRole('img', { name: 'Photos missed. Current model: 4 of 20; Next <b>one</b>: 2 of 20' })).toBeVisible();
  await expect(page.getByRole('group', { name: /^Training loss after each round/ })).toBeVisible();
  await expect(page.locator('#missed-chart title').nth(2)).toHaveText('Current model, Zoomed: 4 of 10 missed');
  expect(errors).toEqual([]);
});

test('labels are shown as text and a model keeps its colour on both charts', async ({ page }) => {
  await open(page);
  await expect(page.locator('main b')).toHaveCount(0);
  await expect(page.locator('#missed-chart .key.c2')).toHaveText('Next <b>one</b>');
  await expect(page.locator('#loss-chart .key.c2')).toHaveText('Next <b>one</b>');
  await expect(page.locator('#loss-chart polyline.c2')).toHaveCount(1);
});

test('training graphs switch between round and date', async ({ page }) => {
  await open(page, [CURRENT, NEXT]);
  await page.locator('#loss-chart svg').focus();
  await expect(page.locator('#loss-chart .tip')).toHaveText('Round 2Next <b>one</b>0.156');
  await page.getByRole('radio', { name: 'Date' }).check();
  await page.locator('#round-chart svg').focus();
  await expect(page.locator('#round-chart .tip')).toHaveText('21 Dec, 06:06Next <b>one</b>33');
  await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#round-chart .tip-title')).toHaveText('21 Dec, 05:18');
});

test('a tiny chance is never shown as zero', async ({ page }) => {
  await open(page, [CURRENT, { ...NEXT, against_current: { ...NEXT.against_current, chance: 0.002, verdict: 'better' } }]);
  await expect(page.locator('#summary tbody tr').nth(1)).toContainText('under 1% of the time');
});

test('says that most test artworks were in the training set', async ({ page }) => {
  await open(page);
  await expect(page.locator('main')).toContainText('Most of the artworks were also in the training set');
});

test('scan times say not measured yet until there is a fair session', async ({ page }) => {
  await open(page);
  await expect(page.locator('#times')).toContainText('Not measured yet');
  await page.unrouteAll();
  const timing = { p50_ms: 94.6, p95_ms: 856, views: { full: 43.8, zoomed: 416 }, steps: { embed: 31.6 } };
  await open(page, [{ ...CURRENT, timing }, { ...NEXT, timing: { ...timing, steps: { fast: 4.6 } } }]);
  await expect(page.locator('#times tbody').first().locator('tr').first()).toHaveText('All (median)0.09 s0.09 s');
  await expect(page.locator('#times tbody').nth(1).locator('tr')).toHaveText(['embed32 ms–', 'fast–5 ms']);
});

test('more than four models: every one is in the table, the charts keep four', async ({ page }) => {
  await open(page, [CURRENT, ...[1, 2, 3, 4].map((i) => ({ ...NEXT, name: `n${i}`, label: `N${i}` }))]);
  await expect(page.locator('#summary tbody tr')).toHaveCount(5);
  await expect(page.locator('#missed-chart .key')).toHaveText(['Current model', 'N2', 'N3', 'N4']);
  // A newer model that isn't tested yet never pushes a tested one off the results graph.
  await page.unrouteAll();
  await open(page, [CURRENT, ...[1, 2, 3].map((i) => ({ ...NEXT, name: `n${i}`, label: `N${i}` })), WAITING]);
  await expect(page.locator('#missed-chart .key')).toHaveText(['Current model', 'N1', 'N2', 'N3']);
});

test('models with no results, no models and broken data each say so', async ({ page }) => {
  const errors = await open(page, [{ ...WAITING, training: none }]);
  await expect(page.locator('#missed-chart')).toHaveText('No test results yet.');
  await expect(page.locator('#loss-chart')).toHaveText('No training records yet.');
  expect(errors).toEqual([]);
  await page.unrouteAll();
  await open(page, []);
  await expect(page.getByRole('status')).toHaveText('No models to compare yet.');
  await page.unrouteAll();
  await open(page, MODELS, '/models', 404);
  await expect(page.getByRole('status')).toHaveText(/could not be loaded/);
});

test('the dashboard has a short comparison that links here', async ({ page }) => {
  const errors = await open(page, MODELS, '/dashboard');
  await expect(page.locator('#models-table tr')).toHaveText([/^Model/, 'Current model80.0%1In use', 'Next <b>one</b>90.0%1No clear difference', 'Waiting––Being tested']);
  await expect(page.getByRole('link', { name: 'Compare them in detail' })).toHaveAttribute('href', '/models');
  expect(errors).toEqual([]);
});

test('the dashboard says so when there are no models', async ({ page }) => {
  await open(page, [], '/dashboard');
  await expect(page.locator('#models-table')).toHaveText('No models to compare yet.');
});

test('fits a phone screen without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  for (const path of ['/models', '/dashboard']) {
    await page.unrouteAll();
    await open(page, MODELS, path);
    await expect(page.getByRole('status')).toHaveText('Updated 2026-12-22');
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  }
});

test('the real figures draw without errors', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/models');
  await expect(page.locator('#model-tiles .tile').first()).toContainText('In use');
  expect(errors).toEqual([]);
});
