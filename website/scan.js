// ArtLens web scanner for iPhone (#273). Signs this browser up for its own scan-only key, like the
// app does (#272), shows a live camera with the app's frame, crops the photo to the frame, sends
// it to the API and shows the answer like the app's result screen. Without a camera it falls back
// to the phone's photo picker.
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
const HISTORY = 'artlens.history';
const HISTORY_SIZE = 20;
const MODE = 'artlens.frame';
const INSTALL_HINT = 'artlens.install-hint';
// The app's frame shapes (mobile/src/frameModes.ts): the largest centred rectangle of this shape
// that fits within 90% of the camera's width and 72% of its height.
const FRAMES = {
  portrait: { aspect: 3 / 4, hint: 'Fit the tall artwork inside the frame' },
  landscape: { aspect: 4 / 3, hint: 'Fit the wide artwork inside the frame' },
};
const FRAME_MAX_WIDTH = 0.9;
const FRAME_MAX_HEIGHT = 0.72;
const READY_CAMERA = 'Ready. Fit the artwork in the frame, then tap Scan.';
const READY_PHOTO = 'Ready. Tap Take a photo.';

const $ = (id) => document.getElementById(id);

/** Optional settings and history: storage may be full or blocked (some private modes), which must
 * never stop a scan. The scan key is not stored this way: without it nothing works, so its errors show. */
function readOptional(name) {
  try {
    return localStorage.getItem(name);
  } catch {
    return null;
  }
}

function writeOptional(name, value) {
  try {
    if (value === null) localStorage.removeItem(name);
    else localStorage.setItem(name, value);
  } catch {
    // Not saved: the page keeps working, it just won't remember this.
  }
}
let picture = null; // the current result image's blob URL, released when replaced
let signingUp = null; // the sign-up in progress, shared so only one is ever sent
let stream = null; // the live camera, while it runs
let wantCamera = false; // whether to start the camera again when the page comes back
let mode = 'portrait'; // read from storage in start()
let zoom = 1;
let busy = false;
let waiting = null; // a photo taken offline, sent when the connection is back
let choices = []; // the close matches on screen, to go back to after picking one
let starting = null; // the camera start in progress, shared so only one stream is ever opened
let shown = 0; // bumped on every new screen, so a late picture is dropped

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
    return await jpeg(image, 0, 0, image.naturalWidth, image.naturalHeight, scale);
  } finally {
    URL.revokeObjectURL(source);
  }
}

/** Part of an image or video frame, drawn at the given scale, as a JPEG. */
function jpeg(source, x, y, width, height, scale) {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext('2d').drawImage(source, x, y, width, height, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('no blob'))), 'image/jpeg', JPEG_QUALITY),
  );
}

/** The frame for a view of this size, as frameFor in the app. */
function frameFor(width, height, aspect) {
  const frameWidth = Math.min(width * FRAME_MAX_WIDTH, height * FRAME_MAX_HEIGHT * aspect);
  const frameHeight = frameWidth / aspect;
  return { x: (width - frameWidth) / 2, y: (height - frameHeight) / 2, width: frameWidth, height: frameHeight };
}

function placeFrame() {
  const video = $('camera');
  const frame = frameFor(video.clientWidth, video.clientHeight, FRAMES[mode].aspect);
  Object.assign($('frame').style, {
    left: `${frame.x}px`,
    top: `${frame.y}px`,
    width: `${frame.width}px`,
    height: `${frame.height}px`,
  });
}

function setMode(next) {
  mode = next;
  writeOptional(MODE, mode);
  for (const button of document.querySelectorAll('[data-mode]')) {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  }
  $('hint').textContent = FRAMES[mode].hint;
  placeFrame();
}

function toggleZoom() {
  zoom = zoom === 1 ? 2 : 1;
  $('camera').classList.toggle('zoomed', zoom === 2);
  $('zoom').textContent = `${zoom}×`;
  $('zoom').setAttribute('aria-pressed', String(zoom === 2));
}

/** What is inside the frame, as cropForFrame in the app: the video is shown covering its box,
 * zoomed about its centre, so the frame is mapped back through that scale. */
function capture() {
  const video = $('camera');
  const sourceWidth = video.videoWidth;
  const sourceHeight = video.videoHeight;
  if (!sourceWidth || !sourceHeight) throw new Error('no frame');
  const view = { width: video.clientWidth, height: video.clientHeight };
  const frame = frameFor(view.width, view.height, FRAMES[mode].aspect);
  const scale = Math.max(view.width / sourceWidth, view.height / sourceHeight) * zoom;
  const left = (view.width - sourceWidth * scale) / 2;
  const top = (view.height - sourceHeight * scale) / 2;
  const x = Math.max(0, (frame.x - left) / scale);
  const y = Math.max(0, (frame.y - top) / scale);
  const width = Math.min(sourceWidth - x, frame.width / scale);
  const height = Math.min(sourceHeight - y, frame.height / scale);
  return jpeg(video, x, y, width, height, Math.min(1, MAX_SIDE / Math.max(width, height)));
}

/** Starts the back camera. False when there is none or it is not allowed: the photo picker is used. */
function startCamera() {
  if (!starting) starting = openCamera().finally(() => (starting = null));
  return starting;
}

async function openCamera() {
  if (stream) return true;
  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') return false;
  wantCamera = true;
  const video = $('camera');
  let opened = null;
  try {
    opened = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
    });
    // The page was hidden, or another screen opened, while the camera was starting: never leave it
    // on. It starts again on the camera screen, as wantCamera is still set.
    if (document.hidden || current !== 'camera') {
      for (const track of opened.getTracks()) track.stop();
      return false;
    }
    stream = opened;
    video.srcObject = stream;
    await video.play();
  } catch {
    if (opened && opened !== stream) for (const track of opened.getTracks()) track.stop();
    stopCamera();
    wantCamera = false; // refused or no camera: the photo picker is used, and it is not asked again
    return false;
  }
  $('camera-view').hidden = false;
  $('no-camera').hidden = true;
  $('pick').textContent = 'Choose a photo instead';
  $('pick').classList.add('secondary');
  placeFrame();
  setBusy(busy);
  if ($('state').textContent === READY_PHOTO) say(READY_CAMERA);
  return true;
}

function stopCamera() {
  if (stream) for (const track of stream.getTracks()) track.stop();
  stream = null;
  $('camera').srcObject = null;
  setBusy(busy);
}

function setBusy(value) {
  busy = value;
  $('photo').disabled = value;
  $('shoot').disabled = value || !stream;
}

async function scanWith(apiKey, photo) {
  const form = new FormData();
  form.append('image', photo, 'photo.jpg');
  const response = await call('/v1/scan', { method: 'POST', headers: { 'X-API-Key': apiKey }, body: form });
  return response.json();
}

/** Send with this browser's key, renewing a refused key once (a revoked or lost key), as the app does. */
async function withKey(send) {
  try {
    return await send(await key());
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
    return send(await key({ fresh: true }));
  }
}

function scan(photo) {
  return withKey((apiKey) => scanWith(apiKey, photo));
}

function text(tag, value, className) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

function words(value) {
  return typeof value === 'string' && value ? value : null;
}

function artistName(artist) {
  const name = artist && words(artist.name) ? artist.name : 'Unknown artist';
  return artist && words(artist.life) ? `${name} (${artist.life})` : name;
}

function describe(artwork, artist) {
  return [artistName(artist), artwork.date, artwork.source].filter(words).join(' · ');
}

async function showPicture(apiKey, artwork) {
  const image = $('result-image');
  image.hidden = true;
  if (picture) URL.revokeObjectURL(picture);
  picture = null;
  if (typeof artwork.id !== 'string' || !apiKey) return;
  const screen = shown;
  try {
    const path = `/v1/artworks/${encodeURIComponent(artwork.id)}/image?w=${PICTURE_WIDTH}`;
    const response = await call(path, { headers: { 'X-API-Key': apiKey } });
    const blob = await response.blob();
    // Another screen is up by now: this picture belongs to an artwork no longer shown.
    if (screen !== shown || !blob.type.startsWith('image/')) return;
    picture = URL.createObjectURL(blob);
    image.src = picture;
    image.alt = `${artwork.title}, the artwork ArtLens found`;
    image.hidden = false;
  } catch {
    // The answer is still shown without its picture.
  }
}

function clear() {
  shown += 1;
  resetHelp();
  for (const id of ['result-title', 'result-meta', 'result-artist', 'result-medium', 'result-about-text', 'result-duplicates', 'result-credit', 'result-nearest']) {
    $(id).textContent = '';
  }
  $('result-list').replaceChildren();
  for (const id of ['result-page', 'result-image', 'result-about', 'result-pick', 'result-nearest', 'tips', 'back']) $(id).hidden = true;
}

/** One artwork, as the app's result screen shows it. */
async function showArtwork(artwork, artist, extra, apiKey, { save = true } = {}) {
  $('result-title').textContent = artwork.title;
  $('result-meta').textContent = describe(artwork, artist);
  $('result-artist').textContent = [artist && words(artist.nationality), artist && words(artist.bio)].filter(Boolean).join(' · ');
  $('result-medium').textContent = [artwork.medium, artwork.dimensions].filter(words).join(' · ');
  if (words(extra.about)) {
    $('result-about-text').textContent = extra.about;
    $('result-about').hidden = false;
  }
  const others = Array.isArray(extra.duplicates) ? extra.duplicates.filter((other) => other && words(other.title)) : [];
  if (others.length) {
    $('result-duplicates').textContent = `Also held as: ${others.map((other) => [other.title, other.source].filter(words).join(', ')).join('; ')}`;
  }
  $('result-credit').textContent = words(artwork.credit_line) || '';
  const page = safePage(artwork.source_url);
  if (page) {
    $('result-page').href = page;
    $('result-page').hidden = false;
  }
  if (save) remember(artwork, artist);
  await showPicture(apiKey, artwork);
}

/** One of the close matches, picked by the reader. Only a match is a recent scan: browsing the choices is not. */
async function showPicked(candidate, apiKey) {
  clear();
  say('Found it.');
  $('back').hidden = false;
  place.keep('picked', choices.indexOf(candidate));
  await showArtwork(candidate, candidate.artist, {}, apiKey, { save: false });
}

function showChoices(apiKey) {
  clear();
  place.keep('picked', null);
  say('Is it one of these?');
  $('result-title').textContent = 'Close matches';
  $('result-pick').hidden = false;
  $('result-list').replaceChildren(
    ...choices.map((candidate) => {
      const item = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'choice';
      button.append(text('b', candidate.title), text('span', ` · ${describe(candidate, candidate.artist)}`));
      button.addEventListener('click', () => showPicked(candidate, apiKey));
      item.append(button);
      return item;
    }),
  );
  $('tips').hidden = false;
}

let answered = null; // the answer on the result screen

/** Shows an answer on the result screen; `again` when it is one from before a refresh. `photo` is the
 * one just scanned: after no match the visitor may choose to send it (contribute.js). */
async function show(answer, apiKey, { again = false, photo = null } = {}) {
  clear();
  go('result', { push: !again });
  answered = answer;
  if (!again) place.keep('answer', answer);
  if (answer.status === 'match' && answer.artwork && typeof answer.artwork.title === 'string') {
    say('Found it.');
    await showArtwork(answer.artwork, answer.artist, answer, apiKey, { save: !again });
    return;
  }
  choices = Array.isArray(answer.candidates)
    ? answer.candidates.filter((candidate) => candidate && typeof candidate.title === 'string')
    : [];
  if (answer.status === 'candidates' && choices.length) {
    const picked = again && choices[place.kept().picked];
    if (picked) await showPicked(picked, apiKey);
    else showChoices(apiKey);
    return;
  }
  say('No match.');
  $('result-title').textContent = 'No match';
  $('result-meta').textContent = 'Not found. The artwork may not be in ArtLens yet, or the photo was unclear.';
  const nearest = answer.nearest;
  if (nearest && words(nearest.title)) {
    $('result-nearest').textContent = `Closest in ArtLens: ${nearest.title} · ${describe(nearest, nearest.artist)}. It may be a different work.`;
    $('result-nearest').hidden = false;
  }
  $('tips').hidden = false;
  if (photo && answer.status === 'no_match') void offerHelp(photo); // catches its own failures
}

/** The last scans, newest first: titles only, never the photos. */
function recentScans() {
  try {
    const saved = JSON.parse(readOptional(HISTORY) || '[]');
    return Array.isArray(saved) ? saved.filter((entry) => entry && words(entry.title)).slice(0, HISTORY_SIZE) : [];
  } catch {
    return [];
  }
}

function remember(artwork, artist) {
  const entry = {
    id: words(artwork.id),
    title: artwork.title,
    artist: artist && words(artist.name),
    source: words(artwork.source),
    at: new Date().toISOString(),
  };
  const rest = recentScans().filter((old) => !entry.id || old.id !== entry.id);
  writeOptional(HISTORY, JSON.stringify([entry, ...rest].slice(0, HISTORY_SIZE)));
  showHistory();
}

function showHistory() {
  const entries = recentScans();
  $('history-empty').hidden = entries.length > 0;
  $('clear-history').hidden = entries.length === 0;
  $('history').replaceChildren(
    ...entries.map((entry) => {
      const item = document.createElement('li');
      const by = [entry.artist, entry.source].filter(words).join(' · ');
      item.append(text('b', entry.title));
      if (by) item.append(text('span', ` · ${by}`));
      return item;
    }),
  );
}

async function lookUp(photo) {
  if (busy) return;
  setBusy(true);
  say('Looking…');
  try {
    const answer = await scan(photo);
    await show(answer, localStorage.getItem(KEY), { photo });
  } catch (error) {
    if (error instanceof ApiError && error.status === 0 && !navigator.onLine) {
      waiting = photo;
      say("No connection. The photo will be sent when you're back online.");
      return;
    }
    say(error instanceof ApiError ? error.message : 'That photo could not be read. Try another.');
  } finally {
    setBusy(false);
  }
}

/** True, with a message, while a photo taken offline is still waiting to be sent. */
function holding() {
  if (waiting) say("A photo is still waiting to be sent. It goes as soon as you're back online.");
  return Boolean(waiting);
}

async function onPhoto() {
  const input = $('photo');
  const file = input.files && input.files[0];
  input.value = '';
  if (!file || busy || holding()) return;
  let photo;
  try {
    photo = await shrink(file);
  } catch {
    say('That photo could not be read. Try another.');
    return;
  }
  await lookUp(photo);
}

async function onShoot() {
  if (busy || !stream || holding()) return;
  let photo;
  try {
    photo = await capture();
  } catch {
    say('The camera is not ready yet. Try again.');
    return;
  }
  await lookUp(photo);
}

function scanAnother() {
  say(wantCamera ? READY_CAMERA : READY_PHOTO);
  goBack();
}

// ---------- screens, like the app's: one at a time, and Back returns to the one before ----------

const SCREENS = ['camera', 'result', 'galleries', 'gallery', 'settings'];
let current = 'camera';

/** Shows one screen. The camera runs only while its screen is shown, as in the app. */
function go(name, { push = true } = {}) {
  if (!SCREENS.includes(name)) name = 'camera';
  if (push && name !== current) history.pushState({ screen: name }, '', '');
  current = name;
  for (const screen of document.querySelectorAll('.screen')) screen.hidden = screen.dataset.screen !== name;
  window.scrollTo({ top: 0 });
  if (name === 'camera') {
    if (wantCamera && !stream && !document.hidden) startCamera();
    placeFrame();
  } else if (stream) {
    stopCamera();
  }
}

/** The screen this address was left on, with what was on it: after a refresh, or with Back and Forward. */
async function reopen() {
  const { screen } = history.state || {};
  const { answer, gallery } = place.kept();
  if (screen === 'result' && isRecord(answer)) {
    if (answer === answered || JSON.stringify(answer) === JSON.stringify(answered)) go('result', { push: false });
    else await show(answer, readOptional(KEY), { again: true });
  } else if (screen === 'galleries') {
    if ($('gallery-list').childElementCount) go('galleries', { push: false });
    else await openGalleries({ push: false });
  } else if (screen === 'gallery' && isRecord(gallery)) {
    await openGallery(gallery, { push: false });
  } else {
    go(screen === 'settings' ? screen : 'camera', { push: false });
  }
  place.back();
}

/** Back to the screen before, or to the camera when this one was opened first. */
function goBack() {
  if (history.state && history.state.screen && history.state.screen !== 'camera') history.back();
  else go('camera', { push: false });
}

async function onVisibility() {
  if (document.hidden) {
    stopCamera();
  } else if (wantCamera && !stream && current === 'camera') {
    await startCamera();
  }
}

// ---------- galleries, read like the app's galleries.ts: nothing from the network is trusted ----------

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function shortText(value, max = 200) {
  return typeof value === 'string' && value.length > 0 && value.length <= max ? value : null;
}

function positiveId(value) {
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

function between(value, low, high) {
  return typeof value === 'number' && Number.isFinite(value) && value >= low && value <= high ? value : null;
}

function readGallery(value) {
  if (!isRecord(value)) return null;
  const gallery = {
    id: positiveId(value.id),
    name: shortText(value.name),
    city: shortText(value.city),
    latitude: between(value.latitude, -90, 90),
    longitude: between(value.longitude, -180, 180),
    hasEvents: value.has_events === true,
  };
  return gallery.id === null || !gallery.name || !gallery.city || gallery.latitude === null || gallery.longitude === null
    ? null
    : gallery;
}

function readEvent(value) {
  if (!isRecord(value)) return null;
  const event = {
    id: positiveId(value.id),
    name: shortText(value.name),
    description: shortText(value.description, 2000),
    startsOn: shortText(value.starts_on),
    endsOn: shortText(value.ends_on),
    artworkCount: Number.isSafeInteger(value.artwork_count) && value.artwork_count >= 0 ? value.artwork_count : 0,
  };
  return event.id === null || !event.name || !DATE.test(event.startsOn || '') || !DATE.test(event.endsOn || '')
    ? null
    : event;
}

async function getList(path, field, read) {
  const send = async (apiKey) => (await call(path, { headers: { 'X-API-Key': apiKey, Accept: 'application/json' } })).json();
  const body = await withKey(send);
  if (!isRecord(body) || !Array.isArray(body[field])) throw new ApiError(0, 'The server sent an unexpected answer.');
  return body[field].map(read).filter(Boolean);
}

/** Galleries with events first, then by name, as in the app. */
function byEventsThenName(a, b) {
  return Number(b.hasEvents) - Number(a.hasEvents) || a.name.localeCompare(b.name);
}

function project(latitude, longitude) {
  return {
    x: (longitude - INDIA_MAP.west) * INDIA_MAP.squeeze * INDIA_MAP.scale,
    y: (INDIA_MAP.north - latitude) * INDIA_MAP.scale,
  };
}

function svg(tag, attributes) {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, String(value));
  return element;
}

function drawMap(galleries) {
  const map = $('map');
  map.setAttribute('viewBox', `0 0 ${INDIA_MAP.width} ${INDIA_MAP.height}`);
  const pins = galleries.map((gallery) => {
    const { x, y } = project(gallery.latitude, gallery.longitude);
    const pin = svg('circle', { cx: x.toFixed(1), cy: y.toFixed(1), r: gallery.hasEvents ? 16 : 11, class: gallery.hasEvents ? 'pin live' : 'pin' });
    pin.append(svg('title', {}));
    pin.firstChild.textContent = `${gallery.name}, ${gallery.city}`;
    pin.addEventListener('click', () => openGallery(gallery));
    return pin;
  });
  map.replaceChildren(svg('path', { d: INDIA_MAP.path, class: 'outline' }), ...pins);
  map.removeAttribute('hidden'); // an SVG element has no .hidden property to clear
}

let galleriesLoading = null;

async function openGalleries({ push = true } = {}) {
  go('galleries', { push });
  if (galleriesLoading) return galleriesLoading;
  $('galleries-state').textContent = 'Loading galleries…';
  galleriesLoading = (async () => {
    try {
      const galleries = (await getList('/v1/galleries', 'galleries', readGallery)).sort(byEventsThenName);
      $('galleries-state').textContent = galleries.length ? '' : 'No galleries listed yet.';
      drawMap(galleries);
      $('gallery-list').replaceChildren(
        ...galleries.map((gallery) => {
          const item = document.createElement('li');
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'card';
          button.append(text('b', gallery.name), text('span', gallery.city, 'muted'));
          if (gallery.hasEvents) button.append(text('span', 'Shows on', 'tag'));
          button.addEventListener('click', () => openGallery(gallery));
          item.append(button);
          return item;
        }),
      );
    } catch (error) {
      $('galleries-state').textContent = error instanceof ApiError ? error.message : 'The galleries could not be loaded.';
    } finally {
      galleriesLoading = null;
    }
  })();
  return galleriesLoading;
}

function localDate(now = new Date()) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function dayParts(day) {
  const [year, month, date] = day.split('-').map(Number);
  return { weekday: DAYS[new Date(Date.UTC(year, month - 1, date)).getUTCDay()], date, month: MONTHS[month - 1], year };
}

/** "Fri 13 – Sun 15 Nov 2026", as formatRange in the app. */
function formatRange(event) {
  const start = dayParts(event.startsOn);
  const end = dayParts(event.endsOn);
  if (event.startsOn === event.endsOn) return `${start.weekday} ${start.date} ${start.month} ${start.year}`;
  if (start.month === end.month && start.year === end.year) {
    return `${start.weekday} ${start.date} – ${end.weekday} ${end.date} ${end.month} ${end.year}`;
  }
  return `${start.weekday} ${start.date} ${start.month} – ${end.weekday} ${end.date} ${end.month} ${end.year}`;
}

function eventStatus(event, today) {
  if (event.endsOn < today) return 'past';
  if (event.startsOn > today) return 'upcoming';
  return 'on-now';
}

let galleryShown = 0;

async function openGallery(gallery, { push = true } = {}) {
  const mine = (galleryShown += 1);
  go('gallery', { push });
  if (push) place.keep('gallery', { id: gallery.id, name: gallery.name, city: gallery.city });
  $('gallery-city').textContent = gallery.city;
  $('gallery-name').textContent = gallery.name;
  $('gallery-state').textContent = 'Loading events…';
  $('events').replaceChildren();
  try {
    const events = await getList(`/v1/galleries/${encodeURIComponent(gallery.id)}/events`, 'events', readEvent);
    if (mine !== galleryShown) return; // another gallery was opened meanwhile
    const today = localDate();
    const groups = [
      ['On now', events.filter((event) => eventStatus(event, today) === 'on-now')],
      ['Upcoming', events.filter((event) => eventStatus(event, today) === 'upcoming')],
      ['Past', events.filter((event) => eventStatus(event, today) === 'past').sort((a, b) => b.endsOn.localeCompare(a.endsOn))],
    ].filter(([, list]) => list.length);
    $('gallery-state').textContent = groups.length ? '' : 'No events listed yet.';
    $('events').replaceChildren(
      ...groups.map(([title, list]) => {
        const section = document.createElement('section');
        section.append(text('h3', title, 'eyebrow'));
        const items = document.createElement('ul');
        items.className = 'cards';
        items.append(
          ...list.map((event) => {
            const item = document.createElement('li');
            item.className = 'card';
            item.append(text('b', event.name), text('span', formatRange(event), 'muted'));
            if (event.description) item.append(text('p', event.description));
            if (event.artworkCount) item.append(text('span', `${event.artworkCount} artworks in ArtLens`, 'muted'));
            return item;
          }),
        );
        section.append(items);
        return section;
      }),
    );
  } catch (error) {
    if (mine !== galleryShown) return;
    $('gallery-state').textContent = error instanceof ApiError ? error.message : 'The events could not be loaded.';
  }
}

/** Only iPhones and iPads add to the Home Screen from Safari's Share button. An iPad calls itself a Mac, with a touch screen. */
function onAppleTouch() {
  return /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
}

/** Home Screen apps open full screen; in Safari, suggest adding it once. */
function standalone() {
  return navigator.standalone === true || window.matchMedia('(display-mode: standalone)').matches;
}

function onOnline() {
  if (!waiting || busy) return;
  const photo = waiting;
  waiting = null;
  lookUp(photo);
}

async function start() {
  $('photo').addEventListener('change', onPhoto);
  $('shoot').addEventListener('click', onShoot);
  $('zoom').addEventListener('click', toggleZoom);
  for (const button of document.querySelectorAll('[data-mode]')) button.addEventListener('click', () => setMode(button.dataset.mode));
  $('again').addEventListener('click', scanAnother);
  $('back').addEventListener('click', () => showChoices(localStorage.getItem(KEY)));
  $('clear-history').addEventListener('click', () => {
    writeOptional(HISTORY, null);
    showHistory();
  });
  $('open-galleries').addEventListener('click', () => openGalleries());
  $('open-settings').addEventListener('click', () => go('settings'));
  for (const button of document.querySelectorAll('[data-back]')) button.addEventListener('click', goBack);
  window.addEventListener('popstate', reopen);
  if (onAppleTouch() && !standalone() && readOptional(INSTALL_HINT) !== 'closed') $('install').hidden = false;
  $('install-close').addEventListener('click', () => {
    $('install').hidden = true;
    writeOptional(INSTALL_HINT, 'closed');
  });
  // After a refresh, the screen that was open; its content follows once this browser has its key.
  if (!history.state || !SCREENS.includes(history.state.screen)) history.replaceState({ ...history.state, screen: 'camera' }, '', '');
  go(history.state.screen, { push: false });
  window.addEventListener('resize', placeFrame);
  window.addEventListener('online', onOnline);
  document.addEventListener('visibilitychange', onVisibility);
  setMode(Object.hasOwn(FRAMES, readOptional(MODE)) ? readOptional(MODE) : 'portrait');
  showHistory();
  let ready = true;
  try {
    await key();
    say(READY_PHOTO);
  } catch (error) {
    ready = false;
    say(error instanceof ApiError ? error.message : 'Something went wrong. Try again.');
  } finally {
    // Usable once sign-up is done; after a failed sign-up a photo tries again.
    setBusy(false);
  }
  if (current !== 'camera') {
    wantCamera = Boolean(navigator.mediaDevices); // it starts when the reader goes back to it, not behind this screen
    await reopen();
    return;
  }
  if ((await startCamera()) && ready) say(READY_CAMERA);
}

document.addEventListener('DOMContentLoaded', start);
