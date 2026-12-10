import { expect, type Page, type Request, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

// The team dashboard and API docs (#307). The team API is mocked: no real key or server is used.
const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const KEY = 'team-key-for-tests-0123456789abcdefghij';

const CALLS = {
  window: '24h',
  calls: [{ endpoint: 'scan', calls: 12, errors: 2, errors_by_reason: { 'photo too large': 2 }, p50_ms: 250, p95_ms: 480 }],
};
const DEVICES = {
  new_installs: [
    { date: '2026-12-09', count: 0 },
    { date: '2026-12-10', count: 3 },
  ],
  active_24h: 4,
  active_7d: 9,
};
const SCANS = {
  scans: [
    { at: '2026-12-10T10:00:00', result: 'match', artwork: 'met:1', reason: null, status: 200, ms: 240, stages: 'decode:9', app: '1.2.0', install: '3f2a9c1e' },
    { at: '2026-12-10T09:00:00', result: 'error', artwork: null, reason: '=HYPERLINK("x")', status: 413, ms: 4, stages: null, app: '<b>1.1</b>', install: null },
  ],
};
const SPEC = {
  openapi: '3.1.0',
  info: { title: 'ArtLens API', version: '0.1.0' },
  paths: { '/v1/team/calls': { get: { summary: 'Team calls', responses: { 200: { description: 'OK' } } } } },
};

type Seen = { url: string; key: string | undefined }[];

/** Mock the team API; record every request's URL and X-Team-Key. `accept` decides if the key is good. */
async function mockApi(
  page: Page,
  accept = (key?: string) => key === KEY,
  answer: (path: string) => { status?: number; json?: unknown; delay?: number } | undefined = () => undefined,
): Promise<Seen> {
  const seen: Seen = [];
  await page.route(`${API}/**`, async (route) => {
    const request: Request = route.request();
    const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Team-Key' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    const key = request.headers()['x-team-key'];
    seen.push({ url: request.url(), key });
    if (!accept(key)) return route.fulfill({ status: 401, headers: cors, json: { detail: 'Invalid or missing team key' } });
    const path = new URL(request.url()).pathname;
    const custom = answer(path);
    if (custom?.delay) await new Promise((resolve) => setTimeout(resolve, custom.delay));
    if (custom?.status || custom?.json) return route.fulfill({ status: custom.status ?? 200, headers: cors, json: custom.json ?? {} });
    const body = path.endsWith('/calls') ? CALLS : path.endsWith('/devices') ? DEVICES : path.endsWith('/scans') ? SCANS : SPEC;
    return route.fulfill({ status: 200, headers: cors, json: body });
  });
  return seen;
}

function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
  });
  return errors;
}

async function signIn(page: Page) {
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
}

test('signing in shows calls, installs and the scan log', async ({ page }) => {
  const errors = watchErrors(page);
  const seen = await mockApi(page);
  await signIn(page);
  await expect(page.locator('#calls tbody tr').first()).toHaveText(/scan\s*12\s*2\s*photo too large: 2\s*250\s*480/);
  await expect(page.locator('#device-tiles')).toContainText('Active, last 24 hours4');
  await expect(page.locator('#new-installs')).toHaveText('New installs by day: 2026-12-10: 3');
  await expect(page.locator('#scans tbody tr')).toHaveCount(2);
  expect(seen.every((r) => r.key === KEY)).toBe(true);
  expect(errors).toEqual([]);
});

test('API values are shown as text, never as HTML', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await expect(page.locator('#scans b')).toHaveCount(0);
  await expect(page.locator('#scans tbody tr').nth(1)).toContainText('<b>1.1</b>');
});

test('the key is sent only in the header, never in a URL or kept anywhere but this tab', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByRole('button', { name: 'Show' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  expect(seen.length).toBeGreaterThanOrEqual(4);
  for (const request of seen) expect(request.url).not.toContain(KEY);
  expect(page.url()).not.toContain(KEY);
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('team');
  expect(await page.evaluate(() => document.cookie)).toBe('');
  await expect(page.getByLabel('Team key')).toHaveValue(''); // the box is emptied after sign-in
});

test('a wrong key is refused and nothing is kept', async ({ page }) => {
  await mockApi(page);
  await page.goto('/team');
  await page.getByLabel('Team key').fill('not-the-right-key-0123456789');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText(/was not accepted/);
  await expect(page.locator('#sign-in')).toBeVisible();
  await expect(page.locator('#signed-in')).toBeHidden();
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});

test('sign out clears the key and the data', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('status')).toHaveText('Signed out.');
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
  await expect(page.locator('#scans tbody tr')).toHaveCount(0);
  await page.reload();
  await expect(page.locator('#sign-in')).toBeVisible();
});

test('a key revoked while signed in signs the member out', async ({ page }) => {
  let revoked = false;
  await mockApi(page, (key) => key === KEY && !revoked);
  await signIn(page);
  revoked = true;
  await page.getByRole('button', { name: 'Show' }).click();
  await expect(page.getByRole('alert')).toHaveText(/was not accepted/);
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});

test('the scan filters reach the API as query values', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByLabel('From').fill('2026-12-01');
  await page.getByLabel('To').fill('2026-12-10');
  await page.getByLabel('Result').selectOption('error');
  await page.getByLabel('App version').fill('1.2.0');
  await page.getByLabel('Rows').fill('50');
  await page.getByRole('button', { name: 'Show' }).click();
  await expect.poll(() => seen.at(-1)?.url).toContain('/v1/team/scans?');
  const query = new URL(seen.at(-1)!.url).searchParams;
  expect(Object.fromEntries(query)).toEqual({ since: '2026-12-01', until: '2026-12-10', result: 'error', app: '1.2.0', limit: '50' });
});

test('the call window switches between 24 hours and 7 days', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByLabel('7 days').check();
  await expect.poll(() => seen.at(-1)?.url).toBe(`${API}/v1/team/calls?window=7d`);
});

test('CSV export has every scan, quoted, with spreadsheet formulas neutralised', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^artlens-scans-\d{4}-\d{2}-\d{2}\.csv$/);
  const text = readFileSync(await file.path(), 'utf8');
  const lines = text.trim().split('\r\n');
  expect(lines[0]).toBe('at,result,artwork,reason,ms,stages,app,install');
  expect(lines).toHaveLength(3);
  expect(lines[1]).toBe('"2026-12-10T10:00:00","match","met:1","","240","decode:9","1.2.0","3f2a9c1e"');
  expect(lines[2]).toContain(`"'=HYPERLINK(""x"")"`);
});

test('the team pages are never indexed or cached', async ({ request }) => {
  for (const path of ['/team', '/team-api']) {
    const response = await request.get(path);
    expect(response.headers()['x-robots-tag']).toBe('noindex, nofollow');
    expect(response.headers()['cache-control']).toBe('no-store');
    expect(response.headers()['content-security-policy']).toContain("script-src 'self';");
  }
  // Swagger's icons are data: SVG images, allowed on the API docs page only; scripts stay 'self'.
  const docs = (await request.get('/team-api')).headers()['content-security-policy'];
  expect(docs).toContain("img-src 'self' data:;");
  expect(docs).not.toContain('unsafe');
  expect((await request.get('/team')).headers()['content-security-policy']).not.toContain('data:');
  expect((await request.get('/data/kpi.json')).headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
});

test('the team page fits a phone screen', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await mockApi(page);
  await signIn(page);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

// ---------- Swagger ----------

test('the API docs need a signed-in team member', async ({ page }) => {
  await mockApi(page);
  await page.goto('/team-api');
  await expect(page).toHaveURL(/\/team$/);
});

test('the API docs load the spec with the team key under the real CSP', async ({ page }) => {
  const errors = watchErrors(page);
  const violations: string[] = [];
  page.on('console', (message) => {
    if (/Content Security Policy/i.test(message.text())) violations.push(message.text());
  });
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByRole('link', { name: 'API docs (Swagger)' }).click();
  await expect(page.getByText('Team calls')).toBeVisible();
  const spec = seen.find((r) => r.url === `${API}/v1/team/openapi.json`);
  expect(spec?.key).toBe(KEY);
  expect(violations).toEqual([]);
  expect(errors.filter((e) => !/Content Security Policy/i.test(e))).toEqual([]);
});

test('Try it out sends the team key to the ArtLens API only', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.goto('/team-api');
  await page.getByText('Team calls').click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await expect.poll(() => seen.filter((r) => r.url === `${API}/v1/team/calls`).length).toBe(1);
  expect(seen.find((r) => r.url === `${API}/v1/team/calls`)?.key).toBe(KEY);
});

test('a refused key on the API docs page signs the member out', async ({ page }) => {
  await mockApi(page, () => false);
  await page.goto('/team');
  await page.evaluate((key) => sessionStorage.setItem('artlens-team-key', key), KEY);
  await page.goto('/team-api');
  await expect(page).toHaveURL(/\/team$/);
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});

test('the vendored Swagger UI is exactly the pinned package', async () => {
  const pinned = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).devDependencies['swagger-ui-dist'];
  const installed = JSON.parse(readFileSync(new URL('../node_modules/swagger-ui-dist/package.json', import.meta.url), 'utf8')).version;
  expect(installed).toBe(pinned);
  for (const file of ['swagger-ui-bundle.js', 'swagger-ui.css']) {
    const vendored = readFileSync(new URL(`../vendor/swagger-ui/${file}`, import.meta.url));
    const original = readFileSync(new URL(`../node_modules/swagger-ui-dist/${file}`, import.meta.url));
    expect(vendored.equals(original), file).toBe(true);
  }
});

// ---------- review follow-ups ----------

test('a 403 is treated like a refused key', async ({ page }) => {
  await mockApi(page, () => true, () => ({ status: 403, json: { detail: 'Forbidden' } }));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText(/was not accepted/);
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});

for (const [status, message] of [
  [429, 'Too many requests. Try again in a minute.'],
  [500, 'The API answered 500. Try again shortly.'],
] as const) {
  test(`a ${status} keeps the key and says what happened`, async ({ page }) => {
    await mockApi(page, (key) => key === KEY, (path) => (path.endsWith('/scans') ? { status } : undefined));
    await page.goto('/team');
    await page.getByLabel('Team key').fill(KEY);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('alert')).toHaveText(message);
    expect(await page.evaluate(() => sessionStorage.getItem('artlens-team-key'))).toBe(KEY);
    await expect(page.locator('#signed-in')).toBeVisible();
  });
}

for (const typed of ['short-key-19-chars!', 'x'.repeat(19), 'kéy-with-accents-0123456789', 'has space 0123456789abcdef']) {
  test(`"${typed.slice(0, 12)}…" is not a team key: refused before anything is sent`, async ({ page }) => {
    const seen = await mockApi(page);
    await page.goto('/team');
    await page.getByLabel('Team key').fill(typed);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('alert')).toHaveText('That is not a team key. Paste the whole key you were given.');
    expect(seen).toEqual([]);
    expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
  });
}

test('the longest accepted key (256 characters) is sent; one character more is refused', async ({ page }) => {
  const long = 'a'.repeat(256);
  const seen = await mockApi(page, (key) => key === long);
  await page.goto('/team');
  await page.getByLabel('Team key').fill(long);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  expect(seen[0].key).toBe(long);
  await expect(page.getByLabel('Team key')).toHaveAttribute('maxlength', '256');
});

test('signing out while answers are still on their way leaves nothing behind', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, () => ({ json: undefined, delay: 800 }));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await page.waitForTimeout(1200); // the late answers arrive now
  await expect(page.locator('#scans tbody tr')).toHaveCount(0);
  await expect(page.locator('#calls tbody tr')).toHaveCount(0);
  await expect(page.locator('#device-tiles .tile')).toHaveCount(0);
  await expect(page.getByRole('status')).toHaveText('Signed out.');
  const download = page.waitForEvent('download');
  await page.evaluate(() => (document.getElementById('export') as HTMLButtonElement).click());
  const text = readFileSync(await (await download).path(), 'utf8');
  expect(text.trim().split('\r\n')).toHaveLength(1); // the header row only
});

test('an older scan answer never overwrites a newer one', async ({ page }) => {
  let first = true;
  await mockApi(page, (key) => key === KEY, (path) => {
    if (!path.endsWith('/scans')) return undefined;
    if (first) {
      first = false;
      return { delay: 900, json: { scans: [{ at: 'old', result: 'match' }] } };
    }
    return { json: { scans: [{ at: 'new', result: 'error' }] } };
  });
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'Show' }).click();
  await page.waitForTimeout(1300);
  await expect(page.locator('#scans tbody tr')).toHaveCount(1);
  await expect(page.locator('#scans tbody tr')).toContainText('new');
});

test('stages sent as a list or an object are shown as text, not [object Object]', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/scans')
      ? { json: { scans: [{ at: 't1', result: 'match', stages: { decode: 9 } }, { at: 't2', result: 'match', stages: ['a', 'b'] }] } }
      : undefined,
  );
  await signIn(page);
  await expect(page.locator('#scans tbody tr').first()).toContainText('{"decode":9}');
  await expect(page.locator('#scans tbody tr').nth(1)).toContainText('["a","b"]');
  await expect(page.locator('#scans')).not.toContainText('[object Object]');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const text = readFileSync(await (await download).path(), 'utf8');
  expect(text).toContain('"{""decode"":9}"');
  expect(text).not.toContain('[object Object]');
});

test('focus moves to the new view after signing in and out', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await expect(page.locator('#calls-title')).toBeFocused();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.locator('#sign-in-title')).toBeFocused();
});

test('the key never goes to another address, even if the spec names one', async ({ page }) => {
  const elsewhere: (string | undefined)[] = [];
  await page.route('https://evil.example/**', (route) => {
    elsewhere.push(route.request().headers()['x-team-key']);
    return route.fulfill({ status: 200, json: {} });
  });
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/openapi.json')
      ? {
          json: {
            ...SPEC,
            paths: { '/steal': { get: { summary: 'Elsewhere', servers: [{ url: 'https://evil.example' }], responses: { 200: { description: 'OK' } } } } },
          },
        }
      : undefined,
  );
  await signIn(page);
  await page.goto('/team-api');
  await page.getByText('Elsewhere').click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await page.waitForTimeout(500);
  expect(elsewhere.filter((sent) => sent !== undefined)).toEqual([]); // CSP blocks it, and no key would be added
});

test('Try it out shows the API refusing a request', async ({ page }) => {
  let docsLoaded = false;
  await mockApi(page, (key) => key === KEY, (path) => {
    if (path.endsWith('/openapi.json')) {
      docsLoaded = true;
      return undefined;
    }
    return docsLoaded ? { status: 429, json: { detail: 'Too many requests. Try again shortly.' } } : undefined;
  });
  await signIn(page);
  await page.goto('/team-api');
  await page.getByText('Team calls').click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await expect(page.locator('.live-responses-table tbody .response-col_status').first()).toHaveText(/^429\b/);
});

test('the API docs page has a skip link and reports a failure as an alert', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) => (path.endsWith('/openapi.json') ? { status: 500 } : undefined));
  await signIn(page);
  await page.goto('/team-api');
  await expect(page.getByRole('link', { name: 'Skip to the API docs' })).toHaveAttribute('href', '#swagger');
  await expect(page.getByRole('alert')).toHaveText('The API docs could not be loaded. Try again shortly.');
});
