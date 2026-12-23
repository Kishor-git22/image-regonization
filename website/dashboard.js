// ArtLens public dashboard (#300, #429). Reads /data/kpi.json (aggregate KPIs only); charts.js and averages.js draw.
'use strict';

const percent = (v) => `${Math.round(v * 100)}%`;
const count = (v) => Math.round(v).toLocaleString('en');
const SOURCES = { phone: ['Phone scans', 1], eval: ['Test runs', 2], demo: ['Demo', 3] };

/** Rows with their moment (t) and iteration (n, their place in the full history), oldest first. */
function numbered(rows) {
  return (rows || []).map((row) => ({ ...row, t: moment(row) })).sort((a, b) => a.t - b.t).map((row, i) => ({ ...row, n: i + 1 }));
}

/** Rows from the start of day `from` to the end of day `to` (UTC, like the graphs). */
function within(rows, from, to) {
  return rows.filter((row) => row.t >= dayStart(from) && row.t < dayStart(to) + DAY);
}

/** Says what is wrong with the dates, or clears the message. True when they can be used. */
function datesFit() {
  const [from, to] = [$('from'), $('to')];
  const inside = from.checkValidity() && to.checkValidity();
  const fits = inside && from.value <= to.value;
  $('dates-error').textContent = fits ? '' : inside ? 'The From date must not be after the To date.' : `Choose dates from ${from.min} to ${to.max}.`;
  for (const input of [from, to]) input.setAttribute('aria-invalid', String(inside ? !fits : !input.checkValidity()));
  return fits;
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

let shown; // the last dates that worked: the graphs keep them while the boxes hold unusable ones

function draw(data) {
  if (datesFit()) shown = [$('from').value, $('to').value];
  if (!shown) return;
  const axis = picked('axis');
  const all = Object.fromEntries(['speed', 'recognition', 'tests', 'releases'].map((name) => [name, numbered(data[name])]));
  const { speed, recognition, tests, releases } = Object.fromEntries(Object.entries(all).map(([name, rows]) => [name, within(rows, ...shown)]));

  const phone = all.speed.filter((row) => row.source === 'phone');
  const [fast, sure, wrong, suite] = [last(phone, 'all_p50_ms'), last(all.recognition, 'recall_overall'), last(all.recognition, 'false_matches'), last(all.tests, 'test_functions')];
  const newest = all.releases.at(-1);
  const on = (row) => (row ? `on ${row.date}` : undefined);
  const trend = (rows, key) => rows.map((row) => row[key]).filter(finite);
  $('tiles').replaceChildren(
    stat('Recognised (recall)', sure ? percent(sure.recall_overall) : '–', on(sure), { trend: trend(all.recognition, 'recall_overall') }),
    stat('Wrong matches, last test', wrong ? count(wrong.false_matches) : '–', on(wrong), { trend: trend(all.recognition, 'false_matches'), tone: wrong?.false_matches ? 'bad' : '' }),
    stat('Scan time on a phone (median)', fast ? seconds(fast.all_p50_ms) : '–', on(fast), { trend: trend(phone, 'all_p50_ms') }),
    stat('Automated tests', suite ? count(suite.test_functions) : '–', on(suite), { trend: trend(all.tests, 'test_functions') }),
    stat('Latest release', newest ? newest.tag : '–', on(newest)),
  );

  const stage = (row) => [row.stage, finite(row.queries) ? `${row.queries} photos` : ''].filter(Boolean).join(', ');
  const scans = (row) => [finite(row.scans) ? `${row.scans} scans` : '', row.what_changed].filter(Boolean).join(', ');
  const graph = (id, options) => lineGraph($(id), { axis, releases, ...options });
  graph('recall-chart', { up: 'Photos recognised (%)', about: { what: 'How many test photos ArtLens recognises.', up: 'share of photos recognised. Higher is better.', point: 'one test run' }, label: 'Recall over time', format: percent, ceiling: 1, series: [line('Recall', 1, recognition, 'recall_overall', stage)] });
  graph('views-chart', { up: 'Photos recognised (%)', about: { what: 'How well each type of photo is recognised. Cluttered is a small artwork in a busy scene; old camera is a poor photo.', up: 'share of photos recognised. Higher is better.', point: 'one test run' },
    label: 'Recall per photo type over time',
    format: percent,
    ceiling: 1,
    series: Object.entries(VIEWS).map(([view, name], i) => line(name, i + 1, recognition, `recall_${view}`)),
  });
  graph('speed-chart', { up: 'Seconds per scan', about: { what: 'The middle scan time: half the scans were faster, half slower. Test runs are prepared photos scanned by a program.', up: 'seconds per scan. Lower is better.', point: 'one test' }, label: 'Median scan time in seconds over time', format: seconds, series: bySource(speed, all.speed, 'all_p50_ms', scans) });
  graph('slow-chart', { up: 'Seconds per scan', about: { what: '95 of every 100 scans finished within this time.', up: 'seconds per scan. Lower is better.', point: 'one test' }, label: 'Slowest 5% of scans in seconds over time', format: seconds, series: bySource(speed, all.speed, 'all_p95_ms', scans) });
  graph('wrong-chart', { up: 'Wrong matches', about: { what: 'How often a test named the wrong artwork.', up: 'wrong matches. 0 is best.', point: 'one test run' }, label: 'Wrong matches over time', format: count, whole: true, series: [line('Wrong matches', 8, recognition, 'false_matches', stage)] });
  graph('tests-chart', { up: 'Number of tests', label: 'Automated tests over time', format: count, whole: true, word: 'Day', series: [line('Tests', 6, tests, 'test_functions')] });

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
          ['Model', 'Recognised', 'Wrong matches', 'Scan time (median)', 'Against ArtLens Logic'],
          models.map((m) => [m.label, m.evaluation ? `${((m.evaluation.right / m.evaluation.photos) * 100).toFixed(1)}%` : '–', m.evaluation ? String(m.evaluation.wrong) : '–', m.timing ? seconds(m.timing.p50_ms) : '–', verdict(m)]),
        )
      : html('p', 'No models to compare yet.', 'hint'),
  );
}

async function start() {
  const status = $('dash-status');
  const data = await loadKpi(status, 'The dashboard figures could not be loaded. Please try again later.');
  if (!data) return;
  const newest = dayStart(String(data.generated || '').slice(0, 10)) || Date.now();
  for (const id of ['from', 'to']) {
    $(id).max = new Date(newest).toISOString().slice(0, 10);
    $(id).addEventListener('change', () => {
      // Typing a year passes through 0002, 0020 and 0202: wait for all four digits.
      if ($(id).value && $(id).value < '1000') return;
      draw(data);
    });
  }
  // Everything, until the reader picks other dates; the ones picked before a refresh are already in the boxes.
  $('from').value ||= $('from').min;
  $('to').value ||= $('to').max;
  if (!datesFit()) [$('from').value, $('to').value] = [$('from').min, $('to').max];
  onPick(['axis'], () => draw(data));
  draw(data);
  drawModels(data.models || []);
  drawAverages(data.models || []);
  status.textContent = updated(data);
}

void start();
