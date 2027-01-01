// Error reporting to GlitchTip (#387). Off unless /glitchtip.json (written at build time from
// GLITCHTIP_DSN_WEBSITE) holds a key. Only uncaught errors and unhandled promise rejections are sent.
// Each event is built from an allowlist: the error's type, its redacted message, the file,
// function, line and column of each stack frame, and the page path. Never sent: the query string
// or hash, headers, cookies, localStorage (the team key), user details or IP addresses. The same
// error is sent at most once an hour, at most DAILY_LIMIT a day per browser and PER_PAGE per page load
// (free plan). Several tabs open at once can together go slightly over the daily limit.
(() => {
  const INGEST = 'https://app.glitchtip.com';
  const DAILY_LIMIT = 10;
  const REPEAT_MS = 60 * 60 * 1000;
  const DAY_MS = 24 * 60 * 60 * 1000;
  const STORE = 'artlens-error-reports';
  const MAX_FRAMES = 30;
  const MAX_STACK = 10000;
  const MAX_LINE = 1000;
  const PER_PAGE = 3;
  const SECRET_TEXT = new RegExp(
    [
      '[a-z][a-z0-9+.-]*://[^\\s/@]+@', // scheme://user:pass@
      '\\?[^\\s"\']*', // ?query=string
      '#[^\\s"\']*', // #fragment
      '[^\\s@/]+@[^\\s@/]+\\.[a-z]{2,}', // email addresses
      '[A-Za-z0-9+/_=.-]{20,}', // keys, tokens, JWTs, hashes
      '\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b', // IPv4
      '(^|[^\\w:])(?=[0-9a-f:]*[0-9a-f])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\\w:])', // IPv6, with the character before it as $1: Safari before 16.4 has no lookbehind
    ].join('|'),
    'gi',
  );

  const redact = (text) => String(text ?? '').slice(0, 500).replace(SECRET_TEXT, '$1[redacted]');

  // One stack line, Chrome ("at fn (https://host/app.js?x=1:12:5)", "at https://host/app.js:3:9") or
  // Firefox/Safari ("fn@https://host/app.js:12:5") → {function, filename, lineno, colno}, or null.
  // Plain string handling, no backtracking regular expression.
  function frame(raw) {
    let line = raw.trim();
    if (line.endsWith(')')) line = line.slice(0, -1);
    const col = line.lastIndexOf(':');
    const row = line.lastIndexOf(':', col - 1);
    const lineno = Number(line.slice(row + 1, col));
    const colno = Number(line.slice(col + 1));
    if (row < 0 || !Number.isInteger(lineno) || !Number.isInteger(colno) || lineno < 1 || colno < 0) return null;
    const start = line.lastIndexOf('http', row);
    if (start < 0) return null;
    const before = line.slice(0, start);
    // blob: and other frames carry no useful path
    if (before.endsWith('blob:')) return null;
    let url;
    try {
      url = new URL(line.slice(start, row));
    } catch {
      return null;
    }
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    const filename = url.pathname;
    let name = before.replace(/^at /, '');
    if (name.endsWith('(')) name = name.slice(0, -1);
    else if (name.endsWith('@')) name = name.slice(0, -1);
    name = name.trim();
    return { function: (name ? redact(name) : '?').slice(0, 200), filename, lineno, colno };
  }

  function frames(stack) {
    const out = [];
    for (const line of String(stack || '').slice(0, MAX_STACK).split('\n')) {
      if (line.length > MAX_LINE) continue;
      const parsed = frame(line);
      if (parsed) out.push(parsed);
    }
    // Sentry's format lists the outermost call first.
    return out.slice(0, MAX_FRAMES).reverse();
  }

  function eventId() {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  }

  function eventFor(error, path) {
    const type = error && typeof error === 'object' && typeof error.name === 'string' ? error.name.slice(0, 100) : 'Error';
    const message = error && typeof error === 'object' && 'message' in error ? error.message : error;
    return {
      event_id: eventId(),
      timestamp: Date.now() / 1000,
      platform: 'javascript',
      level: 'error',
      environment: 'production',
      exception: { values: [{ type, value: redact(message), stacktrace: { frames: frames(error && error.stack) } }] },
      request: { url: redact(path) },
    };
  }

  function fingerprint(event) {
    const value = event.exception.values[0];
    const top = value.stacktrace.frames[value.stacktrace.frames.length - 1] || {};
    return [value.type, top.filename || event.request.url, top.function || value.value].join('|');
  }

  // Counts kept in localStorage so a reload doesn't reset them; if storage is blocked, nothing is sent.
  function allow(key, now) {
    let state;
    try {
      state = JSON.parse(localStorage.getItem(STORE) || 'null');
    } catch {
      state = null;
    }
    const valid =
      state &&
      typeof state === 'object' &&
      Number.isFinite(state.day) &&
      state.day <= now &&
      now - state.day < DAY_MS &&
      Number.isInteger(state.sent) &&
      state.sent >= 0 &&
      state.last &&
      typeof state.last === 'object' &&
      !Array.isArray(state.last);
    // Missing, changed or out-of-date counts start a fresh day; a clock moved back counts as a new day.
    if (!valid) state = { day: now, sent: 0, last: {} };
    const last = Number(state.last[key]);
    if ((Number.isFinite(last) && now - last < REPEAT_MS && last <= now) || state.sent >= DAILY_LIMIT) return false;
    state.sent += 1;
    state.last[key] = now;
    try {
      localStorage.setItem(STORE, JSON.stringify(state));
      return true;
    } catch {
      return false;
    }
  }

  function send(config, event) {
    const header = { event_id: event.event_id, sent_at: new Date().toISOString(), sdk: { name: 'artlens.errors', version: '1' } };
    const envelope = [JSON.stringify(header), JSON.stringify({ type: 'event' }), JSON.stringify(event)].join('\n');
    const url = `${INGEST}/api/${config.project}/envelope/?sentry_version=7&sentry_key=${config.key}`;
    // text/plain keeps it a simple request (no preflight); no cookies or referrer are sent.
    return fetch(url, { method: 'POST', body: envelope, headers: { 'Content-Type': 'text/plain;charset=UTF-8' }, credentials: 'omit', referrerPolicy: 'no-referrer', keepalive: true, mode: 'cors' }).catch(() => {});
  }

  const ready = fetch('/glitchtip.json', { cache: 'no-store', credentials: 'omit' })
    .then((response) => (response.ok ? response.json() : {}))
    .then((config) => (/^[A-Za-z0-9]{16,64}$/.test(config.key || '') && /^[0-9]{1,10}$/.test(config.project || '') ? config : null))
    .catch(() => null);

  // At most PER_PAGE reports per page load, and never one from inside another: a failure in here is
  // swallowed, so the reporter can't report itself in a loop.
  let reported = 0;
  let busy = false;
  function report(error) {
    if (busy || reported >= PER_PAGE) return;
    ready
      .then((config) => {
        if (!config || busy || reported >= PER_PAGE) return;
        busy = true;
        try {
          const event = eventFor(error, location.pathname);
          // GlitchTip groups events with the same fingerprint into one issue ("repeats grouped").
          event.fingerprint = [fingerprint(event)];
          if (allow(event.fingerprint[0], Date.now())) {
            reported += 1;
            void send(config, event); // send() catches its own failures
          }
        } finally {
          busy = false;
        }
      })
      .catch(() => {});
  }

  addEventListener('error', (event) => report(event.error || event.message));
  addEventListener('unhandledrejection', (event) => report(event.reason));
  window.ArtLensErrors = Object.freeze({ redact, frames, eventFor });
})();
