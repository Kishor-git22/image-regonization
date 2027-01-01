// ArtLens model comparison (#429). Reads "models" from /data/kpi.json; charts.js and averages.js draw.
'use strict';

const percent = (part, whole) => (whole ? `${((part / whole) * 100).toFixed(1)}%` : '–');
const minutes = (seconds) => `${Math.round(seconds / 60)} min`;

/** "93.0%" for one photo type; the graph beside it counts the photos missed. */
const share = (cell) => (cell ? percent(cell.right, cell.photos) : '–');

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
  lineGraph($('loss-chart'), { up: 'Training error (loss)', about: { what: 'How far off the model was while it learned.', up: 'training error (loss). Lower is better.', point: 'one training round' }, label: 'Training loss after each round', format: (v) => v.toFixed(3), axis, word: 'Round', series: series((r) => r.loss) });
  lineGraph($('round-chart'), { up: 'Minutes per round', label: 'Minutes per training round', format: (v) => String(Math.round(v)), whole: true, axis, word: 'Round', series: series((r) => r.seconds / 60) });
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
  const color = colors(models);
  const tested = models.filter((m) => m.evaluation);
  const tone = (m) => (m.in_use ? 'good' : { better: 'good', worse: 'bad' }[m.against_current?.verdict] || '');
  $('model-tiles').replaceChildren(
    ...models.map((m) => stat(m.label, m.evaluation ? percent(m.evaluation.right, m.evaluation.photos) : '–', verdict(m), { tone: tone(m), badge: true, color: color.get(m.name), about: m.no_model ? 'ArtLens with the AI model switched off: only our own steps, which find small details in the photo and compare them with every likely artwork.' : 'Share of test photos this model recognises, and how that compares with the model in use.' })),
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
          c ? `${c.chance < 0.01 ? 'under 1' : Math.round(c.chance * 100)}%` : '–',
          m.no_model ? 'No model' : `${(m.size_bytes / 1e6).toFixed(1)} MB`,
        ];
      }),
    ),
  );
  const shown = charted(models).filter((m) => m.evaluation);
  if (!shown.length) {
    $('missed-chart').replaceChildren(html('p', 'No test results yet.', 'hint'));
    return;
  }
  const views = Object.keys(VIEWS).filter((v) => tested.some((m) => m.evaluation.views[v]));
  const missed = (m, v) => (m.evaluation.views[v] ? m.evaluation.views[v].photos - m.evaluation.views[v].right : undefined);
  columnChart($('missed-chart'), {
    label: `Photos missed. ${shown.map((m) => `${m.label}: ${m.evaluation.photos - m.evaluation.right} of ${m.evaluation.photos}`).join('; ')}`,
    models: shown,
    groups: views.map((v) => [v, VIEWS[v]]),
    value: missed,
    note: (m, v) => `${missed(m, v)} of ${m.evaluation.views[v].photos} missed`,
    short: SHORT,
    names: ['Photos missed', 'Type of photo'],
    about: { what: 'Test photos each model did not recognise.', up: 'number of photos missed. Lower is better.', across: 'types of photo.' },
  });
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
  $('time-panels').hidden = !timed.length;
  $('times-more').open = !timed.length; // the reason must be seen
  if (!timed.length) {
    $('times').replaceChildren(html('p', 'Not measured yet. The models have to take turns on the same photos and machine to be fair.', 'hint'));
    return;
  }
  const names = timed.map((m) => m.label);
  const steps = timedSteps(timed);
  const views = timedViews(timed);
  const shown = charted(models).filter((m) => m.timing);
  const graph = (id, label, groups, value, short, time, names, about) =>
    columnChart($(id), { label: `${label}. ${shown.map((m) => `${m.label}: ${scan(m.timing.p50_ms)} per scan`).join('; ')}`, models: shown, groups, value, note: (m, key) => time(value(m, key)), short, format: (v) => `${v / 1000} s`, names, about });
  graph('time-views-chart', 'Median scan time by photo type', views.map((v) => [v, VIEWS[v]]), (m, v) => m.timing.views[v], SHORT, scan, ['Seconds per scan', 'Type of photo'], { what: 'The middle scan time for each type of photo.', up: 'seconds per scan. Lower is better.', across: 'types of photo.' });
  graph('time-steps-chart', 'Median time of the main steps', MAIN_STEPS.filter((step) => steps.includes(step)).map((step) => [step, STEPS[step]]), (m, step) => m.timing.steps[step], STEPS_SHORT, stepTime, ['Seconds', 'Step of a scan'], { what: 'The middle time of the main steps of a scan. The table below has every step.', up: 'seconds. Lower is better.', across: 'steps, in the order they run.' });
  $('times').replaceChildren(
    table('Scan time overall and per photo type', ['Photos', ...names], [
      ['All (median)', ...timed.map((m) => scan(m.timing.p50_ms))],
      ['All (slowest 5%)', ...timed.map((m) => scan(m.timing.p95_ms))],
      ...views.map((v) => [VIEWS[v], ...timed.map((m) => scan(m.timing.views[v]))]),
      ['Answered by the quick check', ...timed.map((m) => `${m.timing.quick} of ${m.timing.photos}`)],
    ]),
    html('p', 'Steps below: the median of the scans that ran each one. Which photos run a step differs per model, so do not compare models by one step. Some steps contain others, so they do not add up.', 'hint'),
    table('Scan time per step', ['Step', ...names], steps.map((step) => [STEPS[step] || step, ...timed.map((m) => stepTime(m.timing.steps[step]))])),
    ...untimedSteps(steps),
  );
}

/** The answer first: which model is in use, and why. */
function drawAnswer(models) {
  const current = models.find((m) => m.in_use);
  const against = models.filter((m) => !m.in_use && m.evaluation && m.against_current);
  if (!current || !against.length) return;
  const better = against.filter((m) => m.against_current.verdict === 'better').map((m) => m.label);
  $('answer').textContent = better.length
    ? `Clearly better in our tests: ${better.join(', ')}. ${current.label} is still the one in use.`
    : `No tested model is clearly better, so we kept ours: ${current.label}.`;
  $('answer').hidden = false;
}

async function start() {
  const status = $('models-status');
  const data = await loadKpi(status, 'The model figures could not be loaded. Please try again later.');
  if (!data) return;
  void updates.show(data);
  const models = data.models || [];
  if (!models.length) {
    status.textContent = 'No models to compare yet.';
    return;
  }
  onPick(['axis'], () => drawTraining(models));
  drawTraining(models);
  drawAnswer(models);
  drawResults(models);
  drawAverages(models);
  drawTimes(models);
  status.textContent = updated(data);
}

void start();
