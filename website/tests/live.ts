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

/** Better Stack's public status page: checked since 10 December, up 81.6% of that time (#374). */
export function uptimeAnswer(api: Record<string, unknown> = {}) {
  const status_history = ['2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11'].map((day) => ({ day, status: day < '2026-12-10' ? 'not_monitored' : 'downtime', downtime_duration: day < '2026-12-10' ? 0 : 21600 }));
  const attributes = { public_name: 'ArtLens API', availability: 0.816234, status: 'operational', status_not_updated_since: null, status_history, ...api };
  return { data: { attributes: { aggregate_state: 'operational' } }, included: [{ type: 'status_page_section', attributes: {} }, { type: 'status_page_resource', attributes }] };
}

export const NOTHING_NEW = { checks: null, release: null, results: [] };

/** Answers the dashboard's /live calls, so no test reaches the real API. Returns a counter. */
export async function mockLive(page: Page, answer: () => { status?: number; body?: unknown } = () => ({})) {
  const calls = { count: 0 };
  // The dashboard also asks GitHub for releases the saved figures do not have yet: none here.
  await page.route('https://api.github.com/**', (route) => route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: [] }));
  await page.route('https://artlens.betteruptime.com/**', (route) => route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: uptimeAnswer() }));
  await page.route('**/updates', (route) => route.fulfill({ headers: { 'Access-Control-Allow-Origin': '*' }, json: NOTHING_NEW }));
  await page.route('**/live', (route) => {
    calls.count += 1;
    const { status = 200, body = LIVE } = answer();
    return route.fulfill({ status, headers: { 'Access-Control-Allow-Origin': '*' }, contentType: 'application/json', body: typeof body === 'string' ? body : JSON.stringify(body) });
  });
  return calls;
}
