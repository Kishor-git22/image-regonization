// ArtLens website (#273). Everything from the data files is inserted as text (textContent),
// never as HTML, and links are only followed to the museums' own https sites.
'use strict';

const PAGE_SIZE = 48;
const PAGE_HOSTS = new Set(['www.metmuseum.org']);
const IMAGE_HOSTS = new Set(['images.metmuseum.org']);

const state = { all: [], shown: [], page: 0 };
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

function describe(artwork) {
  return [artwork.artist || 'Unknown artist', artwork.date, artwork.museum].filter(Boolean).join(' · ');
}

function card(artwork) {
  const item = document.createElement('li');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'card';
  button.setAttribute('aria-label', `${artwork.title}, ${describe(artwork)}. Show it large`);
  const image = document.createElement('img');
  const source = safeUrl(artwork.image, IMAGE_HOSTS);
  if (source) image.src = source;
  image.alt = '';
  image.loading = 'lazy';
  image.decoding = 'async';
  image.referrerPolicy = 'no-referrer';
  button.append(image, text('span', artwork.title, 'title'), text('span', describe(artwork), 'meta'));
  button.addEventListener('click', () => open(artwork));
  item.append(button);
  return item;
}

function render() {
  const pages = Math.max(1, Math.ceil(state.shown.length / PAGE_SIZE));
  state.page = Math.min(state.page, pages - 1);
  const start = state.page * PAGE_SIZE;
  $('grid').replaceChildren(...state.shown.slice(start, start + PAGE_SIZE).map(card));
  const total = state.shown.length;
  $('count').textContent =
    total === 0 ? 'No artworks match.' : `${total.toLocaleString('en')} artwork${total === 1 ? '' : 's'}`;
  $('page').textContent = `Page ${state.page + 1} of ${pages}`;
  $('prev').disabled = state.page === 0;
  $('next').disabled = state.page >= pages - 1;
}

function filter() {
  const words = normalise($('search').value).split(/\s+/).filter(Boolean);
  const museum = $('museum').value;
  state.shown = state.all.filter(
    (artwork) => (!museum || artwork.museum === museum) && words.every((word) => artwork.searchText.includes(word)),
  );
  state.page = 0;
  render();
}

/** One option per museum in the data; the filter is hidden when there is only one. */
function museumOptions() {
  const museums = [...new Set(state.all.map((artwork) => artwork.museum).filter((name) => typeof name === 'string'))].sort();
  const select = $('museum');
  select.replaceChildren(new Option('All museums', ''), ...museums.map((name) => new Option(name, name)));
  document.querySelectorAll('.museum-filter').forEach((element) => {
    element.hidden = museums.length < 2;
  });
}

function open(artwork) {
  const viewer = $('viewer');
  const source = safeUrl(artwork.image, IMAGE_HOSTS);
  const image = $('viewer-image');
  if (source) image.src = source;
  else image.removeAttribute('src');
  image.hidden = !source;
  $('viewer-image').alt = `${artwork.title}, by ${artwork.artist || 'an unknown artist'}`;
  $('viewer-title').textContent = artwork.title;
  $('viewer-meta').textContent = describe(artwork);
  const page = safeUrl(artwork.page, PAGE_HOSTS);
  const link = $('viewer-page');
  link.hidden = !page;
  if (page) link.href = page;
  viewer.showModal();
}

function showReleases(releases) {
  const list = $('releases');
  if (!releases.length) {
    list.replaceChildren(text('li', 'No updates yet.'));
    return;
  }
  list.replaceChildren(
    ...releases.map((release) => {
      const item = document.createElement('li');
      const heading = document.createElement('h3');
      heading.append(text('span', `Version ${release.version}`), text('time', release.date, 'date'));
      heading.querySelector('time').dateTime = release.date;
      const changes = document.createElement('ul');
      const listed = Array.isArray(release.changes) ? release.changes : [];
      const shown = listed.length ? listed : [{ kind: 'new', text: 'Small improvements behind the scenes.' }];
      changes.append(
        ...shown.map((change) => {
          const line = document.createElement('li');
          line.append(text('span', change.kind === 'fix' ? 'Fixed' : 'New', `tag ${change.kind === 'fix' ? 'fix' : 'new'}`), text('span', change.text));
          return line;
        }),
      );
      item.append(heading, changes);
      return item;
    }),
  );
}

const SHA256 = /^[0-9a-f]{64}$/;
const VERSION = /^[0-9]+\.[0-9]+\.[0-9]+$/;

/** "Version 1.0.0 · 31 MB · SHA-256 …" from android.json, or nothing if it doesn't look right. */
function showAndroid(info) {
  if (!info || !VERSION.test(info.version) || !Number.isInteger(info.size) || !SHA256.test(info.sha256)) return;
  const megabytes = Math.max(1, Math.round(info.size / 1_000_000));
  $('android-details').textContent = `Version ${info.version} · ${megabytes} MB · SHA-256 ${info.sha256}`;
}

const MIN_IOS = /^\d{1,2}(\.\d{1,2}){0,2}$/;

/** "Version 1.0.0 · 45 MB · iOS 16.4 or newer · SHA-256 …" from ios.json, or nothing if it doesn't look right. */
function showIos(info) {
  if (!info || !VERSION.test(info.version) || !Number.isInteger(info.size) || info.size <= 0 || !SHA256.test(info.sha256)) return;
  if (typeof info.min_ios !== 'string' || !MIN_IOS.test(info.min_ios)) return;
  const megabytes = Math.max(1, Math.round(info.size / 1_000_000));
  $('ios-details').textContent = `Version ${info.version} · ${megabytes} MB · iOS ${info.min_ios} or newer · SHA-256 ${info.sha256}`;
}

async function load(path) {
  const response = await fetch(path, { headers: { Accept: 'application/json' } });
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

let typing;
function start() {
  $('search').addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(filter, 150);
  });
  $('museum').addEventListener('change', filter);
  $('prev').addEventListener('click', () => {
    state.page -= 1;
    render();
    $('catalogue').scrollIntoView();
  });
  $('next').addEventListener('click', () => {
    state.page += 1;
    render();
    $('catalogue').scrollIntoView();
  });
  document.querySelector('.filters').addEventListener('submit', (event) => event.preventDefault());
  $('viewer-close').addEventListener('click', () => $('viewer').close());
  $('viewer').addEventListener('click', (event) => {
    if (event.target === $('viewer')) $('viewer').close();
  });

  load('/data/catalogue.json')
    .then((artworks) => {
      state.all = artworks
        .filter((artwork) => artwork && typeof artwork.title === 'string' && typeof artwork.id === 'string')
        .map((artwork) => ({ ...artwork, searchText: normalise(`${artwork.title} ${artwork.artist || ''}`) }));
      museumOptions();
      filter();
    })
    .catch(() => {
      $('count').textContent = 'The artworks could not be loaded. Please try again later.';
    });
  loadObject('/data/android.json')
    .then(showAndroid)
    .catch(() => {});
  loadObject('/data/ios.json')
    .then(showIos)
    .catch(() => {});
  load('/data/updates.json')
    .then(showReleases)
    .catch(() => $('releases').replaceChildren(text('li', 'Updates could not be loaded.')));
}

document.addEventListener('DOMContentLoaded', start);
