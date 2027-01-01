import { expect, type Page, test } from '@playwright/test';
import { mockLive } from './live';
import { openMenu } from './menu';
import { recordCoverage } from './record-coverage';

recordCoverage('/charts.js', '/averages.js', '/dashboard.js');

// The public dashboard (#300). A fixed kpi.json is served so the figures never depend on the real file.
const KPI = {
  generated: '2026-12-10T06:00:00Z',
  speed: [
    { date: '2026-11-10', source: 'demo', scans: 60, all_p50_ms: 950, all_p95_ms: 1700, what_changed: 'first <b>demo</b>' },
    { date: '2026-12-07', source: 'phone', scans: 12, all_p50_ms: 300, all_p95_ms: 500, what_changed: 'phone, first' },
    { date: '2026-12-08', source: 'phone', scans: 12, all_p50_ms: 250, all_p95_ms: 480, what_changed: 'phone, faster' },
    { date: '2026-12-08', source: 'eval', scans: 400, all_p50_ms: 560, all_p95_ms: 830, what_changed: 'test run' },
  ],
  recognition: [
    { date: '2026-11-10', indexed_artworks: 1348, recall_overall: 0.54, recall_zoomed: 0.03, false_matches: 0, queries: 150, p50_ms: 156, p95_ms: null, stage: 'baseline' },
    { date: '2026-12-09', indexed_artworks: 10046, recall_overall: 0.91, recall_zoomed: 0.8, false_matches: 1, queries: 1600, p50_ms: 60, p95_ms: 120, stage: 'ArtLens-1' },
  ],
  tests: [
    { date: '2026-11-10', test_functions: 142 },
    { date: '2026-12-10', test_functions: 1200 },
  ],
  releases: [
    { tag: 'v1.0.0', date: '2026-11-12' },
    { tag: 'v1.43.0', date: '2026-12-10' },
  ],
  quality: { runs: { passed: 94, total: 100 }, tests: { passed: 1204, total: 1205 }, playwright: { passed: 57, total: 60 }, security: { passed: 380, total: 380 } },
};

async function openDashboard(page: Page, body: unknown = KPI, status = 200) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error' && status === 200) errors.push(message.text());
  });
  await mockLive(page);
  await page.route('**/data/kpi.json', (route) =>
    route.fulfill({ status, contentType: 'application/json', body: typeof body === 'string' ? body : JSON.stringify(body) }),
  );
  await page.goto('/dashboard');
  return errors;
}

test('shows the latest figures, the charts and the releases', async ({ page }) => {
  const errors = await openDashboard(page);
  await expect(page.getByRole('status')).toHaveText('Updated 2026-12-10');
  const tiles = page.locator('#tiles');
  await expect(tiles).toContainText('0.25 s');
  await expect(tiles).toContainText('91%');
  await expect(tiles).toContainText('1,200');
  await expect(tiles).toContainText('v1.43.0');
  await expect(page.getByRole('group', { name: /^Median scan time in seconds over time/ })).toBeVisible();
  await expect(page.getByRole('group', { name: /^Recall over time/ })).toBeVisible();
  await expect(page.getByRole('group', { name: /^Automated tests over time/ })).toBeVisible();
  await expect(page.locator('#releases li').first()).toHaveText('v1.43.0 · 2026-12-10');
  expect(errors).toEqual([]);
});

test('figures are shown as text, never as HTML', async ({ page }) => {
  await openDashboard(page);
  await page.locator('#speed-chart svg').focus();
  for (let i = 0; i < 5; i += 1) await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#speed-chart .tip-note')).toHaveText('60 scans, first <b>demo</b>');
});

test('release markers sit on the charts', async ({ page }) => {
  await openDashboard(page);
  await page.getByRole('radio', { name: 'Date' }).check();
  // A release is drawn only inside the chart's own dates: speed runs 10 Nov–8 Dec (v1.0.0 only),
  // tests 10 Nov–10 Dec (both).
  await expect(page.locator('#speed-chart line.release title')).toHaveText(['v1.0.0 (2026-11-12)']);
  await expect(page.locator('#tests-chart line.release title')).toHaveText(['v1.0.0 (2026-11-12)', 'v1.43.0 (2026-12-10)']);
});

test('a later From date drops older figures', async ({ page }) => {
  await openDashboard(page);
  await page.getByLabel('From', { exact: true }).fill('2026-12-04');
  await expect(page.locator('#speed-chart circle')).toHaveCount(3); // phone on 7 and 8 Dec, the test run on 8 Dec
  await expect(page.locator('#recall-chart circle')).toHaveCount(1);
  await expect(page.locator('#releases li')).toHaveCount(1);
  await expect(page.locator('#releases li')).toHaveText('v1.43.0 · 2026-12-10');
  await page.getByLabel('From', { exact: true }).fill('2026-11-10');
  await expect(page.locator('#speed-chart circle')).toHaveCount(4);
});

test('the dates start at the first commit and end at the newest figures', async ({ page }) => {
  await openDashboard(page);
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-11-10');
  await expect(page.getByLabel('To', { exact: true })).toHaveValue('2026-12-10');
  await expect(page.locator('#speed-chart circle')).toHaveCount(4);
  await expect(page.getByRole('radio')).toHaveCount(2); // only Graph by
});

test('From and To choose the figures, both days included', async ({ page }) => {
  const errors = await openDashboard(page, { ...KPI, speed: [...KPI.speed, { date: '2026-12-08', at: '2026-12-08T23:30:00Z', source: 'phone', all_p50_ms: 240 }] });
  await page.getByLabel('To', { exact: true }).fill('2026-12-08');
  await page.getByLabel('From', { exact: true }).fill('2026-12-08');
  await expect(page.locator('#speed-chart circle')).toHaveCount(3); // midnight phone and test run, and the 23:30 scan
  await expect(page.locator('#releases')).toHaveText('No releases in this time range.');
  await page.getByLabel('From', { exact: true }).fill('2026-11-10');
  await page.getByLabel('To', { exact: true }).fill('2026-12-10');
  await expect(page.locator('#speed-chart circle')).toHaveCount(5);
  expect(errors).toEqual([]);
});

test('dates that cannot work say why and keep the last graphs', async ({ page }) => {
  await openDashboard(page);
  const [from, to, alert] = [page.getByLabel('From', { exact: true }), page.getByLabel('To', { exact: true }), page.locator('#dates-error')];
  await to.fill('2026-12-01');
  await expect(page.locator('#speed-chart circle')).toHaveCount(1);
  await from.fill('2026-12-05');
  await expect(alert).toHaveText('The From date must not be after the To date.');
  await expect(page.locator('#speed-chart circle')).toHaveCount(1);
  for (const wrong of ['2026-11-09', '2026-12-11', '']) {
    await from.fill(wrong);
    await expect(alert).toHaveText('Choose dates from 2026-11-10 to 2026-12-10.');
    await expect(from).toHaveAttribute('aria-invalid', 'true');
    await expect(to).toHaveAttribute('aria-invalid', 'false');
    await expect(page.locator('#speed-chart circle')).toHaveCount(1);
    await from.fill('2026-11-10');
    await expect(alert).toHaveText('');
    await expect(from).toHaveAttribute('aria-invalid', 'false');
  }
});

test('Graph by still works while a date is wrong', async ({ page }) => {
  await openDashboard(page);
  await page.getByLabel('From', { exact: true }).fill('2026-11-09');
  await page.getByRole('radio', { name: 'Date' }).check();
  await expect(page.locator('#recall-chart .axis').last()).toHaveText(/ (Nov|Dec)$/);
  await expect(page.locator('#dates-error')).not.toBeEmpty();
});

test('a half-typed year is not called wrong', async ({ page }) => {
  await openDashboard(page);
  const from = page.getByLabel('From', { exact: true });
  await from.fill('0202-12-08');
  await expect(page.locator('#dates-error')).toHaveText('');
  await from.fill('2026-12-08');
  await expect(page.locator('#speed-chart circle')).toHaveCount(2);
});

test('an empty time range says so instead of drawing nothing', async ({ page }) => {
  await openDashboard(page, { ...KPI, speed: [{ date: '2026-11-10', source: 'phone', all_p50_ms: 900, all_p95_ms: 1000 }] });
  await page.getByLabel('From', { exact: true }).fill('2026-11-11');
  await expect(page.locator('#speed-chart')).toHaveText('No figures in this time range.');
});

test('missing or broken data shows a message, not a blank page', async ({ page }) => {
  await openDashboard(page, 'not found', 404);
  await expect(page.getByRole('status')).toHaveText(/could not be loaded/);
  await page.unrouteAll();
  await openDashboard(page, '{broken');
  await expect(page.getByRole('status')).toHaveText(/could not be loaded/);
});

test('blank figures show a dash', async ({ page }) => {
  await openDashboard(page, { generated: '2026-12-10T06:00:00Z', speed: [], recognition: [], tests: [], releases: [] });
  await expect(page.locator('#tiles .tile-value')).toHaveText(['–', '–', '–', '–', '–', '–']);
});

test('fits a phone screen without sideways scrolling', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await openDashboard(page);
  await expect(page.getByRole('status')).toHaveText('Updated 2026-12-10');
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test('the home page links to the dashboard from the header of its views', async ({ page }) => {
  await page.goto('/#download');
  await openMenu(page);
  await expect(page.getByRole('banner').getByRole('link', { name: 'Dashboards' })).toHaveAttribute('href', '/dashboard');
});

test('the real kpi.json holds only the public fields', async ({ request }) => {
  const data = await (await request.get('/data/kpi.json')).json();
  // The KPI report adds "quality" the first time it runs after #374.
  expect(Object.keys(data).filter((key) => key !== 'quality').sort()).toEqual(['generated', 'models', 'recognition', 'releases', 'speed', 'tests']);
  if (data.quality) {
    const counts = { passed: expect.any(Number), total: expect.any(Number) };
    // The report adds "playwright" the first time it runs after that count was added.
    const { playwright = { passed: 0, total: 0 }, ...others } = data.quality;
    expect(playwright).toEqual(counts);
    expect(others).toEqual({ runs: counts, tests: counts, security: counts });
  }
  const text = JSON.stringify(data);
  expect(text).not.toMatch(/\b\d{1,3}(\.\d{1,3}){3}\b/); // no IP addresses
  expect(text).not.toMatch(/install|device|error/i);
});

test('scan time keeps phone scans, test runs and the demo on separate lines', async ({ page }) => {
  await openDashboard(page);
  await expect(page.locator('#speed-chart polyline')).toHaveCount(3);
  await expect(page.locator('#speed-chart tbody tr')).toHaveText(['Phone scans0.25 s0.25 s0.30 s', 'Test runs0.56 s0.56 s0.56 s', 'Demo0.95 s0.95 s0.95 s']);
  // The tile is the latest phone scan, never a test run.
  await expect(page.locator('#tiles .tile').nth(2)).toContainText('Scan time on a phone (median)0.25 s');
  await expect(page.locator('#slow-chart tbody tr').first()).toHaveText('Phone scans0.48 s0.48 s0.50 s');
});

test('the readout follows the pointer and lists every line at that moment', async ({ page }) => {
  await openDashboard(page);
  await page.getByRole('radio', { name: 'Date' }).check();
  const graph = page.locator('#speed-chart svg');
  const box = (await graph.boundingBox())!;
  await graph.hover({ position: { x: box.width - 16, y: 100 } });
  const tip = page.locator('#speed-chart .tip');
  await expect(tip).toContainText('8 Dec');
  await expect(tip).toContainText('Phone scans0.25 s');
  await expect(tip).toContainText('Test runs0.56 s');
  await page.locator('h1').hover();
  await expect(tip).toBeHidden();
});

test('counts are never drawn in fractions', async ({ page }) => {
  for (const wrong of [0, 1]) {
    await page.unrouteAll();
    await openDashboard(page, { ...KPI, recognition: KPI.recognition.map((row) => ({ ...row, false_matches: wrong })) });
    await expect(page.locator('#wrong-chart .axis').nth(0)).toHaveText('0');
    await expect(page.locator('#wrong-chart .axis').nth(1)).toHaveText('1');
    await expect(page.locator('#wrong-chart .axis').nth(2)).toHaveText('#1');
  }
});

test('a tap shows the point under the finger, not the latest one', async ({ page }) => {
  await openDashboard(page);
  const graph = page.locator('#recall-chart svg');
  await graph.dispatchEvent('pointerdown', { clientX: (await graph.boundingBox())!.x + 70 });
  await graph.focus();
  await expect(page.locator('#recall-chart .tip')).toContainText('54%');
});

test('arrow keys read each point out to screen readers', async ({ page }) => {
  await openDashboard(page);
  await page.getByRole('radio', { name: 'Date' }).check();
  await page.locator('#recall-chart svg').focus();
  await page.keyboard.press('ArrowLeft');
  await expect(page.locator('#recall-chart [aria-live]')).toHaveText('10 Nov, Recall 54%, baseline, 150 photos');
});

test('dates without a time never get an invented one', async ({ page }) => {
  await openDashboard(page, { ...KPI, tests: [{ date: '2026-12-09', test_functions: 5 }, { date: '2026-12-10', test_functions: 6 }] });
  await page.getByRole('radio', { name: 'Date' }).check();
  await expect(page.locator('#tests-chart .axis').last()).toHaveText('10 Dec');
});

test('graphs switch between date and iteration', async ({ page }) => {
  await openDashboard(page);
  await expect(page.getByRole('radio', { name: 'Iteration' })).toBeChecked();
  await expect(page.locator('#recall-chart .axis').last()).toHaveText('#2');
  await page.getByRole('radio', { name: 'Date' }).check();
  await expect(page.locator('#recall-chart .axis').last()).toHaveText(/ (Nov|Dec)$/);
  await page.getByRole('radio', { name: 'Iteration' }).check();
  await expect(page.locator('#recall-chart .axis').last()).toHaveText('#2');
  await expect(page.locator('#recall-chart line.release')).toHaveCount(0);
  // Iterations keep their number in the full history when the range is shorter.
  await page.getByLabel('From', { exact: true }).fill('2026-12-04');
  await page.locator('#recall-chart svg').focus();
  await expect(page.locator('#recall-chart .tip')).toHaveText('Iteration 2Recall91%ArtLens-1, 1600 photos');
});

test('recognition is also shown by photo type, with only the types that were tested', async ({ page }) => {
  await openDashboard(page);
  await expect(page.locator('#views-chart tbody tr')).toHaveText(['Zoomed80%3%80%']);
  await expect(page.locator('#wrong-chart tbody tr')).toHaveText('Wrong matches101');
});

test('two figures at the same moment give one point, the later one', async ({ page }) => {
  await openDashboard(page, {
    ...KPI,
    speed: [
      { date: '2026-12-08', source: 'phone', all_p50_ms: 900 },
      { date: '2026-12-08', source: 'phone', all_p50_ms: 250 },
    ],
  });
  await expect(page.locator('#speed-chart circle')).toHaveCount(1);
  await expect(page.locator('#speed-chart tbody tr')).toHaveText('Phone scans0.25 s0.25 s0.25 s');
});

test('two runs on one day with their own times stay two points', async ({ page }) => {
  await openDashboard(page, {
    ...KPI,
    speed: [
      { date: '2026-12-08', at: '2026-12-08T05:00:00Z', source: 'phone', all_p50_ms: 900 },
      { date: '2026-12-08', at: '2026-12-08T09:30:00Z', source: 'phone', all_p50_ms: 250 },
    ],
  });
  await page.getByRole('radio', { name: 'Date' }).check();
  await expect(page.locator('#speed-chart circle')).toHaveCount(2);
  await page.locator('#speed-chart svg').focus();
  await expect(page.locator('#speed-chart .tip-title')).toHaveText('8 Dec, 09:30');
});

test('the recall axis never goes above 100%', async ({ page }) => {
  await openDashboard(page, { ...KPI, recognition: [{ date: '2026-12-09', recall_overall: 0.95, stage: 'x' }] });
  await expect(page.locator('#recall-chart text.axis', { hasText: '%' }).last()).toHaveText('100%');
});

test('each chart has a text summary for screen readers', async ({ page }) => {
  await openDashboard(page);
  await expect(page.getByRole('group', { name: /^Recall over time/ })).toHaveAttribute(
    'aria-label',
    'Recall over time. Recall: 54% to 91%. Use the left and right arrow keys to read each point.',
  );
});

test('a new kind of measurement still gets its own line', async ({ page }) => {
  await openDashboard(page, { ...KPI, speed: [...KPI.speed, { date: '2026-12-09', source: 'tablet', all_p50_ms: 300 }] });
  await expect(page.locator('#speed-chart .key')).toHaveText(['Phone scans', 'Test runs', 'Demo', 'tablet']);
});

const github = (tag: string, date: string, more = {}) => ({ tag_name: tag, published_at: `${date}T09:00:00Z`, draft: false, prerelease: false, ...more });

test('a release made after the figures were saved shows too; drafts and older ones do not', async ({ page }) => {
  await page.route('https://api.github.com/**', (route) =>
    route.fulfill({
      headers: { 'Access-Control-Allow-Origin': '*' },
      json: [github('v9.1.0', '2026-12-12', { draft: true }), github('v9.0.0', '2026-12-12'), github('v1.43.0', '2026-12-10'), github('v0.0.1', '2026-01-01'), null, { tag_name: 7 }],
    }),
  );
  await page.route(/\/(live|updates)$/, (route) => route.abort());
  await page.route('https://artlens.betteruptime.com/**', (route) => route.abort());
  await page.route('**/data/kpi.json', (route) => route.fulfill({ json: { generated: '2026-12-10T06:00:00Z', speed: [], recognition: [], tests: [], models: [], releases: [{ tag: 'v1.43.0', date: '2026-12-10' }] } }));
  await page.goto('/dashboard');
  await expect(page.locator('#tiles .tile').last()).toHaveText('Latest releasev9.0.0on 2026-12-12');
  await expect(page.locator('#releases li')).toHaveText(['v9.0.0 · 2026-12-12', 'v1.43.0 · 2026-12-10']);
  await expect(page.getByLabel('To', { exact: true })).toHaveValue('2026-12-12');
  // A date on one of the new days is still there after a refresh.
  await page.getByLabel('From', { exact: true }).fill('2026-12-11');
  await expect(page.locator('#releases li')).toHaveText(['v9.0.0 · 2026-12-12']);
  await page.reload();
  await expect(page.locator('#releases li')).toHaveText(['v9.0.0 · 2026-12-12']);
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('2026-12-11');
});

for (const [name, body, status] of [['refuses', '{"message":"rate limit"}', 403], ['answers something else', '{"a":1}', 200]] as const) {
  test(`the saved latest release stays when GitHub ${name}`, async ({ page }) => {
    await page.route(/\/(live|updates)$/, (route) => route.abort());
    await page.route('https://artlens.betteruptime.com/**', (route) => route.abort());
    await page.route('https://api.github.com/**', (route) => route.fulfill({ status, headers: { 'Access-Control-Allow-Origin': '*' }, contentType: 'application/json', body }));
    await page.route('**/data/kpi.json', (route) => route.fulfill({ json: { generated: '2026-12-10T06:00:00Z', speed: [], recognition: [], tests: [], models: [], releases: [{ tag: 'v1.43.0', date: '2026-12-10' }] } }));
    await page.goto('/dashboard');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('#tiles .tile').last()).toHaveText('Latest releasev1.43.0on 2026-12-10');
  });
}

test('results come first, and each jump link leads to its part, clear of the header', async ({ page }) => {
  await openDashboard(page);
  await expect(page.getByRole('heading', { level: 2 }).first()).toHaveText('Latest results');
  const jumps = page.getByRole('navigation', { name: 'On this page' }).getByRole('link');
  await expect(jumps).toHaveText(['Results', 'Live', 'Status', 'Accuracy', 'Artworks known', 'Speed', 'Quality', 'Models', 'Average times']);
  for (const link of await jumps.all()) {
    const target = page.locator((await link.getAttribute('href'))!);
    await expect(target).toHaveCount(1);
    await link.evaluate((a: HTMLElement) => a.click());
    await expect(target).toBeInViewport();
  }
});

test('quality checks show counts, and 100% only when every one passed', async ({ page }) => {
  await openDashboard(page);
  const tiles = page.locator('#quality-tiles .tile');
  await expect(tiles.locator('.tile-value')).toHaveText(['94%', '99%', '95%', '100%']);
  await expect(tiles.locator('.hint')).toHaveText(['94 of 100', '1,204 of 1,205', '57 of 60', '380 of 380']);
});

// Three until the KPI report has counted Playwright, then four.
for (const [tiles, quality, rows] of [
  ['three', { ...KPI.quality, playwright: undefined }, { 641: 1, 820: 1, 999: 1, 1280: 1 }],
  ['four', KPI.quality, { 640: 2, 641: 2, 820: 2, 999: 2, 1000: 1, 1280: 1 }],
] as const) {
  test(`${tiles} quality tiles leave no gap at any width`, async ({ page }) => {
    await openDashboard(page, { ...KPI, quality });
    const boxes = () => page.locator('#quality-tiles .tile').evaluateAll((all) => all.map((tile) => tile.getBoundingClientRect().toJSON()));
    for (const [width, expected] of Object.entries(rows)) {
      await page.setViewportSize({ width: Number(width), height: 900 });
      expect(new Set((await boxes()).map((box) => box.top)).size, `rows at ${width}px`).toBe(expected);
    }
    await page.setViewportSize({ width: 640, height: 900 });
    const right = await page.locator('#quality-tiles').evaluate((grid) => grid.getBoundingClientRect().right);
    expect((await boxes()).at(-1)!.right).toBeCloseTo(right, 0);
  });
}

for (const [name, quality] of [['are missing', undefined], ['are empty', { runs: { passed: 0, total: 0 } }], ['are broken', { runs: 'x', tests: null }]] as const) {
  test(`quality checks stay hidden, with their link, while the counts ${name}`, async ({ page }) => {
    const errors = await openDashboard(page, { ...KPI, quality });
    await expect(page.getByRole('status')).toHaveText('Updated 2026-12-10');
    await expect(page.locator('#quality')).toBeHidden();
    await expect(page.getByRole('link', { name: 'Quality', exact: true })).toBeHidden();
    expect(errors).toEqual([]);
  });
}

test('all dates have nothing to compare with, and the page says how to get a comparison', async ({ page }) => {
  await openDashboard(page);
  await expect(page.locator('#compare-note')).toHaveText('Choose a later From date to compare with the days before it.');
  await expect(page.locator('.chart-card th', { hasText: 'Change' })).toHaveCount(0);
});

test('chosen dates are compared with the same number of days before', async ({ page }) => {
  await openDashboard(page, {
    ...KPI,
    recognition: [
      { date: '2026-12-05', recall_overall: 0.5, false_matches: 9 }, // one day too early to count
      { date: '2026-12-06', recall_overall: 0.93, false_matches: 1 },
      { date: '2026-12-08', recall_overall: 0.95, false_matches: 1 },
    ],
    speed: [
      { date: '2026-12-07', source: 'phone', all_p50_ms: 300, all_p95_ms: 400 },
      { date: '2026-12-08', source: 'phone', all_p50_ms: 254, all_p95_ms: 480 },
      { date: '2026-12-09', source: 'eval', all_p50_ms: 560, all_p95_ms: 830 },
    ],
    tests: [{ date: '2026-12-07', test_functions: 1000 }, { date: '2026-12-09', test_functions: 2200 }],
  });
  await page.getByLabel('From', { exact: true }).fill('2026-12-08');
  await page.getByLabel('To', { exact: true }).fill('2026-12-09');
  await expect(page.locator('#compare-note')).toHaveText('Change: the last figure, compared with the last one from the days before (6 Dec to 7 Dec).');
  await expect(page.locator('#recall-chart thead th').last()).toHaveText('Change');
  await expect(page.locator('#recall-chart tbody tr')).toHaveText('Recall95%95%95%+2 points');
  await expect(page.locator('#wrong-chart tbody td').last()).toHaveText('0');
  await expect(page.locator('#recall-chart thead th').last()).toHaveClass('num'); // lined up like the other figures
  // Each kind of scan is compared with itself: there was no test run in the days before.
  await expect(page.locator('#speed-chart tbody tr')).toHaveText(['Phone scans0.25 s0.25 s0.25 s−0.05 s', 'Test runs0.56 s0.56 s0.56 s–']);
  await expect(page.locator('#slow-chart tbody tr').first()).toContainText('+0.08 s');
  await expect(page.locator('#tests-chart tbody td').last()).toHaveText('+1,200');
  // No figures by photo type before, so no column of dashes.
  await expect(page.locator('#views-chart th', { hasText: 'Change' })).toHaveCount(0);
});

test('a period before with no tests says so', async ({ page }) => {
  await openDashboard(page);
  await page.getByLabel('From', { exact: true }).fill('2026-12-01');
  await page.getByLabel('To', { exact: true }).fill('2026-12-10');
  await expect(page.locator('#compare-note')).toHaveText('Nothing was tested in the days before (21 Nov to 30 Nov), so there is no comparison.');
  await expect(page.locator('.chart-card th', { hasText: 'Change' })).toHaveCount(0);
});

test('the days before never reach past the first day, and one day is named once', async ({ page }) => {
  await openDashboard(page);
  await page.getByLabel('From', { exact: true }).fill('2026-11-11');
  await expect(page.locator('#compare-note')).toHaveText('Change: the last figure, compared with the last one from the days before (10 Nov).');
  await expect(page.locator('#recall-chart tbody td').last()).toHaveText('+37 points');
});

test('one point is not "1 points"', async ({ page }) => {
  await openDashboard(page, { ...KPI, recognition: [{ date: '2026-12-07', recall_overall: 0.96 }, { date: '2026-12-08', recall_overall: 0.95 }] });
  await page.getByLabel('From', { exact: true }).fill('2026-12-08');
  await expect(page.locator('#recall-chart tbody td').last()).toHaveText('−1 point');
});

test('the comparison fits a phone', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await openDashboard(page);
  await page.getByLabel('From', { exact: true }).fill('2026-11-11');
  await expect(page.locator('#recall-chart thead th').last()).toHaveText('Change');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test('the number of artworks ArtLens knows is shown, and how it grew', async ({ page }) => {
  await openDashboard(page);
  await expect(page.locator('#tiles .tile').filter({ hasText: 'Artworks it knows' })).toContainText('10,046on 2026-12-09');
  await expect(page.locator('#catalogue-chart tbody tr')).toHaveText('Artworks10,0461,34810,046');
  await page.getByLabel('From', { exact: true }).fill('2026-11-11');
  await expect(page.locator('#catalogue-chart tbody tr')).toHaveText('Artworks10,04610,04610,046+8,698');
});

test('older figures without the number of artworks leave the graph empty, not broken', async ({ page }) => {
  const errors = await openDashboard(page, { ...KPI, recognition: [{ date: '2026-12-09', recall_overall: 0.91 }] });
  await expect(page.locator('#catalogue-chart')).toHaveText('No figures in this time range.');
  expect(errors).toEqual([]);
});

test('the latest figures fill whole rows at any width', async ({ page }) => {
  await openDashboard(page);
  for (const [width, rows] of [[390, [2, 2, 2]], [641, [3, 3]], [1199, [3, 3]], [1280, [6]]] as const) {
    await page.setViewportSize({ width, height: 900 });
    const tops = await page.locator('#tiles .tile').evaluateAll((tiles) => tiles.map((tile) => Math.round(tile.getBoundingClientRect().top)));
    expect([...new Set(tops)].map((top) => tops.filter((other) => other === top).length), `tiles in each row at ${width}px`).toEqual(rows);
  }
});
