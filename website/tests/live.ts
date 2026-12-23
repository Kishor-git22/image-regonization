import type { Page } from '@playwright/test';

export const LIVE = {
  since: '2026-12-22T00:00:00+00:00',
  updated_at: '2026-12-22T10:20:30+00:00',
  scans: 1234,
  errors: 3,
  match_rate: 0.825,
  p50_ms: 251,
  p95_ms: 903,
  min_scans: 20,
  model: { name: 'ArtLens-1', version: '0155c624dec8' },
};

/** Answers the dashboard's /live calls, so no test reaches the real API. Returns a counter. */
export async function mockLive(page: Page, answer: () => { status?: number; body?: unknown } = () => ({})) {
  const calls = { count: 0 };
  // The dashboard also asks GitHub for releases the saved figures do not have yet: none here.
  await page.route('https://api.github.com/**', (route) => route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: [] }));
  await page.route('**/live', (route) => {
    calls.count += 1;
    const { status = 200, body = LIVE } = answer();
    return route.fulfill({ status, headers: { 'Access-Control-Allow-Origin': '*' }, contentType: 'application/json', body: typeof body === 'string' ? body : JSON.stringify(body) });
  });
  return calls;
}
