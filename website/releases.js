// The Releases view: the newest releases that fit on one screen. They come straight from this project's public
// release list on GitHub, so a new release shows as soon as it is made; /data/updates.json is shown first, and
// stays, with a note above it, if GitHub cannot be reached. The KPI workflow rebuilds that file from CHANGELOG.md
// with every report. Everything is inserted as text, and links are built here, never taken over.
'use strict';

const RELEASES_API = 'https://api.github.com/repos/Kishor-git22/image-regonization/releases?per_page=30';
const RELEASES_PAGE = 'https://github.com/Kishor-git22/image-regonization/releases';
const MOST_RELEASES = 30; // a very tall screen has room for this many
const KINDS = { new: 'Feature', fix: 'Bug fix', improvement: 'Improvement', docs: 'Documentation' };
const SECTIONS = { Features: 'new', 'Bug Fixes': 'fix', Performance: 'improvement', 'Performance Improvements': 'improvement', Documentation: 'docs' };

/** The parts of ArtLens (as our release notes name them) that are in the phone app. */
const APP_PARTS = new Set(['app', 'mobile', 'android', 'ios']);
/** "ai" from "* **ai:** add it" or "ai: add it"; undefined without one. */
const partOf = (line) => /^(?:\*\*)?([a-z0-9_-]+):/.exec(line)?.[1];

/** "* **ai:** add it ([#4](…)) ([1d6cbd7](…))" as "Add it": no scope, issue numbers, commits or links. */
function inShort(line) {
  const plain = line
    .replace(/\*\*/g, '')
    .replace(/,?\s*((closes|refs)\s+)?\(?\[(#\d+|[0-9a-f]{7,40})\]\([^)]*\)\)?/g, '')
    .replace(/\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)/g, '$1')
    .replace(/,?\s*(\(#\d+\)|refs #\d+)/g, '')
    .replace(/^[a-z0-9_-]+:\s+/, '')
    .trim();
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

/** What changed, from the release notes our release tool writes: one line each, repeats left out. */
function changesIn(notes) {
  const changes = new Map();
  let kind;
  for (const whole of String(notes || '').split(/\r?\n/)) {
    const line = whole.slice(0, 1000); // no line of ours is near this long
    const section = /^###\s+(.+?)\s*$/.exec(line);
    if (section) kind = Object.hasOwn(SECTIONS, section[1]) ? SECTIONS[section[1]] : undefined;
    const words = kind && /^\*\s+(.+)$/.exec(line);
    if (!words || !inShort(words[1])) continue;
    const [short, part] = [inShort(words[1]), partOf(words[1])];
    if (!APP_PARTS.has(changes.get(short)?.part)) changes.set(short, { kind, part }); // the same words for the app and another part: the app's count
  }
  return [...changes].map(([words, about]) => ({ ...about, text: words }));
}

/** GitHub's answer in the shape of updates.json; anything unexpected is left out. */
function fromGitHub(answer) {
  if (!Array.isArray(answer)) return [];
  return answer
    .filter((release) => release && !release.draft && !release.prerelease && /^v\d+\.\d+\.\d+$/.test(release.tag_name) && /^\d{4}-\d{2}-\d{2}T/.test(release.published_at))
    .map((release) => ({ version: release.tag_name.slice(1), date: release.published_at.slice(0, 10), changes: changesIn(release.body) }));
}

/** GitHub opens in a new tab, so this page stays open; the arrow and the name say so. */
function githubLink(words, address, name) {
  const link = text('a', `${words} ↗`);
  link.href = address;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.setAttribute('aria-label', `${name} (opens in a new tab)`);
  return link;
}

/** Release 1.58.0, then "Feature – what it is" lines and a link to the rest. */
function releaseItem({ version, changes }) {
  const item = document.createElement('li');
  item.className = 'release';
  const list = document.createElement('ul');
  const said = new Map(); // the same change is listed once, also when only its issue number differs
  for (const { kind, text: words } of Array.isArray(changes) ? changes : []) said.set(inShort(String(words)), kind);
  if (!said.size) said.set('Small improvements behind the scenes.', 'improvement');
  list.append(
    ...[...said].map(([words, kind]) => {
      const line = document.createElement('li');
      line.append(text('b', KINDS[kind] || KINDS.improvement, `kind-${kind}`), ` – ${words}`);
      return line;
    }),
  );
  const address = `${RELEASES_PAGE}/tag/v${encodeURIComponent(version)}`;
  item.append(text('h3', `Release ${version}`), list, githubLink('More on GitHub', address, `More on GitHub about release ${version}`));
  return item;
}

/** One block per date, the newest first, with that day's releases below it. */
function releaseDays(releases) {
  const days = new Map();
  for (const release of releases) days.set(release.date, [...(days.get(release.date) || []), release]);
  return [...days].map(([date, those]) => {
    const day = document.createElement('li');
    const heading = document.createElement('h2');
    const time = text('time', date);
    time.dateTime = date;
    heading.append(time);
    const list = document.createElement('ol');
    list.append(...those.map(releaseItem));
    day.append(heading, list);
    return day;
  });
}

/** Shows as many releases as fit without scrolling, newest first: always one, with fewer lines if it must. */
function fitReleases() {
  if (location.hash !== '#updates') return;
  const days = [...$('releases').children];
  const each = [...$('releases').querySelectorAll('.release')];
  const lines = [...(each[0]?.querySelectorAll('ul > li') ?? [])];
  for (const element of [...days, ...each, ...lines]) element.hidden = false;
  const tooTall = () => document.documentElement.scrollHeight > window.innerHeight;
  for (const last of each.slice(1).reverse()) {
    if (!tooTall()) return;
    last.hidden = true;
    const day = last.parentElement.parentElement;
    day.hidden = !day.querySelector('.release:not([hidden])'); // no date without a release
  }
  for (const last of lines.slice(1).reverse()) {
    if (!tooTall()) return;
    last.hidden = true;
  }
}

/** Only what changed in the phone app, and only the releases that changed it. */
function appOnly(releases) {
  return releases
    .map((release) => ({ ...release, changes: (Array.isArray(release.changes) ? release.changes : []).filter(({ part, text: words }) => APP_PARTS.has(part ?? partOf(String(words)))) }))
    .filter((release) => release.changes.length);
}

let releasesNow; // everything there is to show, whichever changes are chosen
let releasesShown = '';

function showReleases(releases) {
  releasesNow = releases;
  const app = document.querySelector('input[name="changes"]:checked').value === 'app';
  const newest = (app ? appOnly(releases) : releases).slice(0, MOST_RELEASES);
  const same = JSON.stringify([app, newest]);
  if (same === releasesShown) return;
  releasesShown = same;
  $('releases').replaceChildren(...(newest.length ? releaseDays(newest) : [text('li', app ? 'The newest releases changed nothing in the app.' : 'No releases yet.')]));
  fitReleases();
}

/** Says when GitHub gave no answer, so nobody takes the list below for the newest one. */
function mayBeOld(old) {
  $('releases-old').textContent = old && releasesShown ? "GitHub isn't answering right now, so this list may be missing the newest releases." : '';
  fitReleases();
}

let opened = 0;

/** Each time the view opens: what this site has saved, then what GitHub has now. */
async function openReleases() {
  const mine = ++opened;
  fitReleases();
  if (!releasesShown) {
    await load('/data/updates.json')
      .then(showReleases)
      .catch(() => $('releases').replaceChildren(text('li', 'The releases could not be loaded. See them on GitHub.')));
  }
  let releases = [];
  try {
    const response = await fetch(RELEASES_API, {
      headers: { Accept: 'application/vnd.github+json' },
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      signal: AbortSignal.timeout(8000),
    });
    if (response.ok) releases = fromGitHub(await response.json());
  } catch {
    // Offline, or too many visits from this network in an hour: the saved list stays.
  }
  if (releases.length) {
    showReleases(releases);
    mayBeOld(false);
  } else if (mine === opened) mayBeOld(true); // a slow earlier visit never marks a newer answer as old
}

window.addEventListener('resize', fitReleases);
for (const input of document.querySelectorAll('input[name="changes"]')) input.addEventListener('change', () => releasesNow && showReleases(releasesNow));
