import { expect, type Page, type Request, type Route, test } from '@playwright/test';
import { mockLive } from './live';
import { readFileSync } from 'node:fs';
import { recordCoverage } from './record-coverage';

recordCoverage('/team.js', '/photos.js');

// The page also asks GitHub for the open issues (#374, steps.spec.ts): none here.
test.beforeEach(({ page }) => page.route('https://api.github.com/**', (route) => route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: [] })));

// The team dashboard (#307). The team API is mocked: no real key or server is used.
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
const SLOWEST = {
  window: '7d',
  scans: [
    { at: '2026-12-10T10:00:00', ms: 1620, part: 'body', part_ms: 910, stage: 'verify', stage_ms: 240, result: 'match', artwork: 'met:1', app: '1.2.0', install: '3f2a9c1e' },
    { at: '2026-12-10T09:00:00', ms: 90, part: null, part_ms: null, stage: null, stage_ms: null, result: 'no_match', artwork: null, app: '<b>1.1</b>', install: null },
  ],
};
const DEFAULTS: Record<string, unknown> = { calls: CALLS, slowest: SLOWEST, devices: DEVICES, scans: SCANS };
// Visitors' photos (#494): an ordinary team key is refused them, as here unless a test answers otherwise.
const NOT_THE_OWNER: Answer = { status: 403, json: { detail: "This team key can't review photos" } };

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
    const custom = answer(path) ?? (path.startsWith('/v1/team/photos') ? NOT_THE_OWNER : {});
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
  expect(seen.filter((r) => r.key === KEY).length).toBe(5);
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
  await expect(page.locator('#slowest tbody tr')).toHaveCount(0);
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
  await page.getByRole('group', { name: 'Window' }).getByLabel('7 days').check();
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
  expect(seen.length).toBeGreaterThanOrEqual(5);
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
    if (path.endsWith('/slowest')) return { json: { window: '7d', scans: [] } };
    return undefined;
  });
  await signIn(page);
  await expect(page.locator('#calls tbody')).toHaveText('No calls in this window.');
  await expect(page.locator('#scans tbody')).toHaveText('No scans match these filters.');
  await expect(page.locator('#slowest tbody')).toHaveText('No scans in this time.');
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

// ---------- slowest scans ----------

test('the slowest scans say in seconds and plain words where the time went', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  const rows = page.locator('#slowest tbody tr');
  await expect(rows).toHaveCount(2);
  await expect(rows.first().locator('td')).toHaveText(['2026-12-10T10:00:00', '1.62 s', 'Photo upload, 0.91 s', 'Compare shapes, 0.24 s', 'match', 'met:1', '1.2.0', '3f2a9c1e']);
  // Logged before the times were recorded; and values are text, never HTML.
  await expect(rows.nth(1).locator('td')).toHaveText(['2026-12-10T09:00:00', '0.09 s', '–', '–', 'no_match', '–', '<b>1.1</b>', '–']);
});

test('a part or step this page has no words for is shown by its own name', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) =>
    path.endsWith('/slowest') ? { json: { scans: [{ at: 't1', ms: 500, part: 'constructor', part_ms: 300, stage: 'newstep', stage_ms: 200, result: 'match' }] } } : undefined,
  );
  await signIn(page);
  await expect(page.locator('#slowest tbody tr')).toContainText('constructor, 0.30 s');
  await expect(page.locator('#slowest tbody tr')).toContainText('newstep, 0.20 s');
});

test('the slowest scans start with 7 days and switch to 24 hours on their own', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  expect(seen.map((r) => r.url)).toContain(`${API}/v1/team/slowest?window=7d`);
  await page.getByRole('group', { name: 'Slowest in' }).getByLabel('24 hours').check();
  await expect.poll(() => seen.at(-1)?.url).toBe(`${API}/v1/team/slowest?window=24h`);
  expect(seen.filter((r) => r.url.includes('/calls')).length).toBe(1); // the API calls table is left alone
});

test('a server without the slowest list yet leaves the rest of the dashboard working', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) => (path.endsWith('/slowest') ? { status: 404, json: { detail: 'Not Found' } } : undefined));
  await signIn(page);
  await expect(page.locator('#slowest tbody')).toHaveText('The server needs an update before it can show this list.');
  await expect(page.locator('#scans tbody tr')).toHaveCount(2);
  await expect(page.getByRole('alert')).toHaveText('');
});

test('another problem with the slowest list is said out loud', async ({ page }) => {
  await mockApi(page, (key) => key === KEY, (path) => (path.endsWith('/slowest') ? { status: 500 } : undefined));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toHaveText('The API answered 500. Try again shortly.');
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

for (const view of ['calls', 'slowest', 'devices'] as const) {
  test(`a late ${view} answer after sign out is dropped`, async ({ page }) => {
    const held = gate();
    await mockApi(page, (key) => key === KEY, (path) => (path.endsWith(`/${view}`) ? { gate: held.shut } : undefined));
    await page.goto('/team');
    await page.getByLabel('Team key').fill(KEY);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await page.getByRole('button', { name: 'Sign out' }).click();
    await delivered(page, `/v1/team/${view}`, held.open);
    await expect(page.locator(view === 'devices' ? '#device-tiles .tile' : `#${view} tbody tr`)).toHaveCount(0);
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
  await page.getByLabel('To', { exact: true }).fill('2026-12-10');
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
  await page.getByRole('group', { name: 'Window' }).getByLabel('7 days').check();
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

test('the team page is never indexed or cached', async ({ request }) => {
  const headers = (await request.get('/team')).headers();
  expect(headers['x-robots-tag']).toBe('noindex, nofollow');
  expect(headers['cache-control']).toBe('no-store');
  expect(headers['content-security-policy']).toContain("script-src 'self';");
  expect(headers['content-security-policy']).not.toMatch(/unsafe|data:/);
  expect((await request.get('/data/kpi.json')).headers()['cache-control']).toBe('public, max-age=300, must-revalidate');
});

test('the team page fits a phone screen', async ({ page }, info) => {
  test.skip(info.project.name !== 'mobile', 'phone layout only');
  await mockApi(page);
  await signIn(page);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

// ---------- API docs ----------

test('the API docs link goes to the Mintlify site and never carries the team key', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  const docs = page.getByRole('link', { name: 'API docs' });
  await expect(docs).toBeVisible();
  await expect(docs).toHaveAttribute('href', 'https://bm-6f6fbf1e.mintlify.site/');
  await expect(docs).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(page.getByText('Mintlify account')).toHaveCount(0);
});

test('the retired API docs page and its files are gone', async ({ request }) => {
  for (const path of ['/team-api', '/team-api.html', '/team-api.js', '/vendor/swagger-ui/swagger-ui-bundle.js']) {
    expect((await request.get(path)).status(), path).toBe(404);
  }
});

test('a refresh keeps the chosen window and the scan filters, and never puts the key in the history', async ({ page }) => {
  const seen = await mockApi(page);
  await signIn(page);
  await page.getByRole('group', { name: 'Window' }).getByLabel('7 days').check();
  await page.getByLabel('Rows').fill('25');
  await page.getByLabel('App version').fill('1.2.3');
  await page.locator('#scan-filters').getByRole('button').first().click();
  await expect.poll(() => seen.at(-1)!.url).toContain('limit=25');
  seen.length = 0;
  await page.reload();
  await expect(page.getByRole('status')).toHaveText(/^Updated /);
  await expect(page.getByRole('group', { name: 'Window' }).getByLabel('7 days')).toBeChecked();
  await expect(page.getByLabel('Rows')).toHaveValue('25');
  expect(seen.some((r) => r.url.includes('limit=25') && r.url.includes('app=1.2.3'))).toBe(true);
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain(KEY);
});

// ---------- photos visitors sent (#494) ----------

const PHOTO_IDS = ['a'.repeat(32), 'b'.repeat(32)];
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
type Stored = { id: string; received: string; delete_on: string; title: string | null; reason: string | null };

/** The owner's API: two stored photos that can be shown, sorted and deleted. */
async function mockOwner(page: Page, answer: (path: string) => Answer | undefined = () => undefined) {
  const stored: Stored[] = [
    { id: PHOTO_IDS[0], received: '2026-12-31', delete_on: '2027-03-31', title: '<b>Sunflowers</b>', reason: null },
    { id: PHOTO_IDS[1], received: '2027-01-02', delete_on: '2027-04-02', title: null, reason: null },
  ];
  await mockApi(page, undefined, answer);
  const asked: { method: string; path: string; key?: string; body: string | null }[] = [];
  await page.route(`${API}/v1/team/photos**`, handle);
  await page.route(`${API}/v1/team/photos/**`, handle);
  async function handle(route: Route) {
    const request = route.request();
    const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Team-Key' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    const url = new URL(request.url());
    asked.push({ method: request.method(), path: url.pathname + url.search, key: request.headers()['x-team-key'], body: request.postData() });
    const custom = answer(url.pathname);
    if (custom?.gate) await custom.gate;
    if (custom?.status) return route.fulfill({ status: custom.status, headers: cors, json: custom.json ?? {} });
    const [, , , , id, action] = url.pathname.split('/');
    if (!id) {
      const show = url.searchParams.get('show');
      const skip = Number(url.searchParams.get('skip'));
      const reasons = Object.fromEntries(['blurry', 'dark'].map((reason) => [reason, stored.filter((photo) => photo.reason === reason).length]));
      const photos = stored.filter((photo) => show === 'all' || (photo.reason ?? 'to_sort') === show);
      return route.fulfill({ status: 200, headers: cors, json: { total: stored.length, to_sort: stored.filter((photo) => !photo.reason).length, reasons, matching: photos.length, photos: photos.slice(skip, skip + 12) } });
    }
    const at = stored.findIndex((photo) => photo.id === id);
    if (at < 0) return route.fulfill({ status: 404, headers: cors, json: { detail: 'This photo is already deleted.' } });
    if (action === 'image') return route.fulfill({ status: 200, headers: cors, contentType: 'image/png', body: PNG });
    if (action === 'delete') stored.splice(at, 1);
    else stored[at].reason = new URLSearchParams(request.postData() ?? '').get('reason');
    return route.fulfill({ status: 200, headers: cors, json: {} });
  }
  return { asked, stored };
}

const photoCards = (page: Page) => page.locator('#photos > li');

async function saveReason(page: Page, reason: string) {
  await photoCards(page).first().getByLabel('Why it failed').selectOption(reason);
  await photoCards(page).first().getByRole('button', { name: 'Save reason' }).click();
}

test("a team member's key does not show the photo review, and the rest works", async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await expect(page.locator('#photo-review')).toBeHidden();
  await expect(page.locator('#scans tbody tr')).toHaveCount(2);
});

test('a server without the review yet hides it too', async ({ page }) => {
  await mockApi(page, undefined, (path) => (path === '/v1/team/photos' ? { status: 404, json: { detail: 'Not Found' } } : undefined));
  await signIn(page);
  await expect(page.locator('#photo-review')).toBeHidden();
});

test("the owner's key shows each photo with its name as text and its dates", async ({ page }) => {
  const errors = watchErrors(page);
  const { asked } = await mockOwner(page);
  await signIn(page);
  await expect(page.locator('#photo-count')).toHaveText('2 stored, 2 to sort.');
  await expect(photoCards(page)).toHaveCount(2);
  await expect(photoCards(page).first()).toContainText('<b>Sunflowers</b>');
  await expect(photoCards(page).first()).toContainText('Sent 31 Dec 2026. Deleted on 31 Mar 2027.');
  await expect(photoCards(page).nth(1)).toContainText('Name not known');
  await expect(photoCards(page).first().locator('img')).toHaveAttribute('src', /^blob:/);
  // The key goes in the header only, and nothing about the photos is kept in the browser.
  expect(asked.every((request) => request.key === KEY && !request.path.includes(KEY))).toBe(true);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 1]);
  expect(errors).toEqual([]);
});

test('giving a reason moves the photo out of the photos to sort', async ({ page }) => {
  const { asked, stored } = await mockOwner(page);
  await signIn(page);
  await saveReason(page, 'Blurry');
  await expect(photoCards(page)).toHaveCount(1);
  await expect(page.locator('#photo-count')).toHaveText('2 stored, 1 to sort.');
  expect(stored[0].reason).toBe('blurry');
  const sent = asked.find((request) => request.method === 'POST');
  expect([sent?.path, sent?.body]).toEqual([`/v1/team/photos/${PHOTO_IDS[0]}/reason`, 'reason=blurry']);
  await page.locator('#photo-show').selectOption('blurry');
  await expect(photoCards(page).first()).toContainText('<b>Sunflowers</b>');
  await expect(photoCards(page).first().getByLabel('Why it failed')).toHaveValue('blurry');
  await expect(page.locator('#photo-show option[value="blurry"]')).toHaveText('Blurry (1)');
});

test('a photo is deleted only after a second press', async ({ page }) => {
  const { stored } = await mockOwner(page);
  await signIn(page);
  await photoCards(page).first().getByRole('button', { name: 'Delete photo' }).click();
  expect(stored).toHaveLength(2);
  await photoCards(page).first().getByRole('button', { name: 'Delete for good?' }).click();
  await expect(photoCards(page)).toHaveCount(1);
  expect(stored.map((photo) => photo.id)).toEqual([PHOTO_IDS[1]]);
});

test('leaving the delete button takes the question back', async ({ page }) => {
  await mockOwner(page);
  await signIn(page);
  const remove = photoCards(page).first().getByRole('button', { name: /Delete/ });
  await remove.click();
  await remove.focus();
  await page.locator('#photo-show').focus();
  await expect(remove).toHaveText('Delete photo');
});

test('a photo its sender deleted meanwhile just goes from the list', async ({ page }) => {
  const { stored } = await mockOwner(page);
  await signIn(page);
  await expect(photoCards(page)).toHaveCount(2);
  stored.shift();
  await saveReason(page, 'Glare');
  await expect(photoCards(page)).toHaveCount(1);
  await expect(page.getByRole('alert')).toHaveText('');
});

test('a photo gone before its picture loads says so', async ({ page }) => {
  await mockOwner(page, (path) => (path.endsWith(`${PHOTO_IDS[0]}/image`) ? { status: 404 } : undefined));
  await signIn(page);
  await expect(photoCards(page).first().locator('img')).toHaveAttribute('alt', 'This photo is already deleted.');
});

test('a failed change says so and can be tried again', async ({ page }) => {
  await mockOwner(page, (path) => (path.endsWith('/reason') ? { status: 503 } : undefined));
  await signIn(page);
  const select = photoCards(page).first().getByLabel('Why it failed');
  await saveReason(page, 'Too dark');
  await expect(page.getByRole('alert')).toHaveText('The API answered 503. Try again shortly.');
  await expect(select).toBeEnabled();
  await expect(photoCards(page).first().getByRole('button', { name: 'Save reason' })).toBeEnabled();
});

test('signing out removes the photos, also one that arrives late', async ({ page }) => {
  const held = gate();
  await mockOwner(page, (path) => (path.endsWith(`${PHOTO_IDS[1]}/image`) ? { gate: held.shut } : undefined));
  await page.goto('/team');
  await page.getByLabel('Team key').fill(KEY);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(photoCards(page).first().locator('img')).toHaveAttribute('src', /^blob:/);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await delivered(page, `/v1/team/photos/${PHOTO_IDS[1]}/image`, held.open);
  await expect(photoCards(page)).toHaveCount(0);
  await expect(page.locator('#photo-review')).toBeHidden();
  expect(await page.evaluate('pictures.size')).toBe(0);
});

test('choosing a reason saves nothing until Save reason is pressed', async ({ page }) => {
  const { asked } = await mockOwner(page);
  await signIn(page);
  const card = photoCards(page).first();
  await card.getByRole('button', { name: 'Save reason' }).click(); // nothing chosen yet
  await expect(card.getByLabel('Why it failed')).toBeFocused();
  await card.getByLabel('Why it failed').selectOption('Blurry');
  await expect(photoCards(page)).toHaveCount(2);
  expect(asked.filter((request) => request.method === 'POST')).toHaveLength(0);
});

test('more than 12 photos are shown a page at a time', async ({ page }) => {
  const { stored } = await mockOwner(page);
  for (let i = 0; i < 11; i += 1) stored.push({ ...stored[1], id: i.toString(16).repeat(32), title: `Photo ${i}` });
  await signIn(page);
  await expect(page.locator('#photo-range')).toHaveText('1–12 of 13');
  await expect(page.getByRole('button', { name: 'Previous' })).toBeDisabled();
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.locator('#photo-range')).toHaveText('13–13 of 13');
  await expect(page.getByRole('button', { name: 'Next' })).toBeDisabled();
  // Sorting the last one on a page goes back to the page before.
  await saveReason(page, 'Blurry');
  await expect(photoCards(page)).toHaveCount(12);
  await expect(page.locator('#photo-pages')).toBeHidden();
});

test('a page of photos that fails to load can be asked for again', async ({ page }) => {
  let down = false;
  const { stored } = await mockOwner(page, (path) => (down && path === '/v1/team/photos' ? { status: 503 } : undefined));
  for (let i = 0; i < 25; i += 1) stored.push({ ...stored[1], id: (i + 16).toString(16).padStart(32, '0') });
  await signIn(page);
  await expect(page.locator('#photo-range')).toHaveText('1–12 of 27');
  down = true;
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.getByRole('alert')).toHaveText('The API answered 503. Try again shortly.');
  down = false;
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.locator('#photo-range')).toHaveText('13–24 of 27');
});
