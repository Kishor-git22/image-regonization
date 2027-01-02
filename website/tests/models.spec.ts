import { expect, type Page, test } from '@playwright/test';
import { mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/charts.js', '/averages.js', '/models.js');

// The model comparison (#429). Fixed figures, so the tests never depend on the real results.
const views = (zoomed: number) => ({ full: { photos: 10, right: 10 }, zoomed: { photos: 10, right: zoomed } });
const result = (zoomed: number) => ({ date: '2026-12-22', photos: 20, right: 10 + zoomed, sure: 9 + zoomed, wrong: 1, unknown_photos: 5, unknown_wrong: 0, unseen: { photos: 4, right: 3 }, views: views(zoomed) });
const none = { base: '', options: '', rounds: [] };
const rounds = [
  { round: 1, at: '2026-12-21T05:18:56Z', loss: 0.244, steps: 306, seconds: 2771 },
  { round: 2, at: '2026-12-21T06:06:36Z', loss: 0.156, steps: 306, seconds: 1981 },
];
const CURRENT = { name: 'current', label: 'ArtLens Logic', in_use: true, size_bytes: 88429745, training: none, evaluation: result(6), against_current: null, timing: null };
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
  await expect(page.locator('#model-tiles .tile')).toHaveText(['ArtLens Logic80.0%In use', 'Next <b>one</b>90.0%No clear difference', 'Waiting–Being tested']);
  const row = page.locator('#summary tbody tr').nth(1);
  await expect(row.locator('td')).toHaveText(['2026-12-22', '90.0% of 20', '3 of 4', '85.0%', '1', '0 of 5', '2 (1 never trained on)', '0 (0 never trained on)', '50%', '86.7 MB']);
  await expect(page.locator('#views tbody tr').nth(1)).toHaveText('Zoomed60.0%80.0%');
  await expect(page.locator('#training tbody tr').first()).toContainText('79 min');
  await expect(page.getByRole('img', { name: 'Photos missed. ArtLens Logic: 4 of 20; Next <b>one</b>: 2 of 20' })).toBeVisible();
  await expect(page.getByRole('group', { name: /^Training loss after each round/ })).toBeVisible();
  await expect(page.locator('#missed-chart title').nth(2)).toHaveText('ArtLens Logic, Zoomed: 4 of 10 missed');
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
  await expect(page.locator('#summary tbody tr').nth(1)).toContainText('under 1%');
});

test('says that most test artworks were in the training set', async ({ page }) => {
  await open(page);
  await expect(page.locator('main')).toContainText('Most of the artworks were also in the training set');
});

const timing = (p50: number, steps: object = { embed: 31.6 }) => ({ p50_ms: p50, p95_ms: 856, mean_ms: 300, photos: 20, unknown: 5, quick: 11, views: { full: 43.8, zoomed: 416 }, steps, average: { right: 250, other: 812, views: { full: 61, zoomed: 530 }, steps } });
const TIMED = [{ ...CURRENT, timing: timing(94.6) }, { ...NEXT, timing: timing(120.2, { embed: 40, fast: 4.6, extra: 7 }) }, WAITING];

test('scan times say not measured yet until there is a fair session', async ({ page }) => {
  await open(page);
  await expect(page.locator('#times')).toContainText('Not measured yet');
  await expect(page.locator('#time-panels')).toBeHidden();
});

test("every model's median scan time is shown in seconds, in graphs and tables", async ({ page }) => {
  const errors = await open(page, TIMED);
  await expect(page.locator('#times tbody').first().locator('tr')).toHaveText(['All (median)0.09 s0.12 s', 'All (slowest 5%)0.86 s0.86 s', 'Full0.04 s0.04 s', 'Zoomed0.42 s0.42 s', 'Answered by the quick check11 of 2011 of 20']);
  await expect(page.locator('#times tbody').nth(1).locator('tr')).toHaveText(['AI model0.032 s0.040 s', 'Quick check–0.005 s', 'extra–0.007 s']);
  await expect(page.getByRole('img', { name: 'Median scan time by photo type. ArtLens Logic: 0.09 s per scan; Next <b>one</b>: 0.12 s per scan' })).toBeVisible();
  await expect(page.locator('#time-views-chart title')).toHaveText(['ArtLens Logic, Full: 0.04 s', 'Next <b>one</b>, Full: 0.04 s', 'ArtLens Logic, Zoomed: 0.42 s', 'Next <b>one</b>, Zoomed: 0.42 s']);
  await expect(page.locator('#time-views-chart .axis').nth(1)).toHaveText(/^0\.\d+ s$/);
  // Each model keeps its colour from the other graphs.
  await expect(page.locator('#time-steps-chart .key.c2')).toHaveText('Next <b>one</b>');
  await expect(page.locator('#time-steps-chart title')).toHaveText(['ArtLens Logic, AI model: 0.032 s', 'Next <b>one</b>, AI model: 0.040 s']);
  expect(errors).toEqual([]);
});

for (const path of ['/models', '/dashboard'])
  test(`${path} shows the average time of every model, by photo type and by step`, async ({ page }) => {
    const errors = await open(page, TIMED, path);
    await expect(page.locator('#avg-tiles .tile')).toHaveText(['ArtLens LogicAverage0.30 sMedian0.09 sSlowest 5%0.86 s', 'Next <b>one</b>Average0.30 sMedian0.12 sSlowest 5%0.86 s']);
    await expect(page.locator('#avg-views-chart title')).toHaveText(['ArtLens Logic, Full: 0.06 s', 'Next <b>one</b>, Full: 0.06 s', 'ArtLens Logic, Zoomed: 0.53 s', 'Next <b>one</b>, Zoomed: 0.53 s']);
    await expect(page.locator('#avg-steps-chart title')).toHaveText(['ArtLens Logic, AI model: 0.032 s', 'Next <b>one</b>, AI model: 0.040 s']);
    await expect(page.locator('#avg-table tbody').first().locator('tr')).toHaveText(['All photos0.30 s0.30 s', 'Recognised photos0.25 s0.25 s', 'Not recognised0.81 s0.81 s', 'Full0.06 s0.06 s', 'Zoomed0.53 s0.53 s']);
    await expect(page.locator('#avg-table tbody').nth(1).locator('tr')).toHaveText(['AI model0.032 s0.040 s', 'Quick check–0.005 s', 'extra–0.007 s']);
    await expect(page.locator('#avg-none')).toBeHidden();
    await expect(page.locator('#avg-photos')).toHaveText('Measured in a separate run of 20 photos. 5 of them show artworks that are not in ArtLens, so they count as not recognised.');
    expect(errors).toEqual([]);
    await page.unrouteAll();
    await open(page, MODELS, path);
    await expect(page.locator('#avg-none')).toContainText('Not measured yet');
    await expect(page.locator('#avg-panels')).toBeHidden();
  });

for (const path of ['/models', '/dashboard'])
  test(`${path} names the steps without a time yet`, async ({ page }) => {
    const steps = Object.fromEntries(['decode', 'embed', 'fast', 'fingerprint', 'phash', 'words', 'load', 'prefilter', 'verify', 'crops', 'light', 'lowres', 'steep'].map((step) => [step, 5]));
    await open(page, [{ ...CURRENT, timing: timing(94.6, steps) }], path);
    await expect(page.locator('#avg-table .untimed')).toHaveText('Not measured yet: AI zoom check, Wider search.');
    await page.locator('details:has(#avg-table) > summary').click();
    await expect(page.locator('#avg-table .untimed')).toBeVisible();
    if (path === '/models') await expect(page.locator('#times .untimed')).toHaveText('Not measured yet: AI zoom check, Wider search.');
    await page.unrouteAll();
    await open(page, [{ ...CURRENT, timing: timing(94.6, { ...steps, artlens_crops: 5, wide: 5 }) }], path);
    await expect(page.locator('#avg-table tbody').nth(1)).toContainText('Wider search');
    await expect(page.locator('.untimed')).toHaveCount(0);
  });

test('on a phone the step graph uses short names that fit', async ({ page }) => {
  await page.setViewportSize({ width: 400, height: 800 });
  const steps = { embed: 32, fingerprint: 90, words: 94, verify: 6, crops: 244 };
  await open(page, [{ ...CURRENT, timing: timing(94.6, steps) }]);
  await expect(page.locator('#time-steps-chart .axis[text-anchor=middle]').filter({ hasText: /^[A-Z]/ })).toHaveText(['AI', 'Details', 'Shortlist', 'Shapes', 'Zoom']);
});

for (const width of [320, 390, 1024, 1280])
  test(`every graph names the photo types as the tables do, and the names fit at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const names = ['Full', 'Angled', 'Screen', 'Cluttered', 'Partial', 'Old camera', 'Zoomed'];
    const all = <T>(value: T) => Object.fromEntries(['full', 'angled', 'screen', 'cluttered', 'partial', 'oldcam', 'zoomed'].map((view) => [view, value]));
    const timed = timing(94.6);
    const model = { ...CURRENT, evaluation: { ...result(6), views: all({ photos: 10, right: 6 }) }, timing: { ...timed, views: all(416), average: { ...timed.average, views: all(530) } } };
    await open(page, [model]);
    await expect(page.locator('#views tbody th')).toHaveText(names);
    for (const id of ['missed-chart', 'time-views-chart', 'avg-views-chart']) {
      const labels = page.locator(`#${id} .axis[text-anchor=middle]`).filter({ hasText: /^[A-Z]/ });
      await expect(labels).toHaveText(names);
      const clashes = await page.locator(`#${id} svg.graph`).evaluate((svg) => {
        const edge = svg.getBoundingClientRect();
        const texts = [...svg.querySelectorAll('text')].map((text) => ({ name: text.textContent, box: text.getBoundingClientRect() }));
        const cut = texts.filter(({ box }) => box.left < edge.left || box.right > edge.right || box.bottom > edge.bottom).map(({ name }) => `${name} is cut`);
        const over = texts.flatMap((a, i) => texts.slice(i + 1).filter((b) => a.box.left < b.box.right && b.box.left < a.box.right && a.box.top < b.box.bottom - 2 && b.box.top < a.box.bottom - 2).map((b) => `${a.name} over ${b.name}`));
        return [...cut, ...over];
      });
      expect(clashes).toEqual([]);
    }
  });

test('a model tested without photo types still draws its graph, without errors', async ({ page }) => {
  const errors = await open(page, [{ ...CURRENT, evaluation: { ...result(6), views: {} } }]);
  await expect(page.locator('#summary tbody tr')).toHaveCount(1);
  for (const svg of await page.locator('#missed-chart svg.graph').all()) expect(Number(await svg.getAttribute('height'))).toBeGreaterThan(0);
  expect(errors).toEqual([]);
});

test('the long scan time tables open on request, and at once when nothing is timed', async ({ page }) => {
  await open(page, TIMED);
  const step = page.locator('#times').getByRole('rowheader', { name: 'AI model', exact: true });
  await expect(step).toBeHidden();
  await page.getByText('All scan times, by photo type and step').click();
  await expect(step).toBeVisible();
  await page.unrouteAll();
  await open(page);
  await expect(page.locator('#times')).toBeVisible();
  await expect(page.locator('#times')).toContainText('Not measured yet.');
});

test('more than five models: every one is in the table, the charts keep five', async ({ page }) => {
  await open(page, [CURRENT, ...[1, 2, 3, 4, 5].map((i) => ({ ...NEXT, name: `n${i}`, label: `N${i}` }))]);
  await expect(page.locator('#summary tbody tr')).toHaveCount(6);
  await expect(page.locator('#missed-chart .key')).toHaveText(['ArtLens Logic', 'N2', 'N3', 'N4', 'N5']);
  // A newer model that isn't tested yet never pushes a tested one off the results graph.
  await page.unrouteAll();
  await open(page, [CURRENT, ...[1, 2, 3, 4].map((i) => ({ ...NEXT, name: `n${i}`, label: `N${i}` })), WAITING]);
  await expect(page.locator('#missed-chart .key')).toHaveText(['ArtLens Logic', 'N1', 'N2', 'N3', 'N4']);
});

test('ArtLens without an AI model is one of the entries, with no file size and no AI step', async ({ page }) => {
  const steps = { fingerprint: 80, words: 60 };
  const timing = (p50_ms: number, more = {}) => ({ p50_ms, p95_ms: 900, mean_ms: 300, photos: 20, unknown: 5, quick: 0, views: { full: 40 }, steps: { ...steps, ...more }, average: { right: 200, other: null, views: { full: 40 }, steps: { ...steps, ...more } } });
  const errors = await open(page, [
    { ...CURRENT, timing: timing(90, { embed: 32 }) },
    { ...NEXT, name: 'no-ai', label: 'No AI', no_model: true, size_bytes: 0, training: none, timing: timing(400) },
  ]);
  const row = page.locator('#summary tbody tr').nth(1);
  await expect(row.locator('th')).toHaveText('No AI');
  await expect(row.locator('td').last()).toHaveText('No model');
  await expect(page.locator('#model-tiles .info').nth(1)).toHaveAttribute('aria-label', /AI model switched off/);
  await page.getByText('All average times, by photo type and step').click();
  await page.getByText('All scan times, by photo type and step').click();
  await expect(page.locator('#times').getByRole('row', { name: /^AI model/ }).locator('td')).toHaveText(['0.032 s', '–']);
  await expect(page.locator('#avg-table').getByRole('row', { name: /^AI model/ }).locator('td')).toHaveText(['0.032 s', '–']);
  await expect(page.locator('#avg-table').getByRole('row', { name: /^Not recognised/ }).locator('td')).toHaveText(['–', '–']);
  await expect(page.locator('#training tbody tr')).toHaveCount(0);
  expect(errors).toEqual([]);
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
  const errors = await open(page, TIMED, '/dashboard');
  await expect(page.locator('#models-table tr')).toHaveText([/^Model/, 'ArtLens Logic80.0%10.09 sIn use', 'Next <b>one</b>90.0%10.12 sNo clear difference', 'Waiting–––Being tested']);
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
    await open(page, TIMED, path);
    await expect(page.getByRole('status')).toHaveText('Updated 2026-12-22');
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  }
});

test('the real figures draw without errors', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await mockLive(page);
  await page.goto('/models');
  await expect(page.locator('#model-tiles .tile').first()).toContainText('In use');
  expect(errors).toEqual([]);
});

test('it starts with the answer: which model is in use, and why', async ({ page }) => {
  await open(page);
  await expect(page.locator('#answer')).toHaveText('No tested model is clearly better, so we kept ours: ArtLens Logic.');
  await open(page, [CURRENT, { ...NEXT, against_current: { ...NEXT.against_current, verdict: 'better' } }]);
  await expect(page.locator('#answer')).toHaveText('Clearly better in our tests: Next <b>one</b>. ArtLens Logic is still the one in use.');
  await open(page, [CURRENT, WAITING]); // nothing to say before a result
  await expect(page.locator('#models-status')).toHaveText(/^Updated/);
  await expect(page.locator('#answer')).toBeHidden();
});

test('a table wider than the screen says there is more to the side, and keeps the names in view', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  // errors.js would report these: a table must not grow while its own size is being watched.
  await page.addInitScript(() => {
    (window as unknown as { faults: string[] }).faults = [];
    window.addEventListener('error', (event) => (window as unknown as { faults: string[] }).faults.push(event.message));
  });
  await open(page);
  const table = page.locator('#summary .table-wrap');
  await expect(table).toHaveClass(/more-aside/);
  expect(await table.evaluate((wrap) => getComputedStyle(wrap, '::before').content)).toContain('sideways for more');
  await table.evaluate((wrap) => (wrap.scrollLeft = 300));
  const [name, box] = [await table.locator('tbody th').first().boundingBox(), await table.boundingBox()];
  expect(Math.abs(name!.x - box!.x)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1600, height: 900 });
  await expect(table).not.toHaveClass(/more-aside/);
  expect(await page.evaluate(() => (window as unknown as { faults: string[] }).faults)).toEqual([]);
});

for (const [count, columns] of [[4, { 641: 2, 999: 2, 1000: 4, 1280: 4 }], [5, { 1000: 5, 1280: 5 }]] as const)
  test(`${count} model tiles share one row on a computer`, async ({ page }) => {
    await open(page, Array.from({ length: count }, (_, i) => ({ ...NEXT, name: `m${i}`, label: `Model ${i}` })));
    await expect(page.locator('#model-tiles .tile')).toHaveCount(count);
    for (const [width, expected] of Object.entries(columns)) {
      await page.setViewportSize({ width: Number(width), height: 900 });
      const lefts = await page.locator('#model-tiles .tile').evaluateAll((all) => all.map((tile) => tile.getBoundingClientRect().left));
      expect(new Set(lefts).size, `columns at ${width}px`).toBe(expected);
    }
  });
