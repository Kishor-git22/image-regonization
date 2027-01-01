// The local preview's live numbers: only with LIVE set, and never in the page tests.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const SERVER = fileURLToPath(new URL('./serve.mjs', import.meta.url));

/** Starts the preview on `port` and waits until it answers. */
async function preview(t, port, env) {
  const { LIVE: _, ...rest } = process.env;
  const child = spawn(process.execPath, [SERVER], { env: { ...rest, PORT: String(port), ...env }, stdio: 'ignore' });
  t.after(() => child.kill());
  const at = `http://127.0.0.1:${port}`;
  for (let tries = 0; tries < 100; tries += 1) {
    if (await fetch(at).then((r) => r.ok, () => false)) return at;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error('the preview did not start');
}

test('with LIVE the preview asks for the totals itself, and passes nothing of the request on', async (t) => {
  let status = 200;
  let asked;
  let cut = false;
  const api = createServer((request, response) => {
    asked = request.headers;
    if (cut) {
      response.writeHead(200, { 'Content-Length': 100 }).write('{');
      setTimeout(() => response.destroy(), 50);
      return;
    }
    response.writeHead(status).end('{"scans":7}');
  });
  await new Promise((resolve) => api.listen(0, '127.0.0.1', resolve));
  t.after(() => api.close());
  const at = await preview(t, 4191, { LIVE: `http://127.0.0.1:${api.address().port}/live` });
  assert.match(await (await fetch(`${at}/live.js`)).text(), /const LIVE_API = '\/live';/);
  const answer = await fetch(`${at}/live`, { headers: { 'X-Team-Key': 'private' } });
  assert.deepEqual(await answer.json(), { scans: 7 });
  assert.equal(asked['x-team-key'], undefined);
  status = 503;
  assert.equal((await fetch(`${at}/live`)).status, 503);
  cut = true;
  assert.equal((await fetch(`${at}/live`)).status, 502);
  assert.equal((await fetch(at)).status, 200); // the preview is still up
  api.closeAllConnections();
  await new Promise((resolve) => api.close(resolve));
  assert.equal((await fetch(`${at}/live`)).status, 502);
});

for (const [i, LIVE] of [undefined, '0', 'false', 'https://example.com/live'].entries())
  test(`with LIVE ${LIVE} the page is served as it is, and there is no /live`, async (t) => {
    const at = await preview(t, 4192 + i, LIVE === undefined ? {} : { LIVE });
    assert.match(await (await fetch(`${at}/live.js`)).text(), /const LIVE_API = 'https:/);
    assert.equal((await fetch(`${at}/live`)).status, 404);
  });

test('like Vercel, a wrong address gets 404.html with the same security headers', async (t) => {
  const at = await preview(t, 4197, {});
  for (const path of ['/no-such-page', '/no-such.png', '/tests/serve.mjs', '/..%2f..%2fREADME.md']) {
    const answer = await fetch(at + path);
    assert.equal(answer.status, 404, path);
    assert.match(await answer.text(), /This wall is empty/);
    assert.match(answer.headers.get('content-security-policy'), /default-src 'none'/);
  }
  const font = await fetch(`${at}/fonts/figtree-latin-v1.woff2`);
  assert.equal(font.headers.get('content-type'), 'font/woff2');
  assert.match(font.headers.get('cache-control'), /immutable/);
});

test('like Vercel, the old scanner address leads to Downloads with a temporary redirect', async (t) => {
  const at = await preview(t, 4198, {});
  for (const path of ['/scan', '/scan.html', '/scan?from=home']) {
    const answer = await fetch(at + path, { redirect: 'manual' });
    assert.deepEqual([answer.status, answer.headers.get('location')], [307, '/#download'], path);
  }
});
