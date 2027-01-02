// The Worker in front of api.artlens.dev (#711), against two local stand-ins for our own server and
// InstaBox. Nothing leaves this machine. Run: node --test infra/tests/fallback.test.mjs
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { after, before, beforeEach, mock, test } from 'node:test';

const SECRET = 'ab'.repeat(32);
const OWN = 'https://api.artlens.dev';
const env = { API_HOST: 'api.artlens.dev', INSTABOX_HOST: 'instabox.example', FORWARD_SECRET: SECRET };
const realFetch = globalThis.fetch;
const servers = {};
const { default: worker } = await import('../worker/fallback.js');
let day = 0;

/** A stand-in that notes each request and answers with `reply(request, response)`. */
async function start(name) {
  const stand = { seen: [], reply: null, server: null };
  stand.server = createServer(async (request, response) => {
    const parts = [];
    try {
      for await (const part of request) parts.push(part);
    } catch {
      return; // the caller went away
    }
    stand.seen.push({ method: request.method, url: request.url, headers: request.headers, body: Buffer.concat(parts) });
    stand.reply(request, response);
  });
  await new Promise((resolve) => stand.server.listen(0, '127.0.0.1', resolve));
  stand.at = `http://127.0.0.1:${stand.server.address().port}`;
  servers[name] = stand;
}

const answer = (status, body, headers = {}) => (_, response) => {
  response.writeHead(status, { 'Content-Type': 'application/json', ...headers });
  response.end(typeof body === 'string' ? body : JSON.stringify(body));
};
const hangs = () => {};
const hangsUp = (request) => request.socket.destroy();
const cloudflare = (status) => answer(status, '<html>error code: 1033</html>', { 'Content-Type': 'text/html' });

before(async () => {
  await start('own');
  await start('instabox');
  // The Worker's addresses lead to the stand-ins; any other is a mistake.
  globalThis.fetch = (url, init) => {
    const { origin, pathname, search } = new URL(url);
    const to = { [OWN]: servers.own, 'https://instabox.example': servers.instabox }[origin];
    assert.ok(to, `asked ${origin}`);
    return realFetch(`${to.at}${pathname}${search}`, init);
  };
});
after(() => {
  globalThis.fetch = realFetch;
  for (const { server } of Object.values(servers)) {
    server.closeAllConnections();
    server.close();
  }
});
beforeEach(async () => {
  clock(['Date']);
  servers.own.reply = answer(200, { from: 'own' });
  servers.instabox.reply = answer(200, { from: 'instabox' });
  await send('/status'); // on a new day: our server is known to be up
  for (const stand of Object.values(servers)) stand.seen = [];
});

/** The test moves these clocks by hand. */
function clock(apis) {
  mock.timers.reset();
  mock.timers.enable({ apis, now: (day += 1) * 86_400_000 });
}

const send = (path, init = {}, settings = env) =>
  worker.fetch(new Request(`${OWN}${path}`, { ...init, headers: { 'CF-Connecting-IP': '203.0.113.7', ...init.headers } }), settings);
const scan = (body = 'photo', headers = {}) => send('/v1/scan', { method: 'POST', body, headers });
const from = async (response) => (await response.json()).from;
const seen = (name) => servers[name].seen.length;

test('our own server answers, and InstaBox is not woken', async () => {
  assert.equal(await from(await send('/v1/galleries?a=1&b=%20c', { headers: { 'X-API-Key': 'key' } })), 'own');
  const [request] = servers.own.seen;
  assert.equal(request.url, '/v1/galleries?a=1&b=%20c');
  assert.equal(request.headers['x-api-key'], 'key');
  assert.equal(request.headers['x-artlens-hop'], undefined);
  assert.equal(seen('instabox'), 0);
});

test('an answer of the API goes through untouched, an error too', async () => {
  for (const status of [301, 400, 401, 403, 404, 409, 413, 415, 422, 429, 500, 503]) {
    servers.own.reply = answer(status, { detail: `own ${status}` }, { 'Retry-After': '10', Location: 'https://elsewhere.example/' });
    const response = await scan();
    assert.equal(response.status, status);
    assert.equal(response.headers.get('Retry-After'), '10');
    assert.deepEqual(await response.json(), { detail: `own ${status}` });
  }
  assert.equal(seen('instabox'), 0);
});

for (const [what, reply] of [
  ['the tunnel is down', cloudflare(530)],
  ['Caddy does not run', cloudflare(502)],
  ['the connection breaks', cloudflare(520)],
  ['Cloudflare has no certificate', cloudflare(527)],
  ['the server hangs up', hangsUp],
]) {
  test(`${what}: InstaBox gets the whole scan, then our server is left alone for a while`, async () => {
    servers.own.reply = reply;
    const photo = randomBytes(8 * 1024 * 1024);
    assert.equal(await from(await scan(photo, { 'X-API-Key': 'key' })), 'instabox');
    const [request] = servers.instabox.seen;
    assert.ok(request.body.equals(photo));
    assert.equal(request.headers['x-api-key'], 'key');
    assert.equal(request.headers['x-artlens-hop'], '1');
    assert.equal(seen('own'), 1);

    assert.equal(await from(await send('/v1/galleries')), 'instabox');
    assert.equal(seen('own'), 1);

    // Back again: found out by itself, and remembered.
    servers.own.reply = answer(200, { from: 'own' });
    mock.timers.tick(30_001);
    assert.equal(await from(await send('/status')), 'own');
    assert.equal(await from(await send('/status')), 'own');
    assert.equal(seen('own'), 3);
  });
}

test('one slow read goes to InstaBox alone; after two in a row our server is left alone, and one request tries it again', { timeout: 20_000 }, async () => {
  clock(['Date', 'setTimeout']);
  servers.own.reply = hangs;
  const turn = () => new Promise((resolve) => setImmediate(resolve));
  /** Sends a scan that our server leaves unanswered until the time is up. */
  const slowScan = async () => {
    const wanted = seen('own') + 1;
    const slow = scan();
    while (seen('own') < wanted) await turn();
    mock.timers.tick(14_999);
    await turn();
    const before = seen('instabox');
    return { end: () => mock.timers.tick(1), slow, before };
  };
  const first = await slowScan();
  assert.equal(first.before, 0);
  first.end();
  assert.equal(await from(await first.slow), 'instabox');

  // Everything else still goes to our server, and a sign-up is saved.
  servers.own.reply = answer(200, { from: 'own' });
  assert.equal(await from(await send('/v1/register', { method: 'POST' })), 'own');
  assert.equal(await from(await send('/status')), 'own');

  // The answer in between counts: again two in a row are needed.
  servers.own.reply = hangs;
  for (const asked of [4, 5]) {
    const { end, slow } = await slowScan();
    end();
    assert.equal(await from(await slow), 'instabox');
    assert.equal(seen('own'), asked);
  }
  assert.equal(await from(await scan()), 'instabox');
  assert.equal(seen('own'), 5);

  mock.timers.tick(30_001);
  const probe = await slowScan();
  assert.equal(await from(await scan()), 'instabox');
  assert.equal(seen('own'), 6);
  probe.end();
  assert.equal(await from(await probe.slow), 'instabox');
  assert.equal(await from(await scan()), 'instabox');
  assert.equal(seen('own'), 6);

  // It was off, and the try after that is slow: once is enough, because nothing says that it is back.
  servers.own.reply = answer(200, { from: 'own' });
  mock.timers.tick(30_001);
  await send('/status');
  servers.own.reply = cloudflare(530);
  await scan();
  servers.own.reply = hangs;
  mock.timers.tick(30_001);
  const slowTry = await slowScan();
  slowTry.end();
  await slowTry.slow;
  const asked = seen('own');
  assert.equal(await from(await scan()), 'instabox');
  assert.equal(seen('own'), asked);
});

test('Cloudflare giving up waiting counts as one slow read, not as a server that is off', async () => {
  for (const status of [504, 524]) {
    servers.own.reply = cloudflare(status);
    assert.equal(await from(await scan()), 'instabox');
    servers.own.reply = answer(200, { from: 'own' });
    assert.equal(await from(await scan()), 'own');
  }
});

test('a slow answer within the time limit is waited for, and a long download is not cut off', async () => {
  servers.own.reply = (_, response) => {
    setTimeout(() => response.writeHead(200).write('{"from":'), 200);
    setTimeout(() => response.end('"own"}'), 400);
  };
  const response = await send('/v1/artworks/met:1/image');
  assert.equal(await from(response), 'own');
});

for (const [method, path] of [
  ['POST', '/v1/register'],
  ['POST', '/v1/events/7/artworks'],
  ['POST', '/v1/contributions'],
  ['POST', '/v1/contributions/delete'],
  ['POST', '/v1/scan/'],
  ['PUT', '/v1/scan'],
  ['DELETE', '/v1/anything'],
]) {
  test(`${method} ${path} is sent once and never to InstaBox`, async () => {
    const body = randomBytes(9 * 1024 * 1024);
    const write = () => send(path, { method, body, duplex: 'half' });
    assert.equal(await from(await write()), 'own');
    assert.ok(servers.own.seen[0].body.equals(body));

    servers.own.reply = hangsUp; // it may have been carried out
    const response = await write();
    assert.equal(response.status, 503);
    assert.equal(response.headers.get('Retry-After'), null); // or the app would send it again
    assert.match((await response.json()).detail, /may or may not have been saved\. Check before/);
    assert.equal(seen('own'), 2);
    assert.equal(seen('instabox'), 0);

    // A phone that went away in the middle of an upload doesn't send everybody else to InstaBox.
    servers.own.reply = answer(200, { from: 'own' });
    assert.equal(await from(await scan()), 'own');
  });
}

test('a write that may have been saved says so; one that never left says to try again later', async () => {
  const write = async (reply) => {
    servers.own.reply = reply;
    const response = await send('/v1/register', { method: 'POST' });
    assert.equal(response.status, 503);
    return [/may or may not/.test((await response.json()).detail), response.headers.get('Retry-After')];
  };
  for (const status of [502, 504, 520, 522, 524]) assert.deepEqual(await write(cloudflare(status)), [true, null], `${status}`);
  for (const status of [521, 523, 525, 526, 530]) assert.deepEqual(await write(cloudflare(status)), [false, '600'], `${status}`);
});

test('a write is refused at once while our server is known to be down', async () => {
  servers.own.reply = cloudflare(530);
  await scan();
  const response = await send('/v1/register', { method: 'POST' });
  assert.deepEqual([response.status, response.headers.get('Retry-After')], [503, '600']);
  assert.match((await response.json()).detail, /can't save this right now/);
  assert.equal(seen('own'), 1);
});

test("the Worker's own answers can be read by our websites, and by no other", async () => {
  servers.own.reply = cloudflare(530);
  const large = Buffer.alloc(9 * 1024 * 1024);
  for (const [origin, allowed] of [
    ['https://artlens.dev', 'https://artlens.dev'],
    ['https://image-regonization.vercel.app', 'https://image-regonization.vercel.app'],
    ['https://artlens.dev.evil.example', null],
    ['null', null],
    ['', null],
  ]) {
    for (const response of [await scan(large, { Origin: origin }), await send('/v1/register', { method: 'POST', headers: { Origin: origin } })]) {
      assert.ok([413, 503].includes(response.status));
      assert.equal(response.headers.get('Access-Control-Allow-Origin'), allowed);
      assert.equal(response.headers.get('Vary'), 'Origin');
    }
  }
  // The same list as the API's own.
  const example = await readFile(new URL('../../.env.example', import.meta.url), 'utf8');
  assert.match(example, /CORS_ORIGINS=https:\/\/artlens\.dev,https:\/\/image-regonization\.vercel\.app /);
});

test('a browser may still ask InstaBox what it allows', async () => {
  servers.own.reply = cloudflare(530);
  servers.instabox.reply = (_, response) => response.writeHead(204, { 'Access-Control-Allow-Origin': 'https://artlens.dev' }).end();
  const response = await send('/v1/team/scans', { method: 'OPTIONS' });
  assert.equal(response.headers.get('Access-Control-Allow-Origin'), 'https://artlens.dev');
});

test('a scan over the limit is refused without asking anyone', async () => {
  const response = await scan(Buffer.alloc(8 * 1024 * 1024 + 64 * 1024 + 1));
  assert.equal(response.status, 413);
  assert.equal(seen('own') + seen('instabox'), 0);
  assert.equal(await from(await send('/v1/scan', { method: 'POST' })), 'own'); // no body at all: the API says what is wrong
});

test('both are off: a plain message and when to try again', async () => {
  servers.own.reply = cloudflare(530);
  for (const reply of [hangsUp, cloudflare(502), answer(503, '<h1>Sandbox is waking up</h1>', { 'Content-Type': 'text/html' }), (_, response) => response.writeHead(500).end()]) {
    servers.instabox.reply = reply;
    const response = await scan();
    assert.equal(response.status, 503);
    assert.equal(response.headers.get('Retry-After'), '60');
    assert.match((await response.json()).detail, /not available right now/);
  }
  // InstaBox's own API refusing is an answer.
  servers.instabox.reply = answer(503, { detail: 'the copy is too old' }, { 'Retry-After': '600' });
  assert.deepEqual(await (await scan()).json(), { detail: 'the copy is too old' });
});

test("InstaBox's own pages never pass as an answer of the API, whatever their status", async () => {
  servers.own.reply = cloudflare(530);
  const page = '<h1>Waking up</h1>';
  for (const reply of [
    answer(200, page, { 'Content-Type': 'text/html; charset=utf-8' }),
    answer(202, 'Waking up', { 'Content-Type': 'text/plain' }),
    answer(404, page, { 'Content-Type': 'text/html' }),
    answer(302, '', { 'Content-Type': 'text/html', Location: 'https://elsewhere.example/' }),
    (_, response) => response.writeHead(200).end(page),
  ]) {
    servers.instabox.reply = reply;
    for (const response of [await scan(), await send('/v1/galleries')]) {
      assert.equal(response.status, 503);
      assert.equal(response.headers.get('Retry-After'), '60');
      assert.match((await response.json()).detail, /not available right now/);
    }
  }
  servers.instabox.reply = answer(200, 'JPEG', { 'Content-Type': 'image/jpeg' });
  assert.equal(await (await send('/v1/artworks/met:1/image')).text(), 'JPEG');
  servers.instabox.reply = (_, response) => response.writeHead(304).end();
  assert.equal((await send('/v1/artworks/met:1/image')).status, 304);
  servers.instabox.reply = answer(404, { detail: 'Not Found' });
  assert.equal((await send('/v1/artworks/met:0')).status, 404);
});

test('each visitor keeps their own address on both ways, whatever they make up', async () => {
  const forged = { 'X-ArtLens-Visitor': '127.0.0.1', 'X-ArtLens-Hop': '1', 'X-ArtLens-Other': 'x' };
  const check = (name, visitor) => {
    const { headers } = servers[name].seen.at(-1);
    assert.equal(headers['x-artlens-visitor'], visitor);
    assert.equal(headers['x-artlens-forwarder'], SECRET);
    assert.equal(headers['x-artlens-other'], undefined);
    assert.equal(headers['x-artlens-hop'], name === 'own' ? undefined : '1');
  };
  const wrong = [undefined, '', '*', 'cd'.repeat(32), SECRET.slice(1), `${SECRET}0`, `${SECRET}, ${SECRET}`];
  for (const secret of wrong) {
    await scan('photo', { ...forged, ...(secret !== undefined && { 'X-ArtLens-Forwarder': secret }) });
    check('own', '203.0.113.7');
  }
  await scan('photo', { 'CF-Connecting-IP': '2001:db8::1' });
  check('own', '2001:db8::1');

  // InstaBox passes on an old app's visitor, and proves it with the secret.
  const instabox = { 'CF-Connecting-IP': '192.0.2.50', 'X-ArtLens-Forwarder': SECRET };
  await scan('photo', { ...instabox, 'X-ArtLens-Visitor': '198.51.100.9' });
  check('own', '198.51.100.9');
  for (const named of ['', '203.0.113.7, 127.0.0.1', 'localhost']) {
    await scan('photo', { ...instabox, 'X-ArtLens-Visitor': named });
    check('own', '192.0.2.50');
  }

  servers.own.reply = cloudflare(530);
  await scan('photo', forged);
  check('instabox', '203.0.113.7');
  await scan('photo', { ...instabox, 'X-ArtLens-Visitor': '198.51.100.9' });
  check('instabox', '198.51.100.9');
});

test('without its settings it asks nobody', async () => {
  for (const missing of Object.keys(env)) assert.equal((await send('/status', {}, { ...env, [missing]: undefined })).status, 500);
  for (const settings of [{}, { ...env, FORWARD_SECRET: 'short' }, { ...env, API_HOST: ' ' }]) {
    assert.equal((await send('/status', {}, settings)).status, 500);
  }
  assert.equal(seen('own') + seen('instabox'), 0);
});

test('spaces and line breaks around a pasted setting do no harm', async () => {
  const pasted = { API_HOST: ' API.artlens.dev\n', INSTABOX_HOST: 'instabox.example\n', FORWARD_SECRET: `${SECRET}\n` };
  assert.equal(await from(await send('/status', {}, pasted)), 'own');
  assert.equal(servers.own.seen[0].headers['x-artlens-forwarder'], SECRET);
  servers.own.reply = cloudflare(530);
  assert.equal(await from(await send('/status', {}, pasted)), 'instabox');
});

test('a request for any other host gets no secret and goes nowhere', async () => {
  for (const host of ['artlens.dev', 'www.artlens.dev', 'api.artlens.dev.evil.example', 'instabox.example']) {
    const response = await worker.fetch(new Request(`https://${host}/v1/scan`, { method: 'POST', body: 'photo' }), env);
    assert.equal(response.status, 421);
  }
  assert.equal(seen('own') + seen('instabox'), 0);
});
