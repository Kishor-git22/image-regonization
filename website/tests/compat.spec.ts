import { readdirSync, readFileSync } from 'node:fs';
import { expect, type Page, test } from '@playwright/test';
import { mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/compat.js', '/app.js');

// Browsers from before 2022 (two errors in GlitchTip). These tests take features out of a current browser;
// they can't show what else a real older one does differently.
const KPI = readFileSync(new URL('./kpi-fixture.json', import.meta.url), 'utf8');

async function olderBrowser(page: Page) {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech/**', (route) => route.abort());
  await mockLive(page);
  await page.route('**/data/kpi.json', (route) => route.fulfill({ contentType: 'application/json', body: KPI }));
  await page.addInitScript(() => {
    delete (Array.prototype as Partial<unknown[]>).at;
    delete (Object as Partial<ObjectConstructor>).hasOwn;
    delete (AbortSignal as Partial<typeof AbortSignal>).timeout;
    delete (Crypto.prototype as Partial<Crypto>).randomUUID;
  });
  return errors;
}

test('the dashboard draws its figures, charts and live totals', async ({ page }) => {
  const errors = await olderBrowser(page);
  await page.goto('/dashboard');
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  await expect(page.locator('#tiles .tile').first()).toBeVisible();
  await expect(page.locator('main svg polyline, main svg path, main svg circle').first()).toBeAttached();
  await expect(page.locator('#live-tiles')).toContainText('1,234'); // asked with AbortSignal.timeout
  expect(errors).toEqual([]);
});

test('the models page draws its charts and tables', async ({ page }) => {
  const errors = await olderBrowser(page);
  await page.goto('/models');
  await expect(page.locator('#model-tiles .tile').first()).toBeVisible();
  await expect(page.locator('#training')).not.toBeEmpty();
  expect(errors).toEqual([]);
});

for (const path of ['/', '/scan', '/team', '/no-such-page']) {
  test(`${path} opens without an error`, async ({ page }) => {
    const errors = await olderBrowser(page);
    await page.goto(path);
    await page.waitForLoadState('load');
    await expect(page.locator('button').first()).toBeAttached();
    expect(errors).toEqual([]);
  });
}

test('without <dialog>, an artwork opens its museum page or says why not, and the views still change', async ({ page }) => {
  const errors = await olderBrowser(page);
  await page.addInitScript(() => {
    delete (HTMLDialogElement.prototype as Partial<HTMLDialogElement>).showModal;
    delete (HTMLDialogElement.prototype as Partial<HTMLDialogElement>).close;
  });
  const artworks = [
    { id: 'met:1', title: 'No page', artist: 'X', date: null, museum: 'The Met', page: null, image: null },
    { id: 'met:2', title: 'With a page', artist: 'Y', date: null, museum: 'The Met', page: 'https://www.metmuseum.org/art/collection/search/2', image: null },
  ];
  await page.route('**/data/catalogue.json', (route) => route.fulfill({ json: artworks }));
  await page.route('https://www.metmuseum.org/**', (route) => route.fulfill({ contentType: 'text/html', body: 'The museum' }));
  await page.goto('/#download');
  await page.evaluate(() => { location.hash = '#catalogue'; });
  await expect(page.locator('#main')).toBeFocused(); // the last step of changing the view
  const [without, withPage] = [page.locator('#grid .card').first(), page.locator('#grid .card').nth(1)];
  const note = "Can't be shown large in this browser";
  await expect(without.getByText(note)).toBeVisible();
  await expect(without).toBeDisabled();
  await expect(without).toHaveAccessibleName(`No page, X. ${note}`);
  await expect(withPage).toHaveAccessibleName("With a page, Y. See it on the museum's website");
  await expect(withPage.getByText(note)).toHaveCount(0);
  await expect(page.locator('#viewer')).toBeHidden();
  expect(errors).toEqual([]);
  await withPage.click();
  await expect(page).toHaveURL('https://www.metmuseum.org/art/collection/search/2');
});

test('without :focus-visible, the bubble of an "i" still goes when the pointer leaves', async ({ page }, info) => {
  test.skip(info.project.name === 'mobile', 'needs a mouse');
  const errors = await olderBrowser(page);
  await page.addInitScript(() => {
    const [matches, supports] = [Element.prototype.matches, CSS.supports];
    CSS.supports = (...args: string[]) => !args[0].includes('focus-visible') && supports.apply(CSS, args as [string]);
    Element.prototype.matches = function (selector: string) {
      if (selector.includes('focus-visible')) throw new SyntaxError('unknown selector');
      return matches.call(this, selector);
    };
  });
  await page.goto('/dashboard');
  await page.locator('main .info').first().hover();
  const bubble = page.locator('.bubble');
  await expect(bubble).toBeVisible();
  await page.mouse.move(2, 400);
  await expect(bubble).toBeHidden();
  expect(errors).toEqual([]);
});

test('no script uses lookbehind, which stops the whole file in Safari before 16.4', () => {
  const folder = new URL('../', import.meta.url);
  for (const name of readdirSync(folder).filter((file) => file.endsWith('.js'))) {
    expect(readFileSync(new URL(name, folder), 'utf8'), name).not.toMatch(/\(\?<[=!]/);
  }
});

test('the stand-ins answer like the real ones', async ({ page }) => {
  await olderBrowser(page);
  await page.goto('/no-such-page');
  const answers = await page.evaluate(async () => {
    const signal = AbortSignal.timeout(20);
    const before = signal.aborted;
    await new Promise((done) => signal.addEventListener('abort', done));
    return {
      at: [[1, 2, 3].at(-1), [1, 2, 3].at(0), [1, 2, 3].at(1.9), [1, 2, 3].at(3), [1, 2, 3].at(-4), [].at(-1)].map(String),
      listed: Object.keys(Array.prototype), // a loop over a list must not meet "at"
      own: [Object.hasOwn({ a: 1 }, 'a'), Object.hasOwn({}, 'toString'), Object.hasOwn(Object.create(null), 'a')],
      aborted: [before, signal.aborted],
      reason: signal.reason.name,
      ids: [crypto.randomUUID(), crypto.randomUUID()],
    };
  });
  expect(answers).toMatchObject({ at: ['3', '1', '2', 'undefined', 'undefined', 'undefined'], listed: [], own: [true, false, false], aborted: [false, true], reason: 'TimeoutError' });
  for (const id of answers.ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  expect(answers.ids[0]).not.toBe(answers.ids[1]);
});

test('a browser that has them keeps its own', async ({ page }) => {
  await page.goto('/no-such-page');
  expect(await page.evaluate(() => [Array.prototype.at, Object.hasOwn, AbortSignal.timeout, crypto.randomUUID].every((own) => String(own).includes('[native code]')))).toBe(true);
});

test('every page loads the stand-ins first', () => {
  const folder = new URL('../', import.meta.url);
  const pages = readdirSync(folder).filter((name) => name.endsWith('.html'));
  expect(pages.length).toBeGreaterThan(5);
  for (const name of pages) {
    const first = readFileSync(new URL(name, folder), 'utf8').match(/<script[^>]*>/)?.[0];
    expect(first, name).toBe('<script src="/compat.js" defer>');
  }
});
