// ArtLens team dashboard (#307). The team key lives only in this tab's sessionStorage, goes only in
// the X-Team-Key header (never the URL), and is cleared on sign out or when the API refuses it.
// Everything from the API is inserted as text (textContent), never as HTML.
'use strict';

const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const STORE = 'artlens-team-key';
// Team keys are URL-safe base64 (43 characters); anything else is refused before it is sent.
const KEY_SHAPE = /^[A-Za-z0-9_-]{20,256}$/;
const $ = (id) => document.getElementById(id);

const key = {
  get: () => sessionStorage.getItem(STORE),
  set: (value) => sessionStorage.setItem(STORE, value),
  clear: () => sessionStorage.removeItem(STORE),
};

class Refused extends Error {
  constructor(status) {
    super();
    this.status = status;
  }
}
/** An API answer we can explain to the team member in plain words. */
class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}
/** A response that arrived after a sign out or a newer request: it is dropped. */
class Stale extends Error {}

// Bumped on every sign out and on every new load of a view, so a late answer never repaints the
// page (or the CSV) after the member signed out or asked for something newer.
let generation = 0;
const views = { calls: 0, slowest: 0, devices: 0, scans: 0, photos: 0 };

/** Ask the team API. With a `view`, a newer request for the same view makes this one stale. `form`
 * sends those fields; `read: 'blob'` gives the answer as a file. */
async function team(path, view, { form, read = 'json' } = {}) {
  const asked = { all: generation, view: view ? ++views[view] : undefined };
  const response = await fetch(`${API}${path}`, {
    method: form ? 'POST' : 'GET',
    body: form && new URLSearchParams(form),
    headers: { 'X-Team-Key': key.get() || '' },
    mode: 'cors',
    credentials: 'omit',
    cache: 'no-store',
    referrerPolicy: 'no-referrer',
  });
  if (asked.all !== generation || asked.view !== views[view]) throw new Stale();
  if (response.status === 401 || response.status === 403) throw new Refused(response.status);
  if (!response.ok) throw new ApiError(response.status === 429 ? 'Too many requests. Try again in a minute.' : `The API answered ${response.status}. Try again shortly.`, response.status);
  const body = await response[read]();
  if (asked.all !== generation || asked.view !== views[view]) throw new Stale();
  return body;
}

function status(text) {
  $('team-error').textContent = '';
  $('team-status').textContent = text;
}

function problem(text) {
  $('team-status').textContent = '';
  $('team-error').textContent = text;
}

/** A value as plain text: strings as they are, lists and objects as JSON, blanks as empty. */
function asText(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function cell(row, value) {
  const td = document.createElement('td');
  td.textContent = asText(value) || '–';
  row.append(td);
}

function fill(tbody, rows, columns, empty) {
  tbody.replaceChildren();
  if (!rows.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = columns.length;
    td.textContent = empty;
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const row of rows) {
    const tr = document.createElement('tr');
    for (const column of columns) cell(tr, typeof column === 'function' ? column(row) : row[column]);
    tbody.append(tr);
  }
}

const reasons = (byReason) =>
  Object.entries(byReason || {})
    .map(([reason, count]) => `${reason}: ${count}`)
    .join(', ');

async function showCalls() {
  const range = document.querySelector('input[name="window"]:checked').value;
  const body = await team(`/v1/team/calls?window=${encodeURIComponent(range)}`, 'calls');
  fill($('calls').tBodies[0], body.calls || [], ['endpoint', 'calls', 'errors', (r) => reasons(r.errors_by_reason), 'p50_ms', 'p95_ms', (r) => reasons(r.routes)], 'No calls in this window.');
}

/** The parts of a request (backend activity.py) and the steps of the matching, in plain words. */
const PARTS = { body: 'Photo upload', unpack: 'Unpack the upload', key: 'Key check', wait: 'Waiting for a free slot', read: 'Read the photo', match: 'Matching', catalog: 'Artwork record', reply: 'Write the answer' };
const STEPS = {
  decode: 'Open photo', embed: 'AI model', fast: 'Quick check', fingerprint: 'Find details', phash: 'Exact copy check', words: 'Shortlist', artlens_crops: 'AI zoom check',
  load: 'Load candidates', prefilter: 'Narrow down', verify: 'Compare shapes', crops: 'Zoomed search', wide: 'Wider search', light: 'Retry, better light', lowres: 'Retry, low detail', steep: 'Retry, steep angle',
  measure: 'Photo facts',
};
const seconds = (ms) => (Number.isFinite(ms) ? `${(ms / 1000).toFixed(2)} s` : '');
/** "Photo upload, 0.91 s"; blank for scans logged before the times were recorded. */
const longest = (names, name, ms) => (name ? `${Object.hasOwn(names, name) ? names[name] : name}, ${seconds(ms)}` : '');

const SLOWEST_COLUMNS = ['at', (r) => seconds(r.ms), (r) => longest(PARTS, r.part, r.part_ms), (r) => longest(STEPS, r.stage, r.stage_ms), 'result', 'artwork', 'app', 'install'];

async function showSlowest() {
  const range = document.querySelector('input[name="slow-window"]:checked').value;
  const rows = $('slowest').tBodies[0];
  try {
    const body = await team(`/v1/team/slowest?window=${encodeURIComponent(range)}`, 'slowest');
    fill(rows, body.scans || [], SLOWEST_COLUMNS, 'No scans in this time.');
  } catch (error) {
    // The website can be newer than the server: the rest of the dashboard still works.
    if (error.status !== 404) throw error;
    fill(rows, [], SLOWEST_COLUMNS, 'The server needs an update before it can show this list.');
  }
}

function tile(label, value) {
  const box = document.createElement('div');
  box.className = 'tile';
  const name = document.createElement('p');
  name.className = 'tile-label';
  name.textContent = label;
  const number = document.createElement('p');
  number.className = 'tile-value';
  number.textContent = asText(value);
  box.append(name, number);
  return box;
}

async function showDevices() {
  const body = await team('/v1/team/devices', 'devices');
  const perDay = body.new_installs || [];
  const total = perDay.reduce((sum, day) => sum + day.count, 0);
  $('device-tiles').replaceChildren(
    tile('Active, last 24 hours', body.active_24h ?? 0),
    tile('Active, last 7 days', body.active_7d ?? 0),
    tile('New, last 30 days', total),
  );
  const busy = perDay.filter((day) => day.count > 0).map((day) => `${day.date}: ${day.count}`);
  $('new-installs').textContent = busy.length ? `New installs by day: ${busy.join(', ')}` : 'No new installs in the last 30 days.';
}

/** The scan filters as a query string, only the allowed fields with values. */
function scanQuery() {
  const form = new FormData($('scan-filters'));
  const query = new URLSearchParams();
  for (const name of ['since', 'until', 'result', 'app', 'limit']) {
    const value = String(form.get(name) || '').trim();
    if (value) query.set(name, value);
  }
  return query.toString();
}

let lastScans = [];
const SCAN_COLUMNS = ['at', 'result', 'artwork', 'reason', 'ms', 'stages', 'route', 'app', 'install'];

async function showScans() {
  const query = scanQuery();
  const body = await team(`/v1/team/scans${query ? `?${query}` : ''}`, 'scans');
  lastScans = body.scans || [];
  fill($('scans').tBodies[0], lastScans, SCAN_COLUMNS, 'No scans match these filters.');
}

/** A CSV cell: quoted, quotes doubled, and a leading = + - @ neutralised so a spreadsheet never runs it. */
function csvCell(value) {
  let text = asText(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

function exportCsv() {
  const lines = [SCAN_COLUMNS.join(','), ...lastScans.map((row) => SCAN_COLUMNS.map((c) => csvCell(row[c])).join(','))];
  const blob = new Blob([`${lines.join('\r\n')}\r\n`], { type: 'text/csv' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `artlens-scans-${new Date().toISOString().slice(0, 10)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

/** Show the signed-in or signed-out view, and move focus to its heading so it is never lost. */
function signedIn(yes) {
  $('sign-in').hidden = yes;
  $('signed-in').hidden = !yes;
  $(yes ? 'calls-title' : 'sign-in-title').focus();
}

function signOut(message, failed = false) {
  generation += 1;
  key.clear();
  lastScans = [];
  $('team-key').value = '';
  for (const id of ['calls', 'slowest', 'scans']) $(id).tBodies[0].replaceChildren();
  $('device-tiles').replaceChildren();
  $('new-installs').textContent = '';
  clearPhotos();
  clearSteps();
  signedIn(false);
  if (failed) problem(message);
  else status(message);
}

async function load(action) {
  try {
    await action();
    status(`Updated ${new Date().toLocaleTimeString()}`);
  } catch (error) {
    if (error instanceof Stale) return;
    if (error instanceof Refused) signOut('That team key was not accepted. Check it, or ask for a new one.', true);
    else problem(error instanceof ApiError ? error.message : 'The team API could not be reached. Try again shortly.');
  }
}

const loadAll = () => {
  void showSteps(); // from GitHub, not the team API: it never holds up or fails the rest
  return load(() => Promise.all([showCalls(), showSlowest(), showDevices(), showScans(), showPhotos()]));
};

function start() {
  $('sign-in').addEventListener('submit', (event) => {
    event.preventDefault();
    const typed = $('team-key').value.trim();
    $('team-key').value = '';
    if (!KEY_SHAPE.test(typed)) {
      problem('That is not a team key. Paste the whole key you were given.');
      return;
    }
    key.set(typed);
    signedIn(true);
    loadAll();
  });
  $('sign-out').addEventListener('click', () => signOut('Signed out.'));
  for (const input of document.querySelectorAll('input[name="window"]')) input.addEventListener('change', () => load(showCalls));
  for (const input of document.querySelectorAll('input[name="slow-window"]')) input.addEventListener('change', () => load(showSlowest));
  $('photo-show').addEventListener('change', () => turnPhotos(0));
  $('photo-back').addEventListener('click', () => turnPhotos(photosFrom - PHOTOS_A_PAGE));
  $('photo-next').addEventListener('click', () => turnPhotos(photosFrom + PHOTOS_A_PAGE));
  $('scan-filters').addEventListener('submit', (event) => {
    event.preventDefault();
    load(showScans);
  });
  $('export').addEventListener('click', exportCsv);
  const stored = key.get();
  if (stored && KEY_SHAPE.test(stored)) {
    signedIn(true);
    loadAll();
  } else {
    key.clear();
    signedIn(false);
  }
}

start();
