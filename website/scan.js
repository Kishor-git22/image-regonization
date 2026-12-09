// ArtLens web scanner for iPhone (#273). Signs this browser up for its own scan-only key, like the
// app does (#272), shrinks the photo on the phone, sends it to the API and shows the answer.
// Everything from the API is inserted as text (textContent), never as HTML; links are followed
// only to the museums' own https sites, and pictures are shown from a local blob.
'use strict';

// The ArtLens server. Must match connect-src in vercel.json.
const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const MAX_SIDE = 1600;
const JPEG_QUALITY = 0.85;
// One of the widths the server makes (thumbnails.ALLOWED_WIDTHS: 300, 600, 1200); any other is refused.
const PICTURE_WIDTH = 600;
const PAGE_HOSTS = new Set(['www.metmuseum.org', 'www.artic.edu']);
const KEY = 'artlens.key';
const INSTALL = 'artlens.install';

const $ = (id) => document.getElementById(id);
let picture = null; // the current result image's blob URL, released when replaced
let signingUp = null; // the sign-up in progress, shared so only one is ever sent

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function say(message) {
  $('state').textContent = message;
}

function safePage(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === 'https:' && PAGE_HOSTS.has(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}

/** The API's own words for a refusal, as plain text, or a fallback. */
async function reason(response, fallback) {
  try {
    const body = await response.json();
    return typeof body.detail === 'string' ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

async function call(path, options) {
  let response;
  try {
    response = await fetch(`${API}${path}`, { ...options, mode: 'cors', credentials: 'omit', cache: 'no-store' });
  } catch {
    throw new ApiError(0, "Can't reach ArtLens. Check your connection and try again.");
  }
  if (response.ok) return response;
  const fallback = {
    429: 'Too many scans. Wait a moment and try again.',
    503: 'ArtLens is busy. Try again in a moment.',
  }[response.status];
  throw new ApiError(response.status, await reason(response, fallback || 'Something went wrong. Try again.'));
}

function newInstall() {
  const id = crypto.randomUUID();
  localStorage.setItem(INSTALL, id);
  return id;
}

/** This browser's scan key: the saved one, or a new one from /v1/register. */
async function key({ fresh = false } = {}) {
  if (!fresh) {
    const saved = localStorage.getItem(KEY);
    if (saved) return saved;
  }
  if (!signingUp) signingUp = register(fresh).finally(() => (signingUp = null));
  return signingUp;
}

async function register(fresh) {
  localStorage.removeItem(KEY);
  // A refused key belongs to the old install id: sign up as a new install.
  const install = (!fresh && localStorage.getItem(INSTALL)) || newInstall();
  const response = await call('/v1/register', { method: 'POST', headers: { 'X-Install-Id': install } });
  const body = await response.json();
  if (typeof body.api_key !== 'string' || !body.api_key) throw new ApiError(0, 'Something went wrong. Try again.');
  localStorage.setItem(KEY, body.api_key);
  return body.api_key;
}

/** The photo as a JPEG no larger than MAX_SIDE, so it uploads fast on mobile data. */
async function shrink(file) {
  const source = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = source;
    await image.decode();
    const scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(image.naturalWidth * scale);
    canvas.height = Math.round(image.naturalHeight * scale);
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('no blob'))), 'image/jpeg', JPEG_QUALITY),
    );
  } finally {
    URL.revokeObjectURL(source);
  }
}

async function scanWith(apiKey, photo) {
  const form = new FormData();
  form.append('image', photo, 'photo.jpg');
  const response = await call('/v1/scan', { method: 'POST', headers: { 'X-API-Key': apiKey }, body: form });
  return response.json();
}

/** Scan, renewing a refused key once (a revoked or lost key), as the app does. */
async function scan(photo) {
  try {
    return await scanWith(await key(), photo);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
    return scanWith(await key({ fresh: true }), photo);
  }
}

function text(tag, value, className) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

function describe(artwork, artist) {
  const name = artist && typeof artist.name === 'string' ? artist.name : 'Unknown artist';
  return [name, artwork.date, artwork.source].filter((part) => typeof part === 'string' && part).join(' · ');
}

async function showPicture(apiKey, artwork) {
  const image = $('result-image');
  image.hidden = true;
  if (picture) URL.revokeObjectURL(picture);
  picture = null;
  if (typeof artwork.id !== 'string') return;
  try {
    const path = `/v1/artworks/${encodeURIComponent(artwork.id)}/image?w=${PICTURE_WIDTH}`;
    const response = await call(path, { headers: { 'X-API-Key': apiKey } });
    const blob = await response.blob();
    if (!blob.type.startsWith('image/')) return;
    picture = URL.createObjectURL(blob);
    image.src = picture;
    image.alt = `${artwork.title}, the artwork ArtLens found`;
    image.hidden = false;
  } catch {
    // The answer is still shown without its picture.
  }
}

function clear() {
  $('result').hidden = false;
  for (const id of ['result-title', 'result-meta', 'result-credit']) $(id).textContent = '';
  $('result-list').replaceChildren();
  $('result-page').hidden = true;
  $('result-image').hidden = true;
  $('tips').hidden = true;
}

async function show(answer, apiKey) {
  clear();
  if (answer.status === 'match' && answer.artwork && typeof answer.artwork.title === 'string') {
    const artwork = answer.artwork;
    say('Found it.');
    $('result-title').textContent = artwork.title;
    $('result-meta').textContent = describe(artwork, answer.artist);
    $('result-credit').textContent = typeof artwork.credit_line === 'string' ? artwork.credit_line : '';
    const page = safePage(artwork.source_url);
    if (page) {
      $('result-page').href = page;
      $('result-page').hidden = false;
    }
    await showPicture(apiKey, artwork);
    return;
  }
  const candidates = Array.isArray(answer.candidates)
    ? answer.candidates.filter((candidate) => candidate && typeof candidate.title === 'string')
    : [];
  if (answer.status === 'candidates' && candidates.length) {
    say('Is it one of these?');
    $('result-title').textContent = 'Close matches';
    $('result-list').replaceChildren(
      ...candidates.map((candidate) => {
        const item = document.createElement('li');
        item.append(text('b', candidate.title), text('span', ` · ${describe(candidate, candidate.artist)}`));
        return item;
      }),
    );
    $('tips').hidden = false;
    return;
  }
  say('No match.');
  $('result-title').textContent = 'No match';
  $('result-meta').textContent = 'Not found. The artwork may not be in ArtLens yet, or the photo was unclear.';
  $('tips').hidden = false;
}

async function onPhoto() {
  const input = $('photo');
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  input.disabled = true;
  try {
    say('Looking…');
    const photo = await shrink(file);
    const answer = await scan(photo);
    await show(answer, localStorage.getItem(KEY));
  } catch (error) {
    $('result').hidden = true;
    say(error instanceof ApiError ? error.message : 'That photo could not be read. Try another.');
  } finally {
    input.disabled = false;
  }
}

async function start() {
  $('photo').addEventListener('change', onPhoto);
  try {
    await key();
    say('Ready. Tap Take a photo.');
  } catch (error) {
    say(error instanceof ApiError ? error.message : 'Something went wrong. Try again.');
  } finally {
    // Usable once sign-up is done; after a failed sign-up a photo tries again.
    $('photo').disabled = false;
  }
}

document.addEventListener('DOMContentLoaded', start);
