// A tiny static server for the Playwright tests: serves website/ with the same headers Vercel
// adds from vercel.json, so the tests run under the real Content-Security-Policy.
// The API lets only the real website read its public /live totals. To see them in a local preview, start with
//     LIVE=1 PORT=4180 node tests/serve.mjs
// and this server asks for them itself. Any other value but a local address (for its own test) leaves
// this off, and the page tests clear LIVE, so they never reach the real API.
// Test-only; production is Vercel. Paths are resolved inside website/ and never outside it.
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('..', import.meta.url)));
const config = JSON.parse(await readFile(join(root, 'vercel.json'), 'utf8'));
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.apk': 'application/octet-stream', '.png': 'image/png', '.woff2': 'font/woff2' };
const port = Number(process.env.PORT || 4173);
const LIVE_API = /(?<=const LIVE_API = ')https:[^']+(?=';)/;
const live = process.env.LIVE === '1' ? LIVE_API.exec(await readFile(join(root, 'live.js'), 'utf8'))[0] : /^http:\/\/127\.0\.0\.1:\d+\//.test(process.env.LIVE || '') ? process.env.LIVE : '';

/** Today's public totals, fetched here: nothing from the visitor's request is passed on. */
async function relayLive(response) {
  try {
    const answer = await fetch(live, { signal: AbortSignal.timeout(9000) });
    const body = await answer.text(); // before the headers: a reply cut short must still give a 502
    response.writeHead(answer.status, { 'Content-Type': types['.json'], 'Cache-Control': 'no-store' }).end(body);
  } catch {
    response.writeHead(502).end();
  }
}

function headersFor(path) {
  const headers = {};
  for (const rule of config.headers) {
    const pattern = new RegExp(`^${rule.source.replace('(.*)', '.*')}$`);
    if (pattern.test(path)) for (const { key, value } of rule.headers) headers[key] = value;
  }
  return headers;
}

/** Like Vercel: an address that does not exist gets 404.html. */
async function notFound(response, path) {
  response.writeHead(404, { 'Content-Type': types['.html'], ...headersFor(path) }).end(await readFile(join(root, '404.html')));
}

createServer(async (request, response) => {
  const path = new URL(request.url, 'http://localhost').pathname;
  const moved = config.redirects.find((rule) => rule.source === path);
  if (moved) return response.writeHead(moved.statusCode, { Location: moved.destination, ...headersFor(path) }).end();
  if (live && path === '/live') return relayLive(response);
  // The Vercel build always writes glitchtip.json ({} with no DSN, #387); serve that when it isn't on disk.
  if (path === '/glitchtip.json' && !existsSync(join(root, 'glitchtip.json'))) {
    response.writeHead(200, { 'Content-Type': types['.json'], ...headersFor(path) }).end('{}\n');
    return;
  }
  // Like Vercel's cleanUrls: /team serves team.html.
  const clean = path === '/' ? 'index.html' : extname(path) ? path : `${path}.html`;
  const file = normalize(join(root, clean));
  const type = types[extname(file)];
  if (!file.startsWith(root) || file.includes('node_modules') || file.includes('tests') || !type) return notFound(response, path);
  try {
    let body = await readFile(file);
    if (live && path === '/live.js') body = body.toString().replace(LIVE_API, '/live');
    response.writeHead(200, { 'Content-Type': type, ...headersFor(path) }).end(body);
  } catch {
    await notFound(response, path);
  }
}).listen(port, '127.0.0.1');
