// The Cloudflare Worker in front of api.artlens.dev (#711): our own server answers everything; only
// when it can't be reached does InstaBox answer. docs/own-server.md step 10 installs it, on a route in
// front of the tunnel. Settings: API_HOST (the one host it serves), INSTABOX_HOST, and the secret
// FORWARD_SECRET, which both servers hold too. Tested by infra/tests/fallback.test.mjs.

// The app waits 45 s for an answer, and InstaBox may need that long to wake up. The API itself answers
// "busy" after 10 s, so a server that is only busy still gets to say so.
const OWN_SERVER_MS = 15_000;
// How long a server that didn't answer is left alone. Then one request tries it again.
const DOWN_MS = 30_000;
// The API's own limit for a scan: 8 MB and a little for the form around it.
const MAX_SCAN_BYTES = 8 * 1024 * 1024 + 64 * 1024;
const SECRET = /^[0-9a-f]{64}$/;
const ADDRESS = /^[0-9a-fA-F.:]+$/;
// The websites that may read this Worker's own answers, as in the API's CORS_ORIGINS (.env.example).
const WEBSITES = ['https://artlens.dev', 'https://image-regonization.vercel.app'];

// Per Worker instance, of which Cloudflare runs many: each finds out for itself.
let downUntil = 0;
// Reads in a row that got no answer in time. One may just be a slow question; two are a slow server.
let timeouts = 0;

// What Cloudflare, the tunnel or Caddy answer when no API was reached. The API never sends these: its
// own "busy" is 503, and that goes to the visitor as it is.
const unreachable = (status) => status === 502 || status === 504 || (status >= 520 && status <= 527) || status === 530;
// Reached, but too slow.
const tooSlow = (status) => status === 504 || status === 524;
// The connection was never made, so nothing was sent. After any other, the API may have done its work.
const neverSent = (status) => [521, 523, 525, 526, 530].includes(status);

function refusal(request, status, detail, headers = {}) {
  const origin = request.headers.get('Origin');
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
      'Strict-Transport-Security': 'max-age=31536000',
      'X-Content-Type-Options': 'nosniff',
      Vary: 'Origin',
      ...(WEBSITES.includes(origin) && { 'Access-Control-Allow-Origin': origin }),
      ...headers,
    },
  });
}

/** The scan's body, kept for a second try. Null when it is larger than the API takes. */
async function readScan(request) {
  const parts = [];
  let size = 0;
  for await (const part of request.body ?? []) {
    size += part.byteLength;
    if (size > MAX_SCAN_BYTES) return null;
    parts.push(part);
  }
  return new Blob(parts).arrayBuffer();
}

/** Compares without telling, through the time it takes, how much was right. */
function same(a, b) {
  let difference = a.length ^ b.length;
  for (let i = 0; i < b.length; i += 1) difference |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return difference === 0;
}

/** The headers for our servers: the visitor's address with the secret, and nothing a caller made up. */
function trustedHeaders(request, secret) {
  const headers = new Headers(request.headers);
  headers.delete('Host'); // each server gets its own name
  const named = headers.get('X-ArtLens-Visitor') ?? '';
  const fromInstaBox = same(headers.get('X-ArtLens-Forwarder') ?? '', secret) && ADDRESS.test(named);
  for (const name of [...headers.keys()]) if (name.startsWith('x-artlens-')) headers.delete(name);
  headers.set('X-ArtLens-Visitor', fromInstaBox ? named : (headers.get('CF-Connecting-IP') ?? ''));
  headers.set('X-ArtLens-Forwarder', secret);
  return headers;
}

/** `answer`, or why there is none: `slow`, `unsent`. The time limit ends once an answer begins. */
async function ask(url, init, limit) {
  const controller = new AbortController();
  const timer = limit ? setTimeout(() => controller.abort(), limit) : null;
  try {
    const answer = await fetch(url, { ...init, redirect: 'manual', signal: controller.signal });
    if (!unreachable(answer.status)) return { answer };
    await answer.body?.cancel();
    return { slow: tooSlow(answer.status), unsent: neverSent(answer.status) };
  } catch {
    return { slow: controller.signal.aborted, unsent: false };
  } finally {
    clearTimeout(timer);
  }
}

/** Whether InstaBox's API said this. InstaBox itself answers with pages ("waking up"), some with 200. */
function fromApi(method, answer) {
  const type = (answer.headers.get('Content-Type') ?? '').toLowerCase();
  if (type.startsWith('application/json')) return true;
  if (answer.status >= 500) return false;
  return type.startsWith('image/') || answer.status === 304 || (method === 'OPTIONS' && answer.headers.has('Access-Control-Allow-Origin'));
}

export default {
  async fetch(request, env) {
    const [apiHost, instaboxHost, secret] = [env.API_HOST, env.INSTABOX_HOST, env.FORWARD_SECRET].map((value) => (value ?? '').trim());
    // Without its settings it would send requests nobody believes: better plainly broken on the first check.
    if (!SECRET.test(secret) || !instaboxHost || !apiHost) return refusal(request, 500, 'The Worker has no settings');
    const { method } = request;
    const url = new URL(request.url);
    // On a route that is too wide, the secret would go to whatever else answers there.
    if (url.hostname !== apiHost.toLowerCase()) return refusal(request, 421, 'ArtLens does not answer at this address');
    const scan = method === 'POST' && url.pathname === '/v1/scan';
    // These change nothing, so a second server may be asked. Anything else may have been carried out
    // although no answer came back, so it is sent once, and never to InstaBox.
    const repeatable = scan || ['GET', 'HEAD', 'OPTIONS'].includes(method);
    const headers = trustedHeaders(request, secret);
    const body = scan ? await readScan(request) : request.body;
    if (scan && body === null) return refusal(request, 413, 'Image is larger than 8 MB');
    const init = { method, headers, body, ...(body && !scan && { duplex: 'half' }) };

    let mayBeSaved = false;
    if (Date.now() >= downUntil) {
      // Set before asking: while one request finds out, the others don't wait for a dead server too.
      const wasDown = downUntil > 0;
      if (wasDown) downUntil = Date.now() + OWN_SERVER_MS;
      // A large upload may take minutes, so only what can be asked again has a time limit.
      const { answer, slow, unsent } = await ask(request.url, init, repeatable ? OWN_SERVER_MS : 0);
      if (answer) {
        downUntil = 0;
        timeouts = 0;
        return answer;
      }
      // An upload can also fail because the phone went away: that says nothing about the server.
      if (repeatable) {
        timeouts = slow ? timeouts + 1 : 0;
        if (!slow || timeouts > 1 || wasDown) downUntil = Date.now() + DOWN_MS;
      }
      mayBeSaved = !unsent;
    }

    if (!repeatable) {
      // No Retry-After here: an app would send it again by itself.
      if (mayBeSaved) return refusal(request, 503, "ArtLens didn't answer, so this may or may not have been saved. Check before you send it again.");
      return refusal(request, 503, "ArtLens can't save this right now. Try again later.", { 'Retry-After': '600' });
    }
    headers.set('X-ArtLens-Hop', '1');
    const { answer } = await ask(`https://${instaboxHost}${url.pathname}${url.search}`, init);
    if (answer && fromApi(method, answer)) return answer;
    await answer?.body?.cancel();
    return refusal(request, 503, 'ArtLens is not available right now. Try again in a few minutes.', { 'Retry-After': '60' });
  },
};
