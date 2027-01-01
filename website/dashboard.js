// ArtLens public dashboard (#300, #429). Reads /data/kpi.json (aggregate KPIs only); charts.js and averages.js draw.
'use strict';

const percent = (v) => `${Math.round(v * 100)}%`;
const count = (v) => Math.round(v).toLocaleString('en');
/** A difference with its sign, worked out from the figures as shown so the two always agree. */
const signed = (difference, text) => (difference ? `${difference > 0 ? '+' : '−'}${text(Math.abs(difference))}` : '0');
const percentChange = (now, was) => signed(Math.round(now * 100) - Math.round(was * 100), (d) => `${d} ${d === 1 ? 'point' : 'points'}`);
const secondsChange = (now, was) => signed(Math.round((parseFloat(seconds(now)) - parseFloat(seconds(was))) * 100), (d) => `${(d / 100).toFixed(2)} s`);
const countChange = (now, was) => signed(Math.round(now) - Math.round(was), count);
const SOURCES = { phone: ['Phone scans', 1], eval: ['Test runs', 2], demo: ['Demo', 3] };

/** Rows with their moment (t) and iteration (n, their place in the full history), oldest first. */
function numbered(rows) {
  return (rows || []).map((row) => ({ ...row, t: moment(row) })).sort((a, b) => a.t - b.t).map((row, i) => ({ ...row, n: i + 1 }));
}

/** Rows from the start of day `from` to the end of day `to` (UTC, like the graphs). */
function within(rows, from, to) {
  return rows.filter((row) => row.t >= dayStart(from) && row.t < dayStart(to) + DAY);
}

/** The same number of days just before `from`, or null when they are all before the first day there is. */
function periodBefore(from, to) {
  const [start, end] = [dayStart(from), dayStart(to)];
  const first = dayStart($('from').min);
  if (start <= first) return null;
  return [Math.max(first, 2 * start - end - DAY), start - DAY].map((t) => new Date(t).toISOString().slice(0, 10));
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

/** One line from a column; rows at the same moment give one point, the later figure. `past`: the rows of the period before. */
function line(name, color, rows, key, note = () => '', past = []) {
  const points = new Map();
  for (const row of rows) if (finite(row[key])) points.set(row.t, { t: row.t, n: row.n, value: row[key], note: note(row) });
  return { name, color, points: [...points.values()], before: last(past, key)?.[key] };
}

/** One line per kind of measurement; a kind not named above still gets its own line. */
function bySource(rows, all, key, note, past) {
  const kinds = [...new Set([...Object.keys(SOURCES), ...all.map((row) => row.source || 'other')])];
  const of = (kind) => (row) => (row.source || 'other') === kind;
  return kinds.map((kind, i) => line(SOURCES[kind]?.[0] || kind, Math.min(i + 1, 8), rows.filter(of(kind)), key, note, past.filter(of(kind))));
}

function last(rows, key) {
  return rows.filter((row) => finite(row[key])).at(-1);
}

/** Releases GitHub already has and the saved figures do not, oldest first. The API knows the latest one too (#434),
 *  for when GitHub refuses this reader; none if neither can be reached. */
async function newerReleases(saved) {
  const known = new Set(saved.map((release) => release.tag));
  const since = saved.at(-1)?.date || '';
  const unsaved = (releases) => releases.filter((release) => !known.has(release.tag) && release.date >= since);
  const newer = unsaved(await githubReleases());
  return newer.length ? newer : unsaved(await updates.releases());
}

async function githubReleases() {
  try {
    const response = await fetch('https://api.github.com/repos/Kishor-git22/image-regonization/releases?per_page=10', {
      headers: { Accept: 'application/vnd.github+json' },
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      signal: AbortSignal.timeout(8000),
    });
    const answer = response.ok ? await response.json() : [];
    return answer
      .filter((release) => release && !release.draft && !release.prerelease && /^v\d+\.\d+\.\d+$/.test(release.tag_name) && /^\d{4}-\d{2}-\d{2}T/.test(release.published_at))
      .map((release) => ({ tag: release.tag_name, date: release.published_at.slice(0, 10) }))
      .reverse();
  } catch {
    return [];
  }
}

let shown; // the last dates that worked: the graphs keep them while the boxes hold unusable ones

function draw(data) {
  if (datesFit()) shown = [$('from').value, $('to').value];
  if (!shown) return;
  const axis = picked('axis');
  const all = Object.fromEntries(['speed', 'recognition', 'tests', 'releases'].map((name) => [name, numbered(data[name])]));
  const during = (dates) => Object.fromEntries(Object.entries(all).map(([name, rows]) => [name, dates ? within(rows, ...dates) : []]));
  const { speed, recognition, tests, releases } = during(shown);
  const before = periodBefore(...shown);
  const past = during(before);
  $('compare-note').textContent = compareNote(before, past);

  const phone = all.speed.filter((row) => row.source === 'phone');
  const [held, fast, sure, wrong, suite] = [last(all.recognition, 'indexed_artworks'), last(phone, 'all_p50_ms'), last(all.recognition, 'recall_overall'), last(all.recognition, 'false_matches'), last(all.tests, 'test_functions')];
  const newest = all.releases.at(-1);
  const on = (row) => (row ? `on ${row.date}` : undefined);
  const trend = (rows, key) => rows.map((row) => row[key]).filter(finite);
  $('tiles').replaceChildren(
    stat('Recognised (recall)', sure ? percent(sure.recall_overall) : '–', on(sure), { trend: trend(all.recognition, 'recall_overall') }),
    stat('Wrong matches, last test', wrong ? count(wrong.false_matches) : '–', on(wrong), { trend: trend(all.recognition, 'false_matches'), tone: wrong?.false_matches ? 'bad' : '' }),
    stat('Scan time on a phone (median)', fast ? seconds(fast.all_p50_ms) : '–', on(fast), { trend: trend(phone, 'all_p50_ms') }),
    stat('Artworks it knows', held ? count(held.indexed_artworks) : '–', on(held), { trend: trend(all.recognition, 'indexed_artworks') }),
    stat('Automated tests', suite ? count(suite.test_functions) : '–', on(suite), { trend: trend(all.tests, 'test_functions') }),
    stat('Latest release', newest ? newest.tag : '–', on(newest)),
  );

  const stage = (row) => [row.stage, finite(row.queries) ? `${row.queries} photos` : ''].filter(Boolean).join(', ');
  const scans = (row) => [finite(row.scans) ? `${row.scans} scans` : '', row.what_changed].filter(Boolean).join(', ');
  const graph = (id, options) => lineGraph($(id), { axis, releases, ...options });
  graph('recall-chart', { change: percentChange, up: 'Photos recognised (%)', about: { what: 'How many test photos ArtLens recognises.', up: 'share of photos recognised. Higher is better.', point: 'one test run' }, label: 'Recall over time', format: percent, ceiling: 1, series: [line('Recall', 1, recognition, 'recall_overall', stage, past.recognition)] });
  graph('views-chart', { change: percentChange, up: 'Photos recognised (%)', about: { what: 'How well each type of photo is recognised. Cluttered is a small artwork in a busy scene; old camera is a poor photo.', up: 'share of photos recognised. Higher is better.', point: 'one test run' },
    label: 'Recall per photo type over time',
    format: percent,
    ceiling: 1,
    series: Object.entries(VIEWS).map(([view, name], i) => line(name, i + 1, recognition, `recall_${view}`, undefined, past.recognition)),
  });
  graph('speed-chart', { change: secondsChange, up: 'Seconds per scan', about: { what: 'The middle scan time: half the scans were faster, half slower. Test runs are prepared photos scanned by a program.', up: 'seconds per scan. Lower is better.', point: 'one test' }, label: 'Median scan time in seconds over time', format: seconds, series: bySource(speed, all.speed, 'all_p50_ms', scans, past.speed) });
  graph('slow-chart', { change: secondsChange, up: 'Seconds per scan', about: { what: '95 of every 100 scans finished within this time.', up: 'seconds per scan. Lower is better.', point: 'one test' }, label: 'Slowest 5% of scans in seconds over time', format: seconds, series: bySource(speed, all.speed, 'all_p95_ms', scans, past.speed) });
  graph('wrong-chart', { change: countChange, up: 'Wrong matches', about: { what: 'How often a test named the wrong artwork.', up: 'wrong matches. 0 is best.', point: 'one test run' }, label: 'Wrong matches over time', format: count, whole: true, series: [line('Wrong matches', 8, recognition, 'false_matches', stage, past.recognition)] });
  graph('catalogue-chart', { change: countChange, up: 'Artworks', about: { what: 'How many artworks ArtLens could recognise at each test.', up: 'number of artworks. More means more to find, and a harder test.', point: 'one test run' }, label: 'Artworks ArtLens knows over time', format: count, whole: true, series: [line('Artworks', 2, recognition, 'indexed_artworks', stage, past.recognition)] });
  graph('tests-chart', { change: countChange, up: 'Number of tests', label: 'Automated tests over time', format: count, whole: true, word: 'Day', series: [line('Tests', 6, tests, 'test_functions', undefined, past.tests)] });

  const recent = releases.slice(-10).reverse();
  $('releases').replaceChildren(
    ...(recent.length ? recent : [null]).map((release) => {
      const item = html('li', release ? undefined : 'No releases in this time range.');
      if (release) item.append(html('b', release.tag), document.createTextNode(` · ${release.date}`));
      return item;
    }),
  );
}

/** What the Change column compares with, or why there is none. */
function compareNote(before, past) {
  if (!before) return 'Choose a later From date to compare with the days before it.';
  const days = [...new Set(before)].map((day) => dayName(dayStart(day))).join(' to ');
  if (![past.speed, past.recognition, past.tests].some((rows) => rows.length)) return `Nothing was tested in the days before (${days}), so there is no comparison.`;
  return `Change: the last figure, compared with the last one from the days before (${days}).`;
}

/** Passed checks, as counts only. Hidden until the KPI report has saved some. */
function drawQuality(quality) {
  const kinds = [['Automated runs passed', 'runs'], ['Test suite runs passed', 'tests'], ['Playwright runs passed', 'playwright'], ['Security scan runs passed', 'security']];
  const known = kinds.filter(([, key]) => finite(quality?.[key]?.passed) && quality[key].total > 0);
  $('quality').hidden = $('quality-jump').hidden = !known.length;
  // Rounded down, so 100% always means every one passed.
  $('quality-tiles').replaceChildren(...known.map(([name, key]) => stat(name, `${Math.floor((quality[key].passed / quality[key].total) * 100)}%`, `${count(quality[key].passed)} of ${count(quality[key].total)}`)));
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
  drawQuality(data.quality);
  drawModels(data.models || []);
  drawAverages(data.models || []);
  status.textContent = updated(data);
  void updates.show(data, { runs: true });
  void updates.showChecks();

  const newer = await newerReleases(data.releases || []);
  if (!newer.length) return;
  data.releases = [...(data.releases || []), ...newer];
  // A release made after the figures were saved: the dates reach it, unless the reader chose an earlier end.
  const [to, day] = [$('to'), newer.at(-1).date];
  if (day > to.max) {
    if (to.value === to.max) to.value = day;
    $('from').max = to.max = day;
    // Dates kept from before a refresh can be used now, if they reach into the new days.
    for (const id of ['from', 'to']) $(id).value = place.kept()[`field:${id}`] || $(id).value;
    if (!datesFit()) [$('from').value, to.value] = [$('from').min, day];
  }
  draw(data);
}

void start();
