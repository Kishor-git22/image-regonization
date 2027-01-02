// The average scan time of every model, by photo type and by step, on the dashboard and the models page,
// with the column graph both pages share. Loaded after charts.js; every value is inserted as text.
'use strict';

const COLORS = 5; // a model keeps its colour on every graph
const scan = (value) => (finite(value) ? seconds(value) : '–');
/** One step of a scan, which can take a few thousandths of a second. */
const stepTime = (value) => (finite(value) ? `${(value / 1000).toFixed(3)} s` : '–');
/** The steps of a scan, in the order they run (artlens_ai.eval STAGES). */
const STEPS = {
  decode: 'Open photo', embed: 'AI model', fast: 'Quick check', fingerprint: 'Find details', phash: 'Exact copy check', words: 'Shortlist', artlens_crops: 'AI zoom check',
  load: 'Load candidates', prefilter: 'Narrow down', verify: 'Compare shapes', crops: 'Zoomed search', wide: 'Wider search', light: 'Retry, better light', lowres: 'Retry, low detail', steep: 'Retry, steep angle',
};
const MAIN_STEPS = ['embed', 'fingerprint', 'words', 'verify', 'crops'];
const STEPS_SHORT = { embed: 'AI', fingerprint: 'Details', words: 'Shortlist', verify: 'Shapes', crops: 'Zoom' };

/** Graphs show the model in use and the newest others, tested ones first; tables show every model. */
function charted(models) {
  const others = models.slice(1);
  const newest = [...others.filter((m) => !m.evaluation), ...others.filter((m) => m.evaluation)].slice(1 - COLORS);
  const shown = [models[0], ...others.filter((m) => newest.includes(m))];
  return shown.map((model, i) => ({ ...model, color: i + 1 }));
}
/** The colour of each model on the graphs, for its tile. */
const colors = (models) => new Map(charted(models).map((m) => [m.name, m.color]));

/**
 * Columns from zero, one per model, for each of `groups` ([key, name]). `value(model, key)` may be missing;
 * `note(model, key)` is the readout after the model and group names, `format` writes the axis and `names` ([up, across]) names both. Groups too narrow for their names use `short`, or without it several lines of names.
 */
function columnChart(box, { label, models, groups, value, note, short, format = String, names, about }) {
  const most = Math.max(1, ...models.flatMap((m) => groups.map(([key]) => value(m, key))).filter(finite));
  const step = niceStep(most, true);
  const top = Math.ceil(most / step) * step;
  const plot = html('div', undefined, 'plot');
  const legend = html('p', undefined, 'legend');
  for (const m of models) legend.append(html('span', m.label, `key c${m.color}`));
  box.replaceChildren(plot, legend);
  const up = `Up: ${about.up}`;
  explainPanel(box, [about.what, up, `Across: ${about.across}`, 'Each column: one model.'].join('\n'));
  onWidth(plot, (width) => {
    const pad = { left: 48, right: 10, top: 34, bottom: 44 };
    const slot = (width - pad.left - pad.right) / groups.length;
    const longest = 6.8 * Math.max(0, ...groups.map(([, name]) => name.length));
    const narrow = slot < longest;
    const lines = short ? 1 : Math.max(1, Math.ceil(longest / slot)); // names side by side take turns on this many lines
    const extra = 15 * (lines - 1);
    pad.bottom += extra;
    const height = 272 + extra;
    const y = (v) => height - pad.bottom - (v / top) * (height - pad.top - pad.bottom);
    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': label, class: 'graph' });
    nameAxes(svg, width, height, ...names);
    for (let v = 0; v <= top; v += step) {
      svg.append(el('line', { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: 'grid' }));
      svg.append(el('text', { x: pad.left - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'axis' }, format(v)));
    }
    const bar = Math.min(20, (slot - 8) / models.length - 2);
    const group = models.length * (bar + 2) - 2;
    groups.forEach(([key, name], column) => {
      models.forEach((model, i) => {
        const v = value(model, key);
        if (!finite(v)) return;
        const x = pad.left + slot * column + (slot - group) / 2 + i * (bar + 2);
        const r = Math.min(3, bar / 2, y(0) - y(v));
        const mark = el('g', { class: 'mark' });
        mark.append(el('title', {}, `${model.label}, ${name}: ${note(model, key)}`));
        mark.append(el('rect', { x, y: pad.top, width: bar + 2, height: y(0) - pad.top, class: 'hit' }));
        if (v) mark.append(el('path', { d: `M${x},${y(0)}V${y(v) + r}q0,${-r} ${r},${-r}h${bar - 2 * r}q${r},0 ${r},${r}V${y(0)}z`, class: `bar c${model.color}` }));
        // Columns too narrow for their number drop it; the table has them too.
        const text = format(Math.round(v));
        if (bar >= Math.max(13, text.length * 6.8)) mark.append(el('text', { x: x + bar / 2, y: y(v) - 4, 'text-anchor': 'middle', class: 'axis' }, text));
        svg.append(mark);
      });
      svg.append(el('text', { x: pad.left + slot * (column + 0.5), y: height - pad.bottom + 18 + 15 * (column % lines), 'text-anchor': 'middle', class: 'axis' }, (narrow && short?.[key]) || name));
      if (MEANS.has(name)) svg.append(el('rect', { x: pad.left + slot * column, y: height - pad.bottom + 2, width: slot, height: pad.bottom - 2, class: 'hit', 'data-tell': `${name}: ${MEANS.get(name)}` }));
    });
    svg.append(el('rect', { x: 0, y: 0, width: pad.left - 4, height: height - pad.bottom, class: 'hit', 'data-tell': up }));
    plot.replaceChildren(svg);
  });
}

/** Steps and photo types some model was timed on, in their usual order; an unknown step keeps its own name. */
function timedSteps(timed) {
  const measured = new Set(timed.flatMap((m) => Object.keys(m.timing.steps)));
  return [...Object.keys(STEPS).filter((step) => measured.has(step)), ...[...measured].filter((step) => !(step in STEPS))];
}
/** Steps no model has a time for yet are named below the table, so nobody takes the list as complete. */
function untimedSteps(steps) {
  const missing = Object.keys(STEPS).filter((step) => !steps.includes(step));
  return missing.length ? [html('p', `Not measured yet: ${missing.map((step) => STEPS[step]).join(', ')}.`, 'hint untimed')] : [];
}
const timedViews = (timed) => Object.keys(VIEWS).filter((v) => timed.some((m) => v in m.timing.views));

/** One model's times, each with its name: average, median and slowest. */
function timeTile({ label, timing }, color) {
  const box = html('div', undefined, 'tile');
  const name = html('p', undefined, 'tile-label');
  name.append(html('span', label, `key c${color}`));
  const list = html('dl', undefined, 'times');
  for (const [term, value] of [['Average', timing.mean_ms], ['Median', timing.p50_ms], ['Slowest 5%', timing.p95_ms]]) {
    const row = html('div');
    const cell = html('dt', term);
    explain(cell, term);
    row.append(cell, html('dd', scan(value)));
    list.append(row);
  }
  box.append(name, list);
  return box;
}

/** The "Average recognition time" section: a tile per model, two graphs and one table with everything. */
function drawAverages(models) {
  const timed = models.filter((m) => m.timing);
  $('avg-panels').hidden = !timed.length;
  $('avg-none').hidden = Boolean(timed.length);
  if (!timed.length) return;
  const { photos, unknown } = timed[0].timing;
  $('avg-photos').textContent = `Measured in a separate run of ${photos} photos. ${unknown} of them show artworks that are not in ArtLens, so they count as not recognised.`;
  const color = colors(models);
  const average = (m) => m.timing.average;
  $('avg-tiles').replaceChildren(...timed.map((m) => timeTile(m, color.get(m.name))));
  const steps = timedSteps(timed);
  const views = timedViews(timed);
  const shown = charted(models).filter((m) => m.timing);
  const graph = (id, label, options) =>
    columnChart($(id), { label: `${label}. ${shown.map((m) => `${m.label}: ${scan(m.timing.mean_ms)} per scan`).join('; ')}`, models: shown, format: (v) => `${v / 1000} s`, ...options });
  graph('avg-views-chart', 'Average scan time by photo type', {
    groups: views.map((v) => [v, VIEWS[v]]),
    value: (m, v) => average(m).views[v],
    note: (m, v) => scan(average(m).views[v]),
    names: ['Average seconds', 'Type of photo'],
    about: { what: 'The average scan time for each type of photo.', up: 'average seconds per scan. Lower is better.', across: 'types of photo.' },
  });
  graph('avg-steps-chart', 'Average time of the main steps', {
    groups: MAIN_STEPS.filter((step) => steps.includes(step)).map((step) => [step, STEPS[step]]),
    value: (m, step) => average(m).steps[step],
    note: (m, step) => stepTime(average(m).steps[step]),
    short: STEPS_SHORT,
    names: ['Average seconds', 'Step of a scan'],
    about: { what: 'The average time of the main steps, over the scans that ran them. The table below has every step.', up: 'average seconds. Lower is better.', across: 'steps, in the order they run.' },
  });
  const row = (name, value) => [name, ...timed.map(value)];
  $('avg-table').replaceChildren(
    table('Average scan time per model', ['Photos', ...timed.map((m) => m.label)], [
      row('All photos', (m) => scan(m.timing.mean_ms)),
      row('Recognised photos', (m) => scan(average(m).right)),
      row('Not recognised', (m) => scan(average(m).other)),
      ...views.map((v) => row(VIEWS[v], (m) => scan(average(m).views[v]))),
    ]),
    html('p', 'Steps below: the average of the scans that ran each one. Harder photos run more steps, and which photos those are differs per model, so compare the whole scans above, not one step. Some steps contain others, so they do not add up.', 'hint'),
    table('Average time per step', ['Step', ...timed.map((m) => m.label)], steps.map((step) => row(STEPS[step] || step, (m) => stepTime(average(m).steps[step])))),
    ...untimedSteps(steps),
  );
}
