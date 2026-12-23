// The dashboard's Live section (#430): today's totals from the API's public /live, asked for every
// 30 seconds while the page is on screen. Everything from the API is inserted as text.
'use strict';

const LIVE_API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech/live';
const LIVE_EVERY = 30000;
const LIVE_TIMEOUT = 10000;
const timeOfDay = (at) => new Date(at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

let liveTimer;
let liveAsking = false;
let liveSeen = ''; // when the figures on screen were worked out
let liveEnds = Infinity; // when their day is over, so they are no longer today's
let liveDown = false;

function drawLive(data = {}) {
  const least = finite(data.min_scans) && data.scans < data.min_scans ? `Shown from ${data.min_scans} scans` : undefined;
  const figure = (value, format) => (finite(value) ? format(value) : '–');
  const whole = (value) => Math.round(value).toLocaleString('en');
  const model = data.model && typeof data.model.name === 'string' ? data.model : null;
  $('live-empty').hidden = data.scans !== 0;
  // A refresh must not take the keyboard away from the "i" it is on.
  const held = [...$('live-tiles').querySelectorAll('.info')].indexOf(document.activeElement);
  const open = told !== null;
  $('live-tiles').replaceChildren(
    stat('Scans today', figure(data.scans, whole), data.since ? `since ${timeOfDay(data.since)} your time` : undefined),
    stat('Matched', figure(data.match_rate, (v) => `${Math.round(v * 100)}%`), least),
    stat('Median scan', figure(data.p50_ms, seconds), least),
    stat('Slowest 5% (p95)', figure(data.p95_ms, seconds), least),
    stat('Scans that failed', figure(data.errors, whole), undefined, { tone: data.errors ? 'bad' : '' }),
    stat('Model in use', model ? 'ArtLens Logic' : '–', model ? `${model.name}, version ${model.version}` : undefined),
  );
  if (held >= 0) {
    $('live-tiles').querySelectorAll('.info')[held].focus({ preventScroll: true });
    if (!open) hush(); // closed with Escape
  }
}

/** Tells screen readers only when the numbers stop or come back, not every 30 seconds. */
function sayLive(down) {
  if (down !== liveDown) $('live-spoken').textContent = down ? "The live numbers can't be reached right now." : 'The live numbers are back.';
  liveDown = down;
}

async function refreshLive() {
  if (liveAsking) return;
  clearTimeout(liveTimer);
  liveAsking = true;
  const status = $('live-status');
  try {
    const response = await fetch(LIVE_API, { mode: 'cors', credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(LIVE_TIMEOUT) });
    if (!response.ok) throw new Error(String(response.status));
    const data = await response.json();
    if (!finite(data?.scans) || !Date.parse(data.updated_at)) throw new Error('not live figures');
    drawLive(data);
    liveSeen = new Date(data.updated_at).toLocaleTimeString('en-GB');
    status.textContent = `Last updated at ${liveSeen}. Refreshes every 30 seconds.`;
    status.classList.remove('warn');
    $('live-title').classList.add('on');
    liveEnds = Date.parse(data.since) + DAY || Infinity;
    sayLive(false);
  } catch {
    if (Date.now() >= liveEnds) {
      drawLive();
      liveSeen = '';
    }
    status.textContent = `The live numbers can't be reached right now. ${liveSeen ? `These are from ${liveSeen}. ` : ''}Trying again every 30 seconds.`;
    status.classList.add('warn');
    $('live-title').classList.remove('on');
    sayLive(true);
  } finally {
    liveAsking = false;
    if (!document.hidden) liveTimer = setTimeout(refreshLive, LIVE_EVERY);
  }
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(liveTimer);
  else void refreshLive();
});
drawLive();
void refreshLive();
