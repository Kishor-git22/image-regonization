// The dashboard's Server status (#374): what Better Stack, the outside uptime service, says about the
// ArtLens server. Read once per visit from its public status page. Everything from it is inserted as text,
// and an answer that can't be understood is never shown as "Working".
'use strict';

const UPTIME_API = 'https://artlens.betteruptime.com/index.json';
const UPTIME_STATES = { operational: ['Working', 'good'], degraded: ['Partly working', 'bad'], downtime: ['Not working', 'bad'], maintenance: ['Being updated', ''] };
const longDay = (date) => new Date(dayStart(date)).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

/**
 * The share of time the server was up and the first day it covers, or null when it can't be told.
 * Better Stack's own figure counts from its first check. That is certain only while the days it lists begin
 * before that check; once every listed day was checked, the share is worked out from those days.
 */
function uptime(api) {
  const days = Array.isArray(api.status_history) ? api.status_history : [];
  if (!days.every((day) => /^\d{4}-\d{2}-\d{2}$/.test(day?.day) && dayStart(day.day) && typeof day.status === 'string')) return null;
  const checked = days.filter((day) => day.status !== 'not_monitored');
  if (!checked.length) return null;
  let share = api.availability;
  if (checked[0] === days[0]) {
    const total = checked.reduce((sum, day) => sum + Math.max(0, Math.min(DAY, Date.now() - dayStart(day.day))), 0);
    share = 1 - (checked.reduce((sum, day) => sum + day.downtime_duration, 0) * 1000) / total;
  }
  return finite(share) && share >= 0 && share <= 1 ? { share, since: checked[0].day } : null;
}

function drawUptime(state = ['–', ''], up = null) {
  $('uptime-tiles').replaceChildren(
    stat('Right now', state[0], undefined, { tone: state[1] }),
    // Rounded down, so 100% always means never down.
    stat('Uptime', up ? `${(Math.floor(up.share * 1000) / 10).toFixed(1)}%` : '–', up ? `since ${longDay(up.since)}` : undefined),
  );
}

async function showUptime() {
  const note = $('uptime-note');
  try {
    const response = await fetch(UPTIME_API, { mode: 'cors', credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(8000) });
    if (!response.ok) throw new Error(String(response.status));
    const { included } = await response.json();
    const api = included.find((part) => part?.type === 'status_page_resource').attributes;
    // A status that is no longer updated says nothing about right now.
    if (typeof api.status !== 'string' || !Object.hasOwn(UPTIME_STATES, api.status) || api.status_not_updated_since) throw new Error('no status');
    drawUptime(UPTIME_STATES[api.status], uptime(api));
    note.textContent = `Checked from outside by Better Stack, every few minutes. Read at ${new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}.`;
  } catch {
    drawUptime();
    note.textContent = "The status can't be read right now, so we can't say here whether the server works. The full status page may tell you.";
    note.classList.add('warn');
  }
}

drawUptime();
void showUptime();
