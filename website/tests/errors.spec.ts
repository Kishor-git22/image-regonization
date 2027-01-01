// Error reporting to GlitchTip (#387): off without a DSN; when on, only allowlisted, redacted fields are
// sent, never the team key, API key, query string, cookies or IP addresses; repeats and a daily cap.
import { expect, test, type Page, type Request } from '@playwright/test';
import { mockLive } from './live';
import { recordCoverage } from './record-coverage';

recordCoverage('/errors.js');

const SAMPLE = ['abcdef01', '23456789'].join('').repeat(2); // made up, built at runtime
const TEAM_KEY = ['team', 'secret', 'value', 'x'.repeat(30)].join('-');
const PAGES = ['/', '/scan', '/dashboard', '/models', '/team'];

async function glitchtip(page: Page, config: object | null) {
  const sent: Request[] = [];
  await mockLive(page);
  await page.route(/^https:\/\/(images\.metmuseum\.org|kishor-git22\.github\.io)\//, (route) => route.fulfill({ status: 204 }));
  await page.route('**/glitchtip.json', (route) =>
    config ? route.fulfill({ json: config, headers: { 'Cache-Control': 'no-store' } }) : route.fulfill({ status: 404 }),
  );
  await page.route('https://app.glitchtip.com/**', (route) => {
    sent.push(route.request());
    return route.fulfill({ status: 200, json: {}, headers: { 'Access-Control-Allow-Origin': '*' } });
  });
  return sent;
}

async function crash(page: Page, message: string) {
  await page.evaluate((text) => {
    setTimeout(() => {
      throw new TypeError(text);
    });
  }, message);
}

for (const path of PAGES) {
  test(`${path} loads with error reporting off and on, with no CSP errors`, async ({ page }) => {
    for (const config of [null, { key: SAMPLE, project: '7' }]) {
      const problems: string[] = [];
      page.on('console', (message) => message.type() === 'error' && /Content Security Policy/i.test(message.text()) && problems.push(message.text()));
      await page.unrouteAll();
      await page.route(/^https:\/\/(images\.metmuseum\.org|kishor-git22\.github\.io)\//, (route) => route.fulfill({ status: 204 }));
      await glitchtip(page, config);
      await page.goto(path);
      await expect(page.locator('body')).toBeVisible();
      expect(problems).toEqual([]);
    }
  });
}

test('with no DSN, an error sends nothing', async ({ page }) => {
  const sent = await glitchtip(page, null);
  await page.goto('/');
  await crash(page, 'nothing should go');
  await page.waitForTimeout(300);
  expect(sent).toEqual([]);
});

test('an empty config sends nothing', async ({ page }) => {
  const sent = await glitchtip(page, {});
  await page.goto('/');
  await crash(page, 'nothing should go');
  await page.waitForTimeout(300);
  expect(sent).toEqual([]);
});

test('an error is sent with nothing secret: no team key, API key, query, cookie or IP', async ({ page, context }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await context.addCookies([{ name: 'session', value: TEAM_KEY, url: 'http://127.0.0.1:4173' }]);
  await page.goto(`/team?key=${TEAM_KEY}#${TEAM_KEY}`);
  await page.evaluate((key) => localStorage.setItem('artlens-team-key', key), TEAM_KEY);
  await crash(page, `GET https://u:pw@h.io/x?api_key=${TEAM_KEY} from 203.0.113.9 failed`);
  await expect.poll(() => sent.length).toBe(1);

  const request = sent[0];
  expect(request.url()).toBe(`https://app.glitchtip.com/api/7/envelope/?sentry_version=7&sentry_key=${SAMPLE}`);
  const headers = await request.allHeaders();
  expect(headers.cookie).toBeUndefined();
  expect(headers.referer).toBeUndefined();
  expect(Object.keys(headers).some((name) => /x-(api|team)-key|authorization/i.test(name))).toBe(false);

  const body = request.postData() || '';
  for (const secret of [TEAM_KEY, 'pw', '203.0.113.9', 'api_key']) expect(body).not.toContain(secret);
  const event = JSON.parse(body.split('\n')[2]);
  expect(Object.keys(event).sort()).toEqual(['environment', 'event_id', 'exception', 'fingerprint', 'level', 'platform', 'request', 'timestamp']);
  for (const secret of [TEAM_KEY, 'pw', '203.0.113.9']) expect(event.fingerprint.join()).not.toContain(secret);
  expect(event.request).toEqual({ url: '/team' });
  const value = event.exception.values[0];
  expect(value.type).toBe('TypeError');
  expect(value.value).toBe('GET [redacted]h.io/x[redacted] from [redacted] failed');
  for (const frame of value.stacktrace.frames) expect(Object.keys(frame).sort()).toEqual(['colno', 'filename', 'function', 'lineno']);
});

test('an unhandled promise rejection is sent', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await page.goto('/');
  await page.evaluate(() => {
    Promise.reject(new RangeError('rejected'));
  });
  await expect.poll(() => sent.length).toBe(1);
  expect(JSON.parse((sent[0].postData() || '').split('\n')[2]).exception.values[0].type).toBe('RangeError');
});

test('the same error is sent once, and at most 3 different errors per page load', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await page.goto('/');
  for (let n = 0; n < 3; n += 1) await crash(page, 'same');
  await page.waitForTimeout(300);
  expect(sent.length).toBe(1);
  for (let n = 0; n < 10; n += 1) await crash(page, `different ${n}`);
  await page.waitForTimeout(500);
  expect(sent.length).toBe(3);
});

test('the daily cap of 10 holds across page loads', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await page.goto('/');
  await page.evaluate(() => localStorage.setItem('artlens-error-reports', JSON.stringify({ day: Date.now() - 1000, sent: 9, last: {} })));
  await crash(page, 'tenth');
  await crash(page, 'eleventh');
  await page.waitForTimeout(400);
  expect(sent.length).toBe(1);
});

for (const [name, state] of [
  ['no last field', '{"day":NOW,"sent":0}'],
  ['sent as text', '{"day":NOW,"sent":"x","last":{}}'],
  ['a day in the future', '{"day":FUTURE,"sent":10,"last":{}}'],
  ['not JSON', '{oops'],
]) {
  test(`changed counts (${name}) start a fresh day and never loop`, async ({ page }) => {
    const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto('/');
    await page.evaluate((text) => {
      const now = Date.now();
      localStorage.setItem('artlens-error-reports', text.replace('NOW', String(now)).replace('FUTURE', String(now + 1e9)));
    }, state);
    for (let n = 0; n < 5; n += 1) await crash(page, `e${n}`);
    await page.waitForTimeout(500);
    expect(sent.length).toBe(3);
    expect(errors.length).toBe(5);
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('artlens-error-reports') || '{}'));
    expect(saved.sent).toBe(3);
  });
}

test('a broken reporter never reports itself in a loop', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    Object.defineProperty(crypto, 'getRandomValues', { value: () => { throw new Error('no random'); } });
  });
  await page.goto('/');
  await crash(page, 'one');
  await page.waitForTimeout(500);
  expect(sent).toEqual([]);
  expect(errors).toEqual(['one']);
});

for (const [name, config] of [
  ['short key', { key: 'short', project: '7' }],
  ['path in project', { key: SAMPLE, project: 'x/../1' }],
  ['query in key', { key: `${SAMPLE}&x=1`, project: '7' }],
] as const) {
  test(`a malformed config turns reporting off: ${name}`, async ({ page }) => {
    const sent = await glitchtip(page, config);
    await page.goto('/');
    await crash(page, 'nothing should go');
    await page.waitForTimeout(300);
    expect(sent).toEqual([]);
  });
}

test('stack lines from Chrome, Firefox and Safari become path-only frames', async ({ page }) => {
  await glitchtip(page, null);
  await page.goto('/');
  const frames = await page.evaluate(() =>
    (window as unknown as { ArtLensErrors: { frames: (stack: string) => unknown[] } }).ArtLensErrors.frames(
      [
        'TypeError: boom',
        '    at load (https://site.example/app.js?v=1:12:5)',
        '    at https://site.example/scan.js:3:9',
        '    at async run (https://site.example/team.js:40:2)',
        'render@https://site.example/dashboard.js#x:7:11',
        'global code@https://site.example/index.html:1:1',
        '    at blob:https://site.example/9f0e:1:1',
        `    at long (https://site.example/${'a'.repeat(2000)}.js:1:1)`,
      ].join('\n'),
    ),
  );
  expect(frames).toEqual([
    { function: 'global code', filename: '/index.html', lineno: 1, colno: 1 },
    { function: 'render', filename: '/dashboard.js', lineno: 7, colno: 11 },
    { function: 'async run', filename: '/team.js', lineno: 40, colno: 2 },
    { function: '?', filename: '/scan.js', lineno: 3, colno: 9 },
    { function: 'load', filename: '/app.js', lineno: 12, colno: 5 },
  ]);
});

test('emails, short keys and JWTs in messages are redacted', async ({ page }) => {
  await glitchtip(page, null);
  await page.goto('/');
  const jwt = ['eyJhbGciOiJIUzI1NiJ9', 'eyJzdWIiOiIxIn0', 'c2lnbmF0dXJlLXZhbHVl'].join('.');
  const out = await page.evaluate(
    (text) => (window as unknown as { ArtLensErrors: { redact: (t: string) => string } }).ArtLensErrors.redact(text),
    `user a.b@example.com key ${SAMPLE.slice(0, 22)} jwt ${jwt} fetch https://api.example/v1/team?x_team_key=z failed`,
  );
  for (const secret of ['a.b@example.com', SAMPLE.slice(0, 22), jwt, 'x_team_key']) expect(out).not.toContain(secret);
  expect(out).toContain('failed');
});

test('addresses in messages are redacted, and the words and times around them stay', async ({ page }) => {
  await glitchtip(page, null);
  await page.goto('/');
  const out = await page.evaluate(
    (texts) => texts.map((window as unknown as { ArtLensErrors: { redact: (t: string) => string } }).ArtLensErrors.redact),
    ['2001:db8::1 failed', 'from 2001:db8::1 to fe80::2, ok', '(::1)', 'at 192.0.2.7 now', 'std::vector stays', `key=${SAMPLE.slice(0, 22)}!`],
  );
  expect(out).toEqual(['[redacted] failed', 'from [redacted] to [redacted], ok', '([redacted])', 'at [redacted] now', 'std::vector stays', '[redacted]!']);
});

test('repeats of one error share a fingerprint so GlitchTip groups them; other errors differ', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await page.goto('/');
  await crash(page, 'first');
  await crash(page, 'second');
  await expect.poll(() => sent.length).toBe(2);
  await page.evaluate(() => localStorage.removeItem('artlens-error-reports'));
  await page.reload();
  await crash(page, 'first');
  await expect.poll(() => sent.length).toBe(3);
  const prints = sent.map((request) => JSON.parse((request.postData() || '').split('\n')[2]).fingerprint);
  expect(prints[0]).toHaveLength(1);
  expect(prints[2]).toEqual(prints[0]);
  expect(prints[1]).not.toEqual(prints[0]);
});

test('the counts survive a reload', async ({ page }) => {
  const sent = await glitchtip(page, { key: SAMPLE, project: '7' });
  await page.goto('/');
  await crash(page, 'once');
  await expect.poll(() => sent.length).toBe(1);
  await page.reload();
  await crash(page, 'once');
  await page.waitForTimeout(300);
  expect(sent.length).toBe(1);
});
