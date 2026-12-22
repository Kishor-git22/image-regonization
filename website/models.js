// ArtLens model comparison (#429). Reads "models" from /data/kpi.json; charts.js draws.
'use strict';

const COLORS = 4; // a model keeps its colour on every graph
const percent = (part, whole) => (whole ? `${((part / whole) * 100).toFixed(1)}%` : '–');
const scanTime = (value) => (finite(value) ? seconds(value) : '–');
// Steps are often a few milliseconds, which would read as 0.00 s.
const ms = (value) => (finite(value) ? `${Math.round(value)} ms` : '–');
const minutes = (seconds) => `${Math.round(seconds / 60)} min`;

/** Graphs show the model in use and the newest others, tested ones first; tables show every model. */
function charted(models) {
  const others = models.slice(1);
  const newest = [...others.filter((m) => !m.evaluation), ...others.filter((m) => m.evaluation)].slice(1 - COLORS);
  const shown = [models[0], ...others.filter((m) => newest.includes(m))];
  return shown.map((model, i) => ({ ...model, color: i + 1 }));
}
/** "93.0% (14 missed)" for one photo type. */
const share = (cell) => (cell ? `${percent(cell.right, cell.photos)} (${cell.photos - cell.right} missed)` : '–');

/** Columns from zero: photos missed per type, one column per model. */
function missedChart(box, models) {
  const views = Object.keys(VIEWS).filter((view) => models.some((m) => m.evaluation.views[view]));
  const cells = models.map((m) => views.map((view) => m.evaluation.views[view]));
  const most = Math.max(1, ...cells.flat().map((cell) => (cell ? cell.photos - cell.right : 0)));
  const step = niceStep(most, true);
  const top = Math.ceil(most / step) * step;
  const summary = models.map((m) => `${m.label}: ${m.evaluation.photos - m.evaluation.right} of ${m.evaluation.photos}`).join('; ');
  const plot = html('div', undefined, 'plot');
  const legend = html('p', undefined, 'legend');
  for (const m of models) legend.append(html('span', m.label, `key c${m.color}`));
  box.replaceChildren(plot, legend);
  onWidth(plot, (width) => {
    const height = 240;
    const pad = { left: 36, right: 8, top: 20, bottom: 26 };
    const y = (v) => height - pad.bottom - (v / top) * (height - pad.top - pad.bottom);
    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': `Photos missed. ${summary}`, class: 'graph' });
    for (let v = 0; v <= top; v += step) {
      svg.append(el('line', { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: 'grid' }));
      svg.append(el('text', { x: pad.left - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'axis' }, String(v)));
    }
    const slot = (width - pad.left - pad.right) / views.length;
    const bar = Math.min(20, (slot - 8) / models.length - 2);
    const group = models.length * (bar + 2) - 2;
    views.forEach((view, column) => {
      models.forEach((model, i) => {
        const cell = cells[i][column];
        if (!cell) return;
        const value = cell.photos - cell.right;
        const x = pad.left + slot * column + (slot - group) / 2 + i * (bar + 2);
        const r = Math.min(3, bar / 2, y(0) - y(value));
        const mark = el('g', { class: 'mark' });
        mark.append(el('title', {}, `${model.label}, ${VIEWS[view]}: ${value} of ${cell.photos} missed`));
        mark.append(el('rect', { x, y: pad.top, width: bar + 2, height: y(0) - pad.top, class: 'hit' }));
        if (value) mark.append(el('path', { d: `M${x},${y(0)}V${y(value) + r}q0,${-r} ${r},${-r}h${bar - 2 * r}q${r},0 ${r},${r}V${y(0)}z`, class: `bar c${model.color}` }));
        // Narrow columns drop their numbers; the table beside the graph has them too.
        if (bar >= 13) mark.append(el('text', { x: x + bar / 2, y: y(value) - 4, 'text-anchor': 'middle', class: 'axis' }, String(value)));
        svg.append(mark);
      });
      const name = (slot < 62 && SHORT[view]) || VIEWS[view];
      svg.append(el('text', { x: pad.left + slot * (column + 0.5), y: height - 8, 'text-anchor': 'middle', class: 'axis' }, name));
    });
    plot.replaceChildren(svg);
  });
}

function drawTraining(models) {
  const trained = models.filter((m) => m.training.rounds.length);
  if (!trained.length) {
    for (const id of ['loss-chart', 'round-chart']) $(id).replaceChildren(html('p', 'No training records yet.', 'hint'));
    return;
  }
  const lines = charted(models).filter((m) => m.training.rounds.length);
  const series = (value) =>
    lines.map((m) => ({ name: m.label, color: m.color, points: m.training.rounds.map((r) => ({ t: moment(r), n: r.round, value: value(r) })) }));
  const axis = picked('axis');
  lineGraph($('loss-chart'), { label: 'Training loss after each round', format: (v) => v.toFixed(3), axis, word: 'Round', series: series((r) => r.loss) });
  lineGraph($('round-chart'), { label: 'Minutes per training round', format: (v) => String(Math.round(v)), whole: true, axis, word: 'Round', series: series((r) => r.seconds / 60) });
  $('training').replaceChildren(
    table(
      'Training settings and rounds',
      ['Model', 'Started from', 'Settings', 'Rounds', 'Last loss', 'Training time'],
      trained.map(({ label, training: { base, options, rounds } }) => [
        label, base, options, String(rounds.length), rounds.at(-1).loss.toFixed(3), minutes(rounds.reduce((sum, r) => sum + r.seconds, 0)),
      ]),
    ),
  );
}

function drawResults(models) {
  const tested = models.filter((m) => m.evaluation);
  const tone = (m) => (m.in_use ? 'good' : { better: 'good', worse: 'bad' }[m.against_current?.verdict] || '');
  $('model-tiles').replaceChildren(
    ...models.map((m) => stat(m.label, m.evaluation ? percent(m.evaluation.right, m.evaluation.photos) : '–', verdict(m), { tone: tone(m) })),
  );
  $('summary').replaceChildren(
    table(
      'Results per model',
      ['Model', 'Tested', 'Recognised', 'Never trained on', 'Firm matches', 'Wrong matches', 'Wrong on unknown artworks', 'Photos gained', 'Photos lost', 'Luck alone would do this', 'File size'],
      models.map((m) => {
        const [e, c] = [m.evaluation, m.against_current];
        return [
          m.label,
          e ? e.date : 'Being tested',
          e ? `${percent(e.right, e.photos)} of ${e.photos}` : '–',
          e?.unseen.photos ? `${e.unseen.right} of ${e.unseen.photos}` : '–',
          e ? percent(e.sure, e.photos) : '–',
          e ? String(e.wrong) : '–',
          e ? `${e.unknown_wrong} of ${e.unknown_photos}` : '–',
          c ? `${c.gained} (${c.unseen_gained} never trained on)` : '–',
          c ? `${c.lost} (${c.unseen_lost} never trained on)` : '–',
          c ? `${c.chance < 0.01 ? 'under 1' : Math.round(c.chance * 100)}% of the time` : '–',
          `${(m.size_bytes / 1e6).toFixed(1)} MB`,
        ];
      }),
    ),
  );
  const shown = charted(models).filter((m) => m.evaluation);
  if (!shown.length) {
    $('missed-chart').replaceChildren(html('p', 'No test results yet.', 'hint'));
    return;
  }
  missedChart($('missed-chart'), shown);
  const views = Object.keys(VIEWS).filter((v) => tested.some((m) => m.evaluation.views[v]));
  $('views').replaceChildren(
    table(
      'Recognised per photo type',
      ['Photos', ...tested.map((m) => m.label)],
      views.map((v) => [VIEWS[v], ...tested.map((m) => share(m.evaluation.views[v]))]),
    ),
  );
}

function drawTimes(models) {
  const timed = models.filter((m) => m.timing);
  if (!timed.length) {
    $('times').replaceChildren(html('p', 'Not measured yet. The models have to be timed one after another on the same quiet machine to be fair.', 'hint'));
    return;
  }
  const names = timed.map((m) => m.label);
  const steps = [...new Set(timed.flatMap((m) => Object.keys(m.timing.steps)))];
  const views = Object.keys(VIEWS).filter((v) => timed.some((m) => v in m.timing.views));
  $('times').replaceChildren(
    table('Scan time overall and per photo type', ['Photos', ...names], [
      ['All (median)', ...timed.map((m) => scanTime(m.timing.p50_ms))],
      ['All (slowest 5%)', ...timed.map((m) => scanTime(m.timing.p95_ms))],
      ...views.map((v) => [VIEWS[v], ...timed.map((m) => scanTime(m.timing.views[v]))]),
    ]),
    html('p', 'Steps below: the median of the scans that ran each one. Some steps contain others, so they do not add up to the total.', 'hint'),
    table('Scan time per step', ['Step', ...names], steps.map((s) => [s, ...timed.map((m) => ms(m.timing.steps[s]))])),
  );
}

async function start() {
  const status = $('models-status');
  const data = await loadKpi(status, 'The model figures could not be loaded. Please try again later.');
  if (!data) return;
  const models = data.models || [];
  if (!models.length) {
    status.textContent = 'No models to compare yet.';
    return;
  }
  onPick(['axis'], () => drawTraining(models));
  drawTraining(models);
  drawResults(models);
  drawTimes(models);
  status.textContent = updated(data);
}

void start();
