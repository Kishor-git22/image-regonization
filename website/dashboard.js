// ArtLens public dashboard (#300, #429). Reads /data/kpi.json (aggregate KPIs only); charts.js draws.
'use strict';

const ms = (v) => `${Math.round(v)} ms`;
const percent = (v) => `${Math.round(v * 100)}%`;
const count = (v) => Math.round(v).toLocaleString('en');
const SOURCES = { phone: ['Phone scans', 1], eval: ['Test runs', 2], demo: ['Demo', 3] };

/** Rows with their moment (t) and iteration (n, their place in the full history), oldest first. */
function numbered(rows) {
  return (rows || []).map((row) => ({ ...row, t: moment(row) })).sort((a, b) => a.t - b.t).map((row, i) => ({ ...row, n: i + 1 }));
}

/** Rows on or after `days` before `end`; all rows when days is 'all'. */
function within(rows, days, end) {
  return days === 'all' ? rows : rows.filter((row) => row.t >= end - (Number(days) - 1) * DAY);
}

/** One line from a column; rows at the same moment give one point, the later figure. */
function line(name, color, rows, key, note = () => '') {
  const points = new Map();
  for (const row of rows) if (finite(row[key])) points.set(row.t, { t: row.t, n: row.n, value: row[key], note: note(row) });
  return { name, color, points: [...points.values()] };
}

/** One line per kind of measurement; a kind not named above still gets its own line. */
function bySource(rows, all, key, note) {
  const kinds = [...new Set([...Object.keys(SOURCES), ...all.map((row) => row.source || 'other')])];
  return kinds.map((kind, i) => line(SOURCES[kind]?.[0] || kind, Math.min(i + 1, 8), rows.filter((row) => (row.source || 'other') === kind), key, note));
}

function last(rows, key) {
  return rows.filter((row) => finite(row[key])).at(-1);
}

function draw(data) {
  const [days, axis] = [picked('range'), picked('axis')];
  const end = dayStart(String(data.generated || '').slice(0, 10)) || Date.now();
  const all = Object.fromEntries(['speed', 'recognition', 'tests', 'releases'].map((name) => [name, numbered(data[name])]));
  const { speed, recognition, tests, releases } = Object.fromEntries(Object.entries(all).map(([name, rows]) => [name, within(rows, days, end)]));

  const phone = all.speed.filter((row) => row.source === 'phone');
  const [fast, sure, wrong, suite] = [last(phone, 'all_p50_ms'), last(all.recognition, 'recall_overall'), last(all.recognition, 'false_matches'), last(all.tests, 'test_functions')];
  const newest = all.releases.at(-1);
  const on = (row) => (row ? `on ${row.date}` : undefined);
  const trend = (rows, key) => rows.map((row) => row[key]).filter(finite);
  $('tiles').replaceChildren(
    stat('Recognised (recall)', sure ? percent(sure.recall_overall) : '–', on(sure), { trend: trend(all.recognition, 'recall_overall'), tone: 'good' }),
    stat('Wrong matches, last test', wrong ? count(wrong.false_matches) : '–', on(wrong), { trend: trend(all.recognition, 'false_matches'), tone: wrong?.false_matches ? 'bad' : 'good' }),
    stat('Scan time on a phone (median)', fast ? ms(fast.all_p50_ms) : '–', on(fast), { trend: trend(phone, 'all_p50_ms') }),
    stat('Automated tests', suite ? count(suite.test_functions) : '–', on(suite), { trend: trend(all.tests, 'test_functions') }),
    stat('Latest release', newest ? newest.tag : '–', on(newest)),
  );

  const stage = (row) => [row.stage, finite(row.queries) ? `${row.queries} photos` : ''].filter(Boolean).join(', ');
  const scans = (row) => [finite(row.scans) ? `${row.scans} scans` : '', row.what_changed].filter(Boolean).join(', ');
  const graph = (id, options) => lineGraph($(id), { axis, releases, ...options });
  graph('recall-chart', { label: 'Recall over time', format: percent, ceiling: 1, series: [line('Recall', 1, recognition, 'recall_overall', stage)] });
  graph('views-chart', {
    label: 'Recall per photo type over time',
    format: percent,
    ceiling: 1,
    series: Object.entries(VIEWS).map(([view, name], i) => line(name, i + 1, recognition, `recall_${view}`)),
  });
  graph('speed-chart', { label: 'Median scan time in milliseconds over time', format: ms, series: bySource(speed, all.speed, 'all_p50_ms', scans) });
  graph('slow-chart', { label: 'Slowest 5% of scans in milliseconds over time', format: ms, series: bySource(speed, all.speed, 'all_p95_ms', scans) });
  graph('wrong-chart', { label: 'Wrong matches over time', format: count, whole: true, series: [line('Wrong matches', 8, recognition, 'false_matches', stage)] });
  graph('tests-chart', { label: 'Automated tests over time', format: count, whole: true, word: 'Day', series: [line('Tests', 6, tests, 'test_functions')] });

  const recent = releases.slice(-10).reverse();
  $('releases').replaceChildren(
    ...(recent.length ? recent : [null]).map((release) => {
      const item = html('li', release ? undefined : 'No releases in this time range.');
      if (release) item.append(html('b', release.tag), document.createTextNode(` · ${release.date}`));
      return item;
    }),
  );
}

/** The short model comparison; /models has the details. */
function drawModels(models) {
  $('models-table').replaceChildren(
    models.length
      ? table(
          'Models under test',
          ['Model', 'Recognised', 'Wrong matches', 'Against the current model'],
          models.map((m) => [m.label, m.evaluation ? `${((m.evaluation.right / m.evaluation.photos) * 100).toFixed(1)}%` : '–', m.evaluation ? String(m.evaluation.wrong) : '–', verdict(m)]),
        )
      : html('p', 'No models to compare yet.', 'hint'),
  );
}

async function start() {
  const status = $('dash-status');
  const data = await loadKpi(status, 'The dashboard figures could not be loaded. Please try again later.');
  if (!data) return;
  onPick(['range', 'axis'], () => draw(data));
  draw(data);
  drawModels(data.models || []);
  status.textContent = updated(data);
}

void start();
