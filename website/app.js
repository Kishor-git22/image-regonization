// ArtLens website (#273). Everything from the data files is inserted as text (textContent),
// never as HTML, and links are only followed to the museums' own https sites.
'use strict';

/** How many more artworks appear each time the end of the list comes near. */
const BATCH = 48;
const PAGE_HOSTS = new Set(['www.metmuseum.org', 'www.artic.edu']);
// Chicago's own server refuses other sites, so its pictures are our small copies on GitHub Pages (#559).
const IMAGE_HOSTS = new Set(['images.metmuseum.org', 'kishor-git22.github.io']);

const state = { all: [], shown: [], kind: '', museums: 0 };
const $ = (id) => document.getElementById(id);

/** The URL if it is https on one of `hosts`, else null. */
function safeUrl(value, hosts) {
  try {
    const url = new URL(String(value));
    return url.protocol === 'https:' && hosts.has(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}

function text(tag, value, className) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

function normalise(value) {
  return String(value || '')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .toLowerCase();
}

/** Artist and date; the museum too where there are several, or in the large view. */
function describe(artwork, museum = state.museums > 1) {
  return [artwork.artist || 'Unknown artist', artwork.date, museum && artwork.museum].filter(Boolean).join(' · ');
}

/** The works most people know open the list; the others keep the order of the data. */
const WELL_KNOWN = [
  'met:436535', 'aic:27992', 'met:39799', 'met:435809', 'aic:20684', 'met:437881', 'met:436528', 'aic:28560',
  'met:436575', 'met:438817', 'aic:80607', 'met:436524', 'met:435868', 'aic:16568', 'met:437394', 'met:437869',
  'aic:64818', 'met:436105', 'met:437654', 'aic:61128', 'met:435621', 'met:436532', 'aic:111442', 'met:438821',
  'met:436838', 'aic:87479', 'met:435844', 'met:437880', 'aic:14655', 'met:437878', 'met:435702', 'aic:16571',
  'met:436819', 'met:437980', 'aic:81558', 'met:44918', 'met:438815', 'met:437879', 'met:438822', 'met:435877',
  'met:437854', 'met:438100', 'met:436526', 'met:436140',
];
function wellKnownFirst(artworks) {
  const rank = new Map(WELL_KNOWN.map((id, i) => [id, i]));
  const of = ({ id }) => rank.get(id) ?? WELL_KNOWN.length;
  return artworks.sort((a, b) => of(a) - of(b));
}

function card(artwork) {
  const item = document.createElement('li');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'card';
  // An older browser has no large view: the card opens the museum's page, or says that it opens nothing.
  const opens = $('viewer').showModal ? 'Show it large' : safeUrl(artwork.page, PAGE_HOSTS) && "See it on the museum's website";
  const cannot = "Can't be shown large in this browser";
  button.disabled = !opens;
  button.setAttribute('aria-label', `${artwork.title}, ${describe(artwork)}. ${opens || cannot}`);
  const image = document.createElement('img');
  const source = safeUrl(artwork.image, IMAGE_HOSTS);
  if (source) image.src = source;
  image.alt = '';
  image.loading = 'lazy';
  image.decoding = 'async';
  image.referrerPolicy = 'no-referrer';
  button.append(image, text('span', artwork.title, 'title'), text('span', describe(artwork), 'meta'));
  if (typeof artwork.kind === 'string' && artwork.kind) button.append(text('span', artwork.kind, 'label'));
  if (!opens) button.append(text('span', cannot, 'meta'));
  button.addEventListener('click', () => open(artwork));
  item.append(button);
  return item;
}

/** Adds the next artworks to the end of the list. */
function showMore(many = BATCH) {
  const from = $('grid').childElementCount;
  $('grid').append(...state.shown.slice(from, from + many).map(card));
  place.keep('artworks', $('grid').childElementCount);
}

/** Endless scrolling: more artworks are added before the end of the list is reached. */
const nearEnd = new IntersectionObserver(
  (entries) => {
    if (!entries.at(-1).isIntersecting || $('grid').childElementCount >= state.shown.length) return;
    showMore();
    // Watching again reports the end once more if it is still near, as on a very tall screen.
    nearEnd.unobserve($('more'));
    nearEnd.observe($('more'));
  },
  { rootMargin: '0px 0px 1200px 0px' },
);

function render(many) {
  $('grid').replaceChildren();
  showMore(many);
  const total = state.shown.length;
  $('count').textContent =
    total === 0 ? 'No artworks match.' : `${total.toLocaleString('en')} artwork${total === 1 ? '' : 's'}`;
  nearEnd.unobserve($('more'));
  nearEnd.observe($('more'));
}

function filter(many = BATCH) {
  const words = normalise($('search').value).split(/\s+/).filter(Boolean);
  const museum = $('museum').value;
  state.shown = state.all.filter(
    (artwork) =>
      (!museum || artwork.museum === museum) &&
      (!state.kind || artwork.kind === state.kind) &&
      words.every((word) => artwork.searchText.includes(word)),
  );
  render(many);
}

/** The filters, the length of the list and the artwork that were on screen before a refresh. */
function returnToArtworks({ kind, artworks, 'field:museum': museum }) {
  if (state.all.some((artwork) => artwork.kind === kind)) state.kind = kind;
  if (state.all.some((artwork) => artwork.museum === museum)) $('museum').value = museum;
  kindButtons();
  filter(Number.isInteger(artworks) ? Math.max(artworks, BATCH) : BATCH);
  if (location.hash !== '#catalogue') return;
  const { open: id } = place.kept();
  const seen = state.all.find((artwork) => artwork.id === id);
  if (seen) open(seen);
}

/** One button per medium in the data, the most common first and "Other" last. */
function kindButtons() {
  const counts = new Map();
  for (const { kind } of state.all) if (typeof kind === 'string' && kind) counts.set(kind, (counts.get(kind) || 0) + 1);
  const kinds = [...counts].sort(([a, x], [b, y]) => (a === 'Other') - (b === 'Other') || y - x);
  const buttons = [['', state.all.length], ...kinds].map(([kind, count]) => {
    const button = text('button', kind || 'All', 'kind');
    button.type = 'button';
    button.append(' ', text('span', `(${count.toLocaleString('en')})`));
    button.setAttribute('aria-pressed', String(kind === state.kind));
    button.addEventListener('click', () => {
      state.kind = kind;
      place.keep('kind', kind);
      for (const other of buttons) other.setAttribute('aria-pressed', String(other === button));
      filter();
      window.scrollTo(0, 0); // the new list starts at its beginning
    });
    return button;
  });
  $('kinds').replaceChildren(...buttons);
  $('kinds').hidden = kinds.length < 2;
}

/** One option per museum in the data; the filter is hidden when there is only one. */
function museumOptions() {
  const museums = [...new Set(state.all.map((artwork) => artwork.museum).filter((name) => typeof name === 'string'))].sort();
  state.museums = museums.length;
  const select = $('museum');
  select.replaceChildren(new Option('All museums', ''), ...museums.map((name) => new Option(name, name)));
  document.querySelectorAll('.museum-filter').forEach((element) => {
    element.hidden = museums.length < 2;
  });
}

let large = null; // the artwork in the large view

/** Shows an artwork large. The arrows step through the list as it is filtered now. */
function open(artwork) {
  const viewer = $('viewer');
  if (!viewer.showModal) { // Safari before 15.4, Firefox before 98: the museum's own page instead
    const page = safeUrl(artwork.page, PAGE_HOSTS);
    if (page) location.assign(page);
    return;
  }
  large = artwork;
  const source = safeUrl(artwork.image, IMAGE_HOSTS);
  const image = $('viewer-image');
  image.removeAttribute('src'); // the picture before must not stand above this title while this one loads
  if (source) image.src = source;
  image.hidden = !source;
  $('viewer-image').alt = `${artwork.title}, by ${artwork.artist || 'an unknown artist'}`;
  $('viewer-title').textContent = artwork.title;
  $('viewer-meta').textContent = [describe(artwork, true), artwork.medium].filter(Boolean).join(' · ');
  const page = safeUrl(artwork.page, PAGE_HOSTS);
  const link = $('viewer-page');
  link.hidden = !page;
  if (page) link.href = page;
  const at = state.shown.indexOf(artwork);
  const [before, after] = [$('viewer-before'), $('viewer-after')];
  const held = document.activeElement;
  before.disabled = at < 1;
  after.disabled = at < 0 || at === state.shown.length - 1;
  $('viewer-place').textContent = at < 0 ? '' : `${(at + 1).toLocaleString('en')} of ${state.shown.length.toLocaleString('en')}`;
  if (!viewer.open) viewer.showModal();
  else {
    $('viewer-spoken').textContent = `${artwork.title}, ${$('viewer-place').textContent}`; // the focus stays on the arrow
    if (held.disabled) $('viewer-close').focus(); // the end of the list: the keyboard stays in the view
  }
  place.keep('open', artwork.id);
}

function step(by) {
  const next = state.shown[state.shown.indexOf(large) + by];
  if (state.shown.includes(large) && next) open(next);
}

const SHA256 = /^[0-9a-f]{64}$/;
const VERSION = /^[0-9]+\.[0-9]+\.[0-9]+$/;

/** "Version 1.0.0 · 31 MB · Android 7 or newer" from android.json, or nothing if it doesn't look right. */
function showAndroid(info) {
  if (!info || !VERSION.test(info.version) || !Number.isInteger(info.size) || !SHA256.test(info.sha256)) return;
  const megabytes = Math.max(1, Math.round(info.size / 1_000_000));
  $('android-details').textContent = `Version ${info.version} · ${megabytes} MB · Android 7 or newer`;
  // VirusTotal files its reports by checksum, so this always opens the report for this exact file.
  $('android-scan').href = `https://www.virustotal.com/gui/file/${info.sha256}`;
  // Shown only after `make android-scan` saved a clean result: before that there may be no report to open.
  const { scanners, flagged } = info.scan ?? {};
  if (!Number.isInteger(scanners) || scanners < 1 || flagged !== 0) return;
  $('android-scan-text').textContent = `VirusTotal: ${scanners} of ${scanners} clean`;
  $('android-scan').hidden = false;
}

async function load(path) {
  // Ask the server whether the copy this browser kept is still current: an old list has no mediums to filter by.
  const response = await fetch(path, { cache: 'no-cache', headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  const body = await response.json();
  if (!Array.isArray(body)) throw new Error(`${path}: not a list`);
  return body;
}

async function loadObject(path) {
  const response = await fetch(path, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

/** The start screen's paintings: famous ones that ArtLens knows. The first is a different one each visit. */
const MET = 'https://images.metmuseum.org/CRDImages/';
const FAMOUS = [
  ['Wheat Field with Cypresses', 'Vincent van Gogh, 1889', 'ep/web-large/DP-42549-001.jpg'],
  ['Under the Wave off Kanagawa', 'Katsushika Hokusai, ca. 1830–32', 'as/web-large/DP141042.jpg'],
  ['The Harvesters', 'Pieter Bruegel the Elder, 1565', 'ep/web-large/DP119115.jpg'],
  ['Young Woman with a Water Pitcher', 'Johannes Vermeer, ca. 1662', 'ep/web-large/DP353257.jpg'],
  ['Irises', 'Vincent van Gogh, 1890', 'ep/web-large/DP346474.jpg'],
  ['View of Toledo', 'El Greco, ca. 1599–1600', 'ep/web-large/DP349564.jpg'],
  ['The Dance Class', 'Edgar Degas, 1874', 'ep/web-large/DP-20101-001.jpg'],
];
let painting = FAMOUS[place.kept().painting] ? place.kept().painting : Math.floor(Math.random() * FAMOUS.length);
let asked = false;

/** Shows a painting once its picture is here; without one, the start screen does without. */
function showPainting() {
  asked = true;
  place.keep('painting', painting);
  const [title, by, file] = FAMOUS[painting];
  const picture = new Image();
  picture.referrerPolicy = 'no-referrer';
  picture.addEventListener('load', () => {
    if (title !== FAMOUS[painting][0]) return; // another was asked for meanwhile
    const seen = document.querySelector('.seen');
    const image = seen.querySelector('img');
    image.referrerPolicy = 'no-referrer';
    image.src = picture.src;
    seen.querySelector('b').textContent = title;
    seen.querySelector('span').textContent = by;
    seen.hidden = false;
  });
  picture.src = MET + file;
}

/** On screens with room to spare, Downloads ends with paintings to scan. A hidden row loads no pictures. */
function showTry() {
  if ($('try').childElementCount || navigator.connection?.saveData) return;
  $('try').append(
    ...FAMOUS.map(([title, by, file]) => {
      const item = document.createElement('li');
      const image = document.createElement('img');
      image.loading = 'lazy';
      image.decoding = 'async';
      image.referrerPolicy = 'no-referrer';
      image.alt = '';
      image.src = MET + file;
      item.append(image, text('b', title), text('span', by));
      return item;
    }),
  );
}

const VIEWS = new Set(['download', 'catalogue', 'updates']);
let artworksAsked = false;

/** After the address changes: marks the open tab, names the page, and loads what the view needs. */
function showView(moved) {
  const id = VIEWS.has(location.hash.slice(1)) ? location.hash.slice(1) : '';
  for (const link of document.querySelectorAll('.board-bar nav a')) {
    if (id && link.getAttribute('href') === `/#${id}`) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  const title = id && $(`${id}-title`).textContent;
  document.title = id ? `${title} · ArtLens` : 'ArtLens — point your phone at a painting';
  if (id === 'catalogue' && !artworksAsked) loadArtworks();
  if (id === 'download') showTry();
  if (id === 'updates') void openReleases();
  if (!id && !asked && !navigator.connection?.saveData) showPainting();
  if (!moved) return;
  $('viewer').close?.();
  if (id === 'catalogue') place.keep('open', null); // closed by leaving: a refresh must not open it again
  if (id === 'updates') place.keepFields(); // which changes to show
  // The filters stay as they are when the artworks are opened again: keep them for this address too.
  if (id === 'catalogue' && state.all.length) {
    place.keepFields();
    place.keep('kind', state.kind);
    place.keep('artworks', $('grid').childElementCount);
  }
  place.back();
  $('main').focus({ preventScroll: true });
}

/** The list is over three megabytes, so it is fetched only when somebody opens the artworks. */
function loadArtworks() {
  artworksAsked = true;
  const before = place.kept(); // another view, with a place of its own, may be open when the list arrives
  load('/data/catalogue.json')
    .then((artworks) => {
      state.all = wellKnownFirst(
        artworks
          .filter((artwork) => artwork && typeof artwork.title === 'string' && typeof artwork.id === 'string')
          .map((artwork) => ({ ...artwork, searchText: normalise(`${artwork.title} ${artwork.artist || ''}`) })),
      );
      museumOptions();
      returnToArtworks(before);
    })
    .catch(() => {
      artworksAsked = false; // opening the artworks again tries again
      $('count').textContent = 'The artworks could not be loaded. Please try again later.';
    });
}

let typing;
function start() {
  showView(false);
  window.addEventListener('hashchange', () => showView(true));
  $('another').addEventListener('click', () => {
    painting = (painting + 1) % FAMOUS.length;
    showPainting();
  });
  $('search').addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(() => filter(), 150);
  });
  $('museum').addEventListener('change', () => filter());
  document.querySelector('.filters').addEventListener('submit', (event) => event.preventDefault());
  $('viewer-close').addEventListener('click', () => $('viewer').close());
  $('viewer-before').addEventListener('click', () => step(-1));
  $('viewer-after').addEventListener('click', () => step(1));
  $('viewer').addEventListener('keydown', (event) => {
    if (event.key === 'ArrowLeft') step(-1);
    if (event.key === 'ArrowRight') step(1);
  });
  $('viewer').addEventListener('close', () => place.keep('open', null));
  $('viewer').addEventListener('click', (event) => {
    if (event.target === $('viewer')) $('viewer').close();
  });

  loadObject('/data/android.json')
    .then(showAndroid)
    .catch(() => {});
}

document.addEventListener('DOMContentLoaded', start);
