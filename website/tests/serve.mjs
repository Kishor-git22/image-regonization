// A tiny static server for the Playwright tests: serves website/ with the same headers Vercel
// adds from vercel.json, so the tests run under the real Content-Security-Policy.
// Test-only; production is Vercel. Paths are resolved inside website/ and never outside it.
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('..', import.meta.url)));
const config = JSON.parse(await readFile(join(root, 'vercel.json'), 'utf8'));
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.apk': 'application/octet-stream', '.ipa': 'application/octet-stream', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
const port = Number(process.env.PORT || 4173);

function headersFor(path) {
  const headers = {};
  for (const rule of config.headers) {
    const pattern = new RegExp(`^${rule.source.replace('(.*)', '.*')}$`);
    if (pattern.test(path)) for (const { key, value } of rule.headers) headers[key] = value;
  }
  return headers;
}

createServer(async (request, response) => {
  const path = new URL(request.url, 'http://localhost').pathname;
  // The Vercel build always writes glitchtip.json ({} with no DSN, #387); serve that when it isn't on disk.
  if (path === '/glitchtip.json' && !existsSync(join(root, 'glitchtip.json'))) {
    response.writeHead(200, { 'Content-Type': types['.json'], ...headersFor(path) }).end('{}\n');
    return;
  }
  // Like Vercel's cleanUrls: /scan serves scan.html.
  const clean = path === '/' ? 'index.html' : extname(path) ? path : `${path}.html`;
  const file = normalize(join(root, clean));
  const type = types[extname(file)];
  if (!file.startsWith(root) || file.includes('node_modules') || file.includes('tests') || !type) {
    response.writeHead(404).end();
    return;
  }
  try {
    const body = await readFile(file);
    response.writeHead(200, { 'Content-Type': type, ...headersFor(path) }).end(body);
  } catch {
    response.writeHead(404).end();
  }
}).listen(port, '127.0.0.1');
