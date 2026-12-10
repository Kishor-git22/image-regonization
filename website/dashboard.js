// ArtLens public dashboard (#300). Reads /data/kpi.json (aggregate KPIs only) and draws plain SVG
// charts. Every value is inserted as text or as an SVG attribute, never as HTML.
'use strict';

const SVG = 'http://www.w3.org/2000/svg';
const DAY = 86400000;
const W = 640;
const H = 220;
const PAD = { left: 48, right: 12, top: 12, bottom: 28 };
const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
  if (text !== undefined) node.textContent = text;
  return node;
}

function html(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const time = (date) => Date.parse(`${date}T00:00:00Z`);
const finite = (value) => typeof value === 'number' && Number.isFinite(value);

/** Rows on or after `days` before `end`; all rows when days is 'all'. */
function within(rows, days, end) {
  if (days === 'all') return rows;
  const start = end - (Number(days) - 1) * DAY;
  return rows.filter((row) => time(row.date) >= start);
}

/** A line chart: one polyline per series, release markers as dashed lines. */
function chart(container, label, rows, series, releases, format, ceiling = Infinity) {
  container.replaceChildren();
  const has = (s, row) => finite(row[s.key]) && (!s.source || (row.source || 'other') === s.source);
  const points = rows.filter((row) => series.some((s) => has(s, row)));
  if (!points.length) {
    container.append(html('p', 'No figures in this time range.', 'hint'));
    return;
  }
  const xs = points.map((row) => time(row.date));
  const lo = Math.min(...xs);
  const hi = Math.max(...xs);
  const values = points.flatMap((row) => series.filter((s) => has(s, row)).map((s) => row[s.key]));
  const top = Math.min(Math.max(...values) * 1.1, ceiling) || 1;
  const x = (t) => PAD.left + (hi === lo ? (W - PAD.left - PAD.right) / 2 : ((t - lo) / (hi - lo)) * (W - PAD.left - PAD.right));
  const y = (v) => H - PAD.bottom - (v / top) * (H - PAD.top - PAD.bottom);

  const summary = series
    .map((s) => {
      const own = points.filter((row) => has(s, row));
      return own.length ? `${s.name}: ${format(own[0][s.key])} on ${own[0].date}, ${format(own.at(-1)[s.key])} on ${own.at(-1).date}` : '';
    })
    .filter(Boolean)
    .join('; ');
  const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `${label}. ${summary}`, class: 'chart' });
  for (const share of [0, 0.5, 1]) {
    const v = top * share;
    svg.append(el('line', { x1: PAD.left, x2: W - PAD.right, y1: y(v), y2: y(v), class: 'grid' }));
    svg.append(el('text', { x: PAD.left - 6, y: y(v) + 4, 'text-anchor': 'end', class: 'axis' }, format(v)));
  }
  for (const release of releases) {
    const t = time(release.date);
    if (t < lo || t > hi) continue;
    const line = el('line', { x1: x(t), x2: x(t), y1: PAD.top, y2: H - PAD.bottom, class: 'release' });
    line.append(el('title', {}, `${release.tag} (${release.date})`));
    svg.append(line);
  }
  for (const s of series) {
    // One point per day: the day's last figure, so same-day rows do not zigzag on one x. The
    // tooltip says how many other figures that day has.
    const day = new Map();
    for (const row of points.filter((r) => has(s, r))) day.set(row.date, { row, runs: (day.get(row.date)?.runs || 0) + 1 });
    const own = [...day.values()].map(({ row, runs }) => (runs > 1 ? { ...row, more: runs - 1 } : row));
    if (!own.length) continue;
    svg.append(el('polyline', { points: own.map((row) => `${x(time(row.date))},${y(row[s.key])}`).join(' '), class: `line ${s.className}` }));
    for (const row of own) {
      const dot = el('circle', { cx: x(time(row.date)), cy: y(row[s.key]), r: 3.5, class: `dot ${s.className}` });
      dot.append(el('title', {}, `${row.date}: ${s.name} ${format(row[s.key])}${row.note ? ` (${row.note})` : ''}${row.more ? ` (+${row.more} more that day)` : ''}`));
      svg.append(dot);
    }
  }
  svg.append(el('text', { x: PAD.left, y: H - 8, class: 'axis' }, points[0].date));
  svg.append(el('text', { x: W - PAD.right, y: H - 8, 'text-anchor': 'end', class: 'axis' }, points[points.length - 1].date));
  container.append(svg);
  const legend = html('p', undefined, 'legend');
  for (const s of series) legend.append(html('span', s.name, `key ${s.className}`));
  container.append(legend);
}

function tile(label, value, note) {
  const box = html('div', undefined, 'tile');
  box.append(html('p', label, 'tile-label'), html('p', value, 'tile-value'));
  if (note) box.append(html('p', note, 'hint'));
  return box;
}

function last(rows, key) {
  for (let i = rows.length - 1; i >= 0; i -= 1) if (finite(rows[i][key])) return rows[i];
  return null;
}

const ms = (v) => `${Math.round(v)} ms`;
const percent = (v) => `${Math.round(v * 100)}%`;
const count = (v) => Math.round(v).toLocaleString('en');

const SOURCES = { phone: ['phone scans', 's1'], eval: ['test runs', 's2'], demo: ['demo', 's3'] };

/** One line per kind of measurement in the data; a kind not named above still gets its own line. */
function speedSeries(rows) {
  const kinds = [...new Set(rows.map((row) => row.source || 'other'))];
  kinds.sort((a, b) => (a in SOURCES ? Object.keys(SOURCES).indexOf(a) : 9) - (b in SOURCES ? Object.keys(SOURCES).indexOf(b) : 9));
  return kinds.map((kind) => {
    const [name, className] = SOURCES[kind] || [kind, 's3'];
    return { key: 'all_p50_ms', source: kind, name, className };
  });
}

function draw(data, days) {
  const end = time(String(data.generated || '').slice(0, 10)) || Date.now();
  const speed = within(data.speed || [], days, end).map((row) => ({
    ...row,
    note: [finite(row.scans) ? `${row.scans} scans` : '', finite(row.all_p95_ms) ? `p95 ${ms(row.all_p95_ms)}` : '', row.what_changed]
      .filter(Boolean)
      .join(', '),
  }));
  const recall = within(data.recognition || [], days, end).map((row) => ({ ...row, note: row.stage }));
  const tests = within(data.tests || [], days, end);
  const releases = within(data.releases || [], days, end);

  const fast = last((data.speed || []).filter((row) => row.source === 'phone'), 'all_p50_ms');
  const sure = last(data.recognition || [], 'recall_overall');
  const suite = last(data.tests || [], 'test_functions');
  const newest = (data.releases || []).at(-1);
  $('tiles').replaceChildren(
    tile('Scan time on a phone (median)', fast ? ms(fast.all_p50_ms) : '–', fast ? `on ${fast.date}` : undefined),
    tile('Recognised (recall)', sure ? percent(sure.recall_overall) : '–', sure ? `on ${sure.date}` : undefined),
    tile('Automated tests', suite ? count(suite.test_functions) : '–', suite ? `on ${suite.date}` : undefined),
    tile('Latest release', newest ? newest.tag : '–', newest ? `on ${newest.date}` : undefined),
  );

  chart($('speed-chart'), 'Median scan time in milliseconds over time', speed, speedSeries(data.speed || []), releases, ms);
  chart($('recall-chart'), 'Recall over time', recall, [{ key: 'recall_overall', name: 'recall', className: 's1' }], releases, percent, 1);
  chart($('tests-chart'), 'Automated tests over time', tests, [{ key: 'test_functions', name: 'tests', className: 's1' }], releases, count);

  const list = $('releases');
  list.replaceChildren();
  const recent = releases.slice(-10).reverse();
  if (!recent.length) list.append(html('li', 'No releases in this time range.'));
  for (const release of recent) {
    const item = html('li');
    item.append(html('b', release.tag), document.createTextNode(` · ${release.date}`));
    list.append(item);
  }
}

async function start() {
  const status = $('dash-status');
  let data;
  try {
    const response = await fetch('/data/kpi.json', { cache: 'no-cache' });
    if (!response.ok) throw new Error(String(response.status));
    data = await response.json();
  } catch {
    status.textContent = 'The dashboard figures could not be loaded. Please try again later.';
    return;
  }
  const picked = () => document.querySelector('input[name="range"]:checked').value;
  for (const input of document.querySelectorAll('input[name="range"]')) input.addEventListener('change', () => draw(data, picked()));
  draw(data, picked());
  status.textContent = `Updated ${String(data.generated || '').slice(0, 10) || 'recently'}`;
}

if (typeof document !== 'undefined') start();
