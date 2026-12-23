import { expect, type Page, type Request, test } from '@playwright/test';
import { mockLive } from './live';
import { existsSync, readFileSync } from 'node:fs';

// The team dashboard and API docs (#307). The team API is mocked: no real key or server is used.
// Tests that need an answer to arrive late hold it on a gate the test opens itself, never a sleep.
const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const SITE = 'http://127.0.0.1:4173';
const KEY = 'team-key-for-tests-0123456789abcdefghij';
const STORE = 'artlens-team-key';

const CALLS = {
  window: '24h',
  calls: [{ endpoint: 'scan', calls: 12, errors: 2, errors_by_reason: { 'photo too large': 2 }, p50_ms: 250, p95_ms: 480, routes: { artlens_fast: 7, vector: 3 } }],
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
    { at: '2026-12-10T10:00:00', result: 'match', artwork: 'met:1', reason: null, status: 200, ms: 240, stages: 'decode:9', route: 'artlens_fast', app: '1.2.0', install: '3f2a9c1e' },
    { at: '2026-12-10T09:00:00', result: 'error', artwork: null, reason: '=HYPERLINK("x")', status: 413, ms: 4, stages: null, app: '<b>1.1</b>', install: null },
  ],
};
const SPEC = {
  openapi: '3.1.0',
  info: { title: 'ArtLens API', version: '0.1.0' },
  paths: { '/v1/team/calls': { get: { summary: 'Team calls', responses: { 200: { description: 'OK' } } } } },
};
const DEFAULTS: Record<string, unknown> = { calls: CALLS, devices: DEVICES, scans: SCANS, 'openapi.json': SPEC };

type Seen = { url: string; key: string | undefined }[];
/** How the mock answers one path: a status, a body, an abort, or held until `gate` opens. */
type Answer = { status?: number; json?: unknown; abort?: boolean; gate?: Promise<void> };

/** A gate a test opens by hand, so a held answer arrives exactly when the test wants it. */
function gate() {
  let open = () => {};
  const shut = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { shut, open };
}

/** Mock the team API; record each request's URL and X-Team-Key. `accept` decides if the key is good. */
async function mockApi(page: Page, accept = (key?: string) => key === KEY, answer: (path: string) => Answer | undefined = () => undefined): Promise<Seen> {
  const seen: Seen = [];
  await page.route(`${API}/**`, async (route) => {
    const request: Request = route.request();
    const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Team-Key' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    const key = request.headers()['x-team-key'];
    seen.push({ url: request.url(), key });
    const path = new URL(request.url()).pathname;
    const custom = answer(path) ?? {};
    if (custom.gate) await custom.gate;
    if (custom.abort) return route.abort('failed');
    if (!accept(key)) return route.fulfill({ status: 401, headers: cors, json: { detail: 'Invalid or missing team key' } });
    const body = custom.json ?? DEFAULTS[path.split('/').at(-1) ?? ''] ?? {};
    return route.fulfill({ status: custom.status ?? 200, headers: cors, json: body });
  });
  return seen;
}

/** Wait until a held answer for `path` has been delivered and the page has handled it. */
async function delivered(page: Page, path: string, released: () => void) {
  const response = page.waitForResponse((r) => r.url().startsWith(`${API}${path}`));
  released();
  await response;
  // fetch resolves, then .json() parses, in later page tasks: let both run before checking.
  for (let i = 0; i < 3; i += 1) await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 0)));
}

function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error' && !/40[13]|429|50\d|ERR_FAILED/.test(message.text())) errors.push(message.text());
  });
  return errors;
}

async function signIn(page: Page) {
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
}

async function storeKey(page: Page, value: string) {
  await mockLive(page);
  await page.goto('/dashboard'); // any page on the site, to reach its sessionStorage
  await page.evaluate(([name, key]) => sessionStorage.setItem(name, key), [STORE, value]);
}

async function csvOf(page: Page): Promise<string[]> {
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^artlens-scans-\d{4}-\d{2}-\d{2}\.csv$/);
  return readFileSync(await file.path(), 'utf8').replace(/\r\n$/, '').split('\r\n');
}

// ---------- signing in and out ----------

test('signing in shows calls, installs and the scan log', async ({ page }) => {
  const errors = watchErrors(page);
  const seen = await mockApi(page);
  await signIn(page);
  await expect(page.locator('#calls tbody tr').first()).toHaveText(/scan\s*12\s*2\s*photo too large: 2\s*250\s*480/);
  await expect(page.locator('#device-tiles')).toContainText('Active, last 24 hours4');
  await expect(page.locator('#new-installs')).toHaveText('New installs by day: 2026-12-10: 3');
  await expect(page.locator('#scans tbody tr')).toHaveCount(2);
  await expect(page.locator('#scans tbody tr').first()).toContainText('artlens_fast'); // which path answered (#269)
  await expect(page.locator('#calls tbody tr').first()).toContainText('artlens_fast: 7, vector: 3'); // share per path
  expect(seen.every((r) => r.key === KEY)).toBe(true);
  expect(errors).toEqual([]);
});

test('a key already in this tab signs straight in after a reload', async ({ page }) => {
  const seen = await mockApi(page);
  await storeKey(page, KEY);
  await page.goto('/team');
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  await expect(page.locator('#signed-in')).toBeVisible();
  await expect(page.locator('#scans tbody tr')).toHaveCount(2);
  expect(seen.filter((r) => r.key === KEY).length).toBe(3);
});

test('a malformed key left in this tab is cleared and the sign-in form shown', async ({ page }) => {
  const seen = await mockApi(page);
  await storeKey(page, 'bad key with spaces');
  await page.goto('/team');
  await expect(page.locator('#sign-in')).toBeVisible();
  expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBeNull();
  expect(seen).toEqual([]);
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

test('a 403 is treated like a refused key', async ({ page }) => {
  await mockApi(page, () => true, () => ({ status: 403, json: { detail: 'Forbidden' } }));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText(/was not accepted/);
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

test('a key refused while switching the call window signs the member out', async ({ page }) => {
  let revoked = false;
  await mockApi(page, (key) => key === KEY && !revoked);
  await signIn(page);
  revoked = true;
  await page.getByLabel('7 days').check();
  await expect(page.getByRole('alert')).toHaveText(/was not accepted/);
  await expect(page.locator('#sign-in')).toBeVisible();
  await expect(page.locator('#calls tbody tr')).toHaveCount(0);
});

test('focus moves to the new view after signing in and out', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await expect(page.locator('#calls-title')).toBeFocused();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.locator('#sign-in-title')).toBeFocused();
});

// ---------- the key stays private ----------

test('the key is sent only in the header and is kept nowhere but this tab', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByRole('button', { name: 'Show' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  expect(seen.length).toBeGreaterThanOrEqual(4);
  for (const request of seen) expect(request.url).not.toContain(KEY);
  expect(page.url()).not.toContain(KEY);
  const kept = await page.evaluate(() => ({
    local: JSON.stringify(localStorage),
    cookies: document.cookie,
    urls: performance.getEntriesByType('resource').map((entry) => entry.name),
  }));
  expect(kept.local).not.toContain(KEY);
  expect(kept.cookies).not.toContain(KEY);
  for (const url of kept.urls) expect(url).not.toContain(KEY);
  expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBe(KEY); // the one place it lives
  await expect(page.getByLabel('Team key')).toHaveValue(''); // the box is emptied after sign-in
});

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

test('the longest accepted key (256 characters) is sent; the box takes no more', async ({ page }) => {
  const long = 'a'.repeat(256);
  const seen = await mockApi(page, (key) => key === long);
  await page.goto('/team');
  await page.getByLabel('Team key').fill(long);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  expect(seen[0].key).toBe(long);
  await expect(page.getByLabel('Team key')).toHaveAttribute('maxlength', '256');
});

// ---------- what the API says ----------

test('API values are shown as text, never as HTML', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await expect(page.locator('#scans b')).toHaveCount(0);
  await expect(page.locator('#scans tbody tr').nth(1)).toContainText('<b>1.1</b>');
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
    expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBe(KEY);
    await expect(page.locator('#signed-in')).toBeVisible();
  });
}

test('an unreachable API keeps the key and says so', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, () => ({ abort: true }));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText('The team API could not be reached. Try again shortly.');
  expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBe(KEY);
});

test('empty answers show what is empty instead of blank tables', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) => {
    if (path.endsWith('/calls')) return { json: { window: '24h', calls: [] } };
    if (path.endsWith('/devices')) return { json: { new_installs: [{ date: '2026-12-10', count: 0 }], active_24h: 0, active_7d: 0 } };
    if (path.endsWith('/scans')) return { json: { scans: [] } };
    return undefined;
  });
  await signIn(page);
  await expect(page.locator('#calls tbody')).toHaveText('No calls in this window.');
  await expect(page.locator('#scans tbody')).toHaveText('No scans match these filters.');
  await expect(page.locator('#new-installs')).toHaveText('No new installs in the last 30 days.');
  await expect(page.locator('#device-tiles .tile-value')).toHaveText(['0', '0', '0']);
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
});

// ---------- late answers ----------

test('signing out while answers are still on their way leaves nothing behind', async ({ page }) => {
  const held = gate();
  await mockApi(page, (key) => key === KEY, () => ({ gate: held.shut }));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await delivered(page, '/v1/team/', held.open); // calls, devices and scans all arrive now
  await expect(page.locator('#scans tbody tr')).toHaveCount(0);
  await expect(page.locator('#calls tbody tr')).toHaveCount(0);
  await expect(page.locator('#device-tiles .tile')).toHaveCount(0);
  await expect(page.locator('#new-installs')).toHaveText('');
  await expect(page.getByRole('status')).toHaveText('Signed out.');
  const downloading = page.waitForEvent('download');
  await page.evaluate(() => (document.getElementById('export') as HTMLButtonElement).click());
  const download = await downloading;
  expect(readFileSync(await download.path(), 'utf8')).toBe('at,result,artwork,reason,ms,stages,route,app,install\r\n'); // header only
});

for (const view of ['calls', 'devices'] as const) {
  test(`a late ${view} answer after sign out is dropped`, async ({ page }) => {
    const held = gate();
    await mockApi(page, (key) => key === KEY, (path) => (path.endsWith(`/${view}`) ? { gate: held.shut } : undefined));
    await page.goto('/team');
    await page.getByLabel('Team key').fill(KEY);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await page.getByRole('button', { name: 'Sign out' }).click();
    await delivered(page, `/v1/team/${view}`, held.open);
    await expect(page.locator(view === 'calls' ? '#calls tbody tr' : '#device-tiles .tile')).toHaveCount(0);
    await expect(page.getByRole('status')).toHaveText('Signed out.');
  });
}

test('an older scan answer never overwrites a newer one', async ({ page }) => {
  const held = gate();
  let first = true;
  await mockApi(page, (key) => key === KEY, (path) => {
    if (!path.endsWith('/scans')) return undefined;
    if (first) {
      first = false;
      return { gate: held.shut, json: { scans: [{ at: 'old', result: 'match' }] } };
    }
    return { json: { scans: [{ at: 'new', result: 'error' }] } };
  });
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'Show' }).click();
  await expect(page.locator('#scans tbody tr')).toContainText('new');
  await delivered(page, '/v1/team/scans', held.open); // the old answer arrives last
  await expect(page.locator('#scans tbody tr')).toHaveCount(1);
  await expect(page.locator('#scans tbody tr')).toContainText('new');
});

// ---------- filters and export ----------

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

test('CSV export: every scan, quoted, special characters kept, every formula start neutralised', async ({ page }) => {
  const reasons = ['=HYPERLINK("x")', '+1', '-1', '@SUM(1)', '\tx', '\rx', 'a,"b"\nc', 'plain'];
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/scans')
      ? { json: { scans: reasons.map((reason, n) => ({ at: `t${n}`, result: 'error', reason, ms: 4, stages: n === 0 ? { decode: 9 } : null })) } }
      : undefined,
  );
  await signIn(page);
  const lines = await csvOf(page);
  expect(lines).toEqual([
    'at,result,artwork,reason,ms,stages,route,app,install',
    `"t0","error","","'=HYPERLINK(""x"")","4","{""decode"":9}","","",""`,
    `"t1","error","","'+1","4","","","",""`,
    `"t2","error","","'-1","4","","","",""`,
    `"t3","error","","'@SUM(1)","4","","","",""`,
    `"t4","error","","'\tx","4","","","",""`,
    `"t5","error","","'\rx","4","","","",""`,
    `"t6","error","","a,""b""\nc","4","","","",""`,
    `"t7","error","","plain","4","","","",""`,
  ]);
});

// ---------- headers and layout ----------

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
  const seen = await mockApi(page);
  await page.goto('/team-api');
  await expect(page).toHaveURL(/\/team$/);
  expect(seen).toEqual([]);
});

test('a malformed key in this tab is cleared before the API docs ask for anything', async ({ page }) => {
  const seen = await mockApi(page);
  await storeKey(page, 'bad key with spaces');
  await page.goto('/team-api');
  await expect(page).toHaveURL(/\/team$/);
  expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBeNull();
  expect(seen).toEqual([]);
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
  expect(seen.find((r) => r.url === `${API}/v1/team/openapi.json`)?.key).toBe(KEY);
  // The docs' own title is not squeezed into one of our "i" circles, and the page is white like the others.
  expect((await page.locator('.swagger-ui .info').boundingBox())!.width).toBeGreaterThan(200);
  await expect(page.locator('html')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await expect(page.locator('html')).not.toHaveClass(/dark-mode/); // the docs' own switch to light text
  expect(violations).toEqual([]);
  expect(errors.filter((e) => !/Content Security Policy/i.test(e))).toEqual([]);
});

test('Try it out sends the team key to the ArtLens API, even when the spec names another server', async ({ page }) => {
  const local: (string | undefined)[] = [];
  await page.route(`${SITE}/v1/**`, (route) => {
    local.push(route.request().headers()['x-team-key']);
    return route.fulfill({ status: 200, json: {} });
  });
  const seen = await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/openapi.json') ? { json: { ...SPEC, servers: [{ url: SITE }] } } : undefined,
  );
  await signIn(page);
  await page.goto('/team-api');
  await page.getByText('Team calls').click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await expect.poll(() => seen.filter((r) => r.url === `${API}/v1/team/calls`).length).toBe(1);
  expect(seen.find((r) => r.url === `${API}/v1/team/calls`)?.key).toBe(KEY);
  expect(local).toEqual([]); // the spec's own server was replaced by the API
});

test('Try it out never adds the key for any other address', async ({ page }) => {
  // A path whose server is this site: the CSP lets the request through, so only the interceptor's
  // origin check can keep the key out of it.
  const elsewhere: (string | undefined)[] = [];
  await page.route(`${SITE}/elsewhere`, (route) => {
    elsewhere.push(route.request().headers()['x-team-key']);
    return route.fulfill({ status: 200, json: { ok: true } });
  });
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/openapi.json')
      ? {
          json: {
            ...SPEC,
            paths: { '/elsewhere': { get: { summary: 'Elsewhere', servers: [{ url: SITE }], responses: { 200: { description: 'OK' } } } } },
          },
        }
      : undefined,
  );
  await signIn(page);
  await page.goto('/team-api');
  await page.locator('.opblock-summary-description', { hasText: 'Elsewhere' }).click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await expect.poll(() => elsewhere.length).toBe(1);
  expect(elsewhere).toEqual([undefined]);
});

test('Try it out shows the API refusing a request', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/calls') ? { status: 429, json: { detail: 'Too many requests. Try again shortly.' } } : undefined,
  );
  await page.goto('/team');
  await storeKey(page, KEY);
  await page.goto('/team-api');
  await page.getByText('Team calls').click();
  await page.getByRole('button', { name: 'Try it out' }).click();
  await page.getByRole('button', { name: 'Execute' }).click();
  await expect(page.locator('.live-responses-table tbody .response-col_status').first()).toHaveText(/^429\b/);
});

test('a refused key on the API docs page signs the member out', async ({ page }) => {
  await mockApi(page, () => false);
  await storeKey(page, KEY);
  await page.goto('/team-api');
  await expect(page).toHaveURL(/\/team$/);
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});

for (const failure of [{ status: 500 }, { abort: true }] as const) {
  test(`API docs that fail to load (${'status' in failure ? failure.status : 'no connection'}) keep the key and say so`, async ({ page }) => {
    await mockApi(page, (key) => key === KEY, (path) => (path.endsWith('/openapi.json') ? failure : undefined));
    await storeKey(page, KEY);
    await page.goto('/team-api');
    await expect(page.getByRole('alert')).toHaveText('The API docs could not be loaded. Try again shortly.');
    await expect(page).toHaveURL(/\/team-api$/);
    expect(await page.evaluate((name) => sessionStorage.getItem(name), STORE)).toBe(KEY);
    await expect(page.getByRole('link', { name: 'Skip to the API docs' })).toHaveAttribute('href', '#swagger');
  });
}

// ---------- the vendored library ----------

const PACKAGE = new URL('../node_modules/swagger-ui-dist/', import.meta.url);
const VENDORED = ['swagger-ui-bundle.js', 'swagger-ui.css', 'LICENSE', 'NOTICE'];

test('the vendored Swagger UI is exactly the pinned package, all four files', async () => {
  test.skip(!existsSync(PACKAGE), 'run `npm ci` in website/ first: this compares vendor/swagger-ui with node_modules');
  const pinned = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).devDependencies['swagger-ui-dist'];
  const installed = JSON.parse(readFileSync(new URL('package.json', PACKAGE), 'utf8')).version;
  expect(installed).toBe(pinned);
  for (const file of VENDORED) {
    const vendored = readFileSync(new URL(`../vendor/swagger-ui/${file}`, import.meta.url));
    expect(vendored.equals(readFileSync(new URL(file, PACKAGE))), file).toBe(true);
  }
});

test('the vendor script copies exactly those four files, without shell brace expansion', () => {
  const script: string = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).scripts.vendor;
  expect(script).not.toMatch(/[{}]/);
  expect(script).toContain('mkdir -p vendor/swagger-ui');
  for (const file of VENDORED) expect(script).toContain(`node_modules/swagger-ui-dist/${file}`);
});

test('a refresh keeps the chosen window and the scan filters, and never puts the key in the history', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByLabel('7 days').check();
  await page.getByLabel('Rows').fill('25');
  await page.getByLabel('App version').fill('1.2.3');
  await page.locator('#scan-filters').getByRole('button').first().click();
  await expect.poll(() => seen.at(-1)!.url).toContain('limit=25');
  seen.length = 0;
  await page.reload();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  await expect(page.getByLabel('7 days')).toBeChecked();
  await expect(page.getByLabel('Rows')).toHaveValue('25');
  expect(seen.some((r) => r.url.includes('limit=25') && r.url.includes('app=1.2.3'))).toBe(true);
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain(KEY);
});
