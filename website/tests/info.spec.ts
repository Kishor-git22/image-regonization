import { readFileSync } from 'node:fs';
import { expect, type Page, test } from '@playwright/test';
import { mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/info.js');

// The "i" beside the figures on the dashboards, with fixed figures: the KPI report rewrites the real
// kpi.json, and a new model there must not fail these tests.
const FIXED = readFileSync(new URL('./kpi-fixture.json', import.meta.url), 'utf8');

async function open(page: Page, path: string, real = false) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  await mockLive(page);
  if (!real) await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: FIXED }));
  await page.goto(path);
  await expect(page.getByRole('status').first()).toHaveText(/^Updated/);
  return errors;
}
const bubble = (page: Page) => page.locator('.bubble');
const openTables = (page: Page) => page.locator('details').evaluateAll((all) => all.forEach((node) => ((node as HTMLDetailsElement).open = true)));

// Only what a name does not already say: no "i" on Last, Min, Max, dates, releases or file size.
const STEP_NAMES = ['AI model', 'Quick check', 'Find details', 'Shortlist', 'Narrow down', 'Compare shapes', 'Zoomed search', 'Retry, better light', 'Retry, low detail'];
// The average times look the same on both pages: three lines per model, two graphs, two tables.
const AVERAGES = [
  ...Array.from({ length: 4 }, () => ['Average', 'Median', 'Slowest 5%']).flat(),
  'Average time, by photo type',
  'Average time of the main steps',
  'Recognised photos',
  'Not recognised',
  'Screen',
  'Cluttered',
  'Old camera',
  ...STEP_NAMES,
];
const EXPLAINED: Record<string, string[]> = {
  '/dashboard': [
    'Recognised (recall)',
    'Wrong matches, last test',
    'Scan time on a phone (median)',
    'Artworks it knows',
    'Matched',
    'Median scan',
    'Slowest 5% (p95)',
    'Right now',
    'Uptime',
    'Recognised, all photos',
    'Wrong matches per test run',
    'Recognised, by photo type',
    'Artworks ArtLens can recognise',
    'Median scan',
    'Slowest 5% (p95)',
    'Recognised',
    'Wrong matches',
    'Scan time (median)',
    'Against ArtLens Logic',
    ...AVERAGES,
  ],
  '/models': [
    'ArtLens Logic',
    'DINOv2 baseline',
    'DINOv2 strong',
    'DINOv3 strong',
    'Recognised',
    'Never trained on',
    'Firm matches',
    'Wrong matches',
    'Wrong on unknown artworks',
    'Photos gained',
    'Photos lost',
    'Luck alone would do this',
    'Photos missed, by photo type',
    'Screen',
    'Cluttered',
    'Old camera',
    ...AVERAGES,
    'Scan time, by photo type',
    'Time of the main steps',
    'All (median)',
    'All (slowest 5%)',
    'Screen',
    'Cluttered',
    'Old camera',
    'Answered by the quick check',
    ...STEP_NAMES,
    'Training error (loss)',
    'Started from',
    'Rounds',
    'Last loss',
  ],
};
for (const path of Object.keys(EXPLAINED)) {
  test(`${path} explains exactly the figures that need it`, async ({ page }) => {
    const errors = await open(page, path);
    const names = await page.locator('.info').evaluateAll((all) => all.map((node) => node.getAttribute('aria-label')!.split(': ')[0]));
    expect(names).toEqual(EXPLAINED[path]);
    const texts = await page.locator('[data-tell]').evaluateAll((all) => all.map((node) => node.getAttribute('data-tell')!));
    expect(texts.filter((text) => !text || /undefined|null/.test(text))).toEqual([]);
    expect(errors).toEqual([]);
  });

  test(`${path} has no empty explanation with the real figures`, async ({ page }) => {
    const errors = await open(page, path, true);
    const texts = await page.locator('[data-tell]').evaluateAll((all) => all.map((node) => node.getAttribute('data-tell')!));
    expect(texts.length).toBeGreaterThan(0);
    expect(texts.filter((text) => !text || /undefined|null/.test(text))).toEqual([]);
    expect(errors).toEqual([]);
  });

  test(`the bubbles on ${path} stay inside the screen`, async ({ page }) => {
    await open(page, path);
    await openTables(page);
    const outside = await page.evaluate(() => {
      const bad: string[] = [];
      for (const button of document.querySelectorAll<HTMLElement>('.info')) {
        button.focus();
        const box = document.querySelector('.bubble')!.getBoundingClientRect();
        if (box.left < 0 || box.right > innerWidth || box.top < 0 || box.bottom > innerHeight) bad.push(button.dataset.tell!);
      }
      return bad;
    });
    expect(outside).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
}

test('hovering shows the meaning, moving away or Escape hides it', async ({ page }) => {
  await open(page, '/dashboard');
  const button = page.locator('#tiles .info').first();
  await button.hover();
  await expect(bubble(page)).toHaveText('Share of photos of artworks in ArtLens, in the last test, where the right one was found. Higher is better. The small line shows how it changed over time.');
  await bubble(page).hover(); // the bubble itself can be read with the pointer on it
  await page.waitForTimeout(250);
  await expect(bubble(page)).toBeVisible();
  await page.locator('h1').hover();
  await expect(bubble(page)).toBeHidden();
  await button.hover();
  await expect(bubble(page)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(bubble(page)).toBeHidden();
});

test('the keyboard reaches it, and a screen reader hears the meaning', async ({ page }) => {
  await open(page, '/dashboard');
  const button = page.getByRole('button', { name: /^Wrong matches, last test: How often the last test named the wrong artwork/ });
  await button.focus();
  await expect(bubble(page)).toHaveText(/^How often the last test named the wrong artwork/);
  await button.blur();
  await expect(bubble(page)).toBeHidden();
});

test('a tap shows it on a phone', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'touch only');
  await open(page, '/dashboard');
  await page.locator('#tiles .info').last().tap();
  await expect(bubble(page)).toHaveText(/^How many artworks ArtLens could recognise in the last test/);
});

test('both axes explain themselves, and follow Graph by', async ({ page }) => {
  await open(page, '/dashboard');
  const axes = page.locator('#speed-chart svg [data-tell]');
  await axes.first().hover();
  await expect(bubble(page)).toHaveText('Up: seconds per scan. Lower is better.');
  await expect(page.locator('#speed-chart .tip')).toBeHidden();
  await axes.last().hover();
  await expect(bubble(page)).toHaveText('Across: tests in order. #1 is the first.');
  await page.getByRole('radio', { name: 'Date' }).check();
  await axes.last().hover();
  await expect(bubble(page)).toHaveText('Across: the date, with times in UTC.');
  await expect(page.locator('#speed-title + .info')).toHaveCount(1);
  await expect(page.locator('#speed-title + .info')).toHaveAttribute('data-tell', /\nAcross: the date.*\nEach point: one test\.\nDashed lines: releases\.$/s);
});

test('a photo type under the columns explains itself', async ({ page }) => {
  await open(page, '/models');
  await page.locator('#missed-chart svg [data-tell^="Old camera"]').hover();
  await expect(bubble(page)).toHaveText('Old camera: A poor photo, as an old or cheap camera takes.');
});

test('a live refresh keeps the keyboard on the same "i"', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-22T10:20:31Z') });
  await open(page, '/dashboard');
  await expect(page.locator('#live-tiles .tile-value').first()).toHaveText('1,234');
  await page.locator('#live-tiles .info').first().focus();
  const before = await page.locator('#live-tiles .info').first().elementHandle();
  await page.clock.runFor(31000);
  await expect.poll(() => before!.evaluate((node) => node.isConnected)).toBe(false);
  await expect(page.locator('#live-tiles .info').first()).toBeFocused();
  await expect(bubble(page)).toHaveText(/^Share of today’s scans/);
});

test('every graph names both axes, with arrows', async ({ page }) => {
  const names = (id: string) => page.locator(`#${id} .axis-name`);
  await open(page, '/dashboard');
  await expect(page.locator('svg.graph')).toHaveCount(8);
  for (const [id, up] of [['recall', 'Photos recognised (%)'], ['views', 'Photos recognised (%)'], ['speed', 'Seconds per scan'], ['slow', 'Seconds per scan'], ['wrong', 'Wrong matches']])
    await expect(names(`${id}-chart`)).toHaveText([`↑ ${up}`, 'Iteration (test number) →']);
  await expect(names('tests-chart')).toHaveText(['↑ Number of tests', 'Day number →']);
  await page.getByRole('radio', { name: 'Date' }).check();
  await expect(names('speed-chart')).toHaveText(['↑ Seconds per scan', 'Date →']);
  await open(page, '/models');
  await expect(page.locator('svg.graph')).toHaveCount(7);
  await expect(names('avg-views-chart')).toHaveText(['↑ Average seconds', 'Type of photo →']);
  await expect(names('avg-steps-chart')).toHaveText(['↑ Average seconds', 'Step of a scan →']);
  await expect(names('loss-chart')).toHaveText(['↑ Training error (loss)', 'Training round →']);
  await expect(names('round-chart')).toHaveText(['↑ Minutes per round', 'Training round →']);
  await expect(names('missed-chart')).toHaveText(['↑ Photos missed', 'Type of photo →']);
  await expect(names('time-views-chart')).toHaveText(['↑ Seconds per scan', 'Type of photo →']);
  await expect(names('time-steps-chart')).toHaveText(['↑ Seconds', 'Step of a scan →']);
});

test('a tap on an axis keeps its meaning on screen until the next tap', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'touch only');
  await open(page, '/dashboard');
  await page.locator('#speed-chart svg [data-tell]').first().tap();
  await page.waitForTimeout(250);
  await expect(bubble(page)).toHaveText('Up: seconds per scan. Lower is better.');
  await page.locator('#slow-title').tap();
  await expect(bubble(page)).toBeHidden();
});

test('coming back to the "i" in time keeps the bubble', async ({ page }) => {
  await open(page, '/dashboard');
  await page.locator('#tiles .info').first().hover();
  await page.evaluate(() => {
    const over = (node: Element) => node.dispatchEvent(new PointerEvent('pointerover', { bubbles: true, pointerType: 'mouse' }));
    const tile = document.querySelector('#tiles .tile')!;
    for (const node of [tile.querySelector('.tile-label')!, tile, tile.querySelector('.info')!]) over(node);
  });
  await page.waitForTimeout(250);
  await expect(bubble(page)).toBeVisible();
});

test('the bubble goes when its "i" scrolls off the screen', async ({ page }) => {
  await open(page, '/dashboard');
  await page.locator('#tiles .info').first().focus();
  await expect(bubble(page)).toBeVisible();
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
  await expect(bubble(page)).toBeHidden();
});

test('a table heading is announced by its name alone', async ({ page }) => {
  await open(page, '/models');
  await openTables(page);
  await expect(page.getByRole('columnheader', { name: 'Never trained on', exact: true })).toHaveCount(1);
  await expect(page.getByRole('rowheader', { name: 'Shortlist', exact: true })).toHaveCount(2); // average and median
});

test('a live refresh does not reopen a bubble closed with Escape', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-22T10:20:31Z') });
  await open(page, '/dashboard');
  await expect(page.locator('#live-tiles .tile-value').first()).toHaveText('1,234');
  const button = page.locator('#live-tiles .info').first();
  await button.focus();
  await page.keyboard.press('Escape');
  const before = await button.elementHandle();
  await page.clock.runFor(31000);
  await expect.poll(() => before!.evaluate((node) => node.isConnected)).toBe(false);
  await expect(button).toBeFocused();
  await expect(bubble(page)).toBeHidden();
});

for (const [path, title, tab] of [['/dashboard', 'Dashboard', 'Dashboards'], ['/models', 'Models compared', 'Models']]) {
  test(`the header on ${path} shows where you are and where to go`, async ({ page }) => {
    await open(page, path);
    const header = page.getByRole('banner');
    await expect(header.getByRole('link', { name: 'ArtLens', exact: true })).toHaveAttribute('href', '/');
    expect(await header.locator('img').evaluate((logo: HTMLImageElement) => logo.naturalWidth)).toBeGreaterThan(0);
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(title);
    await expect(header.locator('a[aria-current="page"]')).toHaveText([tab]);
  });
}

test('an "i" never starts a line alone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  for (const path of ['/dashboard', '/models']) {
    await open(page, path);
    const alone = await page.locator('.tile-label .info, th .info').evaluateAll((all) =>
      all.filter((node) => {
        const words = document.createRange();
        words.selectNodeContents(node.parentElement!);
        words.setEndBefore(node);
        const last = [...words.getClientRects()].at(-1)!;
        return node.getClientRects().length > 0 && node.getBoundingClientRect().top > last.bottom;
      }).map((node) => node.getAttribute('aria-label')),
    );
    expect(alone).toEqual([]);
  }
});

test('the bubble goes when its "i" slides behind the header', async ({ page }, info) => {
  test.skip(info.project.name === 'mobile', 'the header stays put on wide screens only');
  await open(page, '/dashboard');
  const button = page.locator('#tiles .info').first();
  await button.focus();
  await button.evaluate((node) => scrollBy(0, node.getBoundingClientRect().top - 20));
  await expect(bubble(page)).toBeHidden();
});
