// Charts and tables shared by the dashboards (#429): dark panels with a date or iteration axis, a
// crosshair readout and a value legend. Every value is inserted as text or as an SVG attribute,
// never as HTML.
'use strict';

const SVG = 'http://www.w3.org/2000/svg';
const DAY = 86400000;
const HOUR = 3600000;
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

/** A scan time, stored in milliseconds, as shown to people. */
const seconds = (value) => `${(value / 1000).toFixed(2)} s`;
const finite = (value) => typeof value === 'number' && Number.isFinite(value);
const dayStart = (date) => Date.parse(`${date}T00:00:00Z`);
/** A row's moment: its exact time when it has one, else the start of its day. */
const moment = (row) => Date.parse(row.at || '') || dayStart(row.date);
const dayName = (t) => new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const clock = (t) => new Date(t).toISOString().slice(11, 16);

/** The smallest of 1, 2, 2.5, 5 × 10ⁿ that covers `span` in at most four steps; `whole` for counts. */
function niceStep(span, whole = false) {
  if (whole) return Math.max(1, Math.ceil(niceStep(span)));
  const raw = span / 4;
  const size = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * size).find((step) => step >= raw * 0.999);
}

/** Calls `draw(width)` now and whenever the box changes width, so text keeps its size on any screen. */
const watched = new WeakMap();
function onWidth(box, draw) {
  watched.get(box)?.disconnect();
  let width = 0;
  const observer = new ResizeObserver(() => {
    if (Math.abs(box.clientWidth - width) < 1) return;
    width = box.clientWidth;
    draw(width);
  });
  width = box.clientWidth;
  draw(width);
  observer.observe(box);
  watched.set(box, observer);
}

/** Names both axes, with an arrow the way each one grows. */
function nameAxes(svg, width, height, up, across) {
  svg.append(el('text', { x: 4, y: 12, class: 'axis-name' }, `↑ ${up}`));
  svg.append(el('text', { x: width - 8, y: height - 6, 'text-anchor': 'end', class: 'axis-name' }, `${across} →`));
}

/** `explained`: columns and rows with a meaning in info.js get their "i". */
function table(caption, head, rows, { explained = true } = {}) {
  const wrap = html('div', undefined, 'table-wrap');
  // Wide tables scroll sideways on a phone, so the keyboard must be able to reach them.
  wrap.tabIndex = 0;
  wrap.setAttribute('role', 'region');
  wrap.setAttribute('aria-label', caption);
  // A column of figures lines up on the right, so its digits can be compared.
  const figures = head.map((_, i) => i > 0 && rows.length > 0 && rows.every((row) => /^[–+−\d]/.test(row[i])));
  const node = html('table');
  const top = html('tr');
  for (const [i, text] of head.entries()) {
    const cell = html('th', text, figures[i] ? 'num' : '');
    cell.scope = 'col';
    if (explained) explain(cell, text);
    if (cell.children.length) cell.setAttribute('aria-label', text); // not the whole meaning on every cell
    top.append(cell);
  }
  const thead = html('thead');
  thead.append(top);
  const body = html('tbody');
  for (const [first, ...rest] of rows) {
    const row = html('tr');
    const name = html('th');
    name.scope = 'row';
    name.append(first instanceof Node ? first : document.createTextNode(first));
    if (explained) explain(name, name.textContent);
    if (name.querySelector('.info')) name.setAttribute('aria-label', name.textContent);
    row.append(name, ...rest.map((text, i) => html('td', text, figures[i + 1] ? 'num' : '')));
    body.append(row);
  }
  node.append(thead, body);
  wrap.append(node);
  // Says so when there is more to the side; a frame later, because saying it makes the watched box taller.
  new ResizeObserver(() => requestAnimationFrame(() => wrap.classList.toggle('more-aside', wrap.scrollWidth > wrap.clientWidth + 1))).observe(wrap);
  return wrap;
}

/**
 * Each line's name with its last, lowest and highest value, as in Grafana's table legend. With `change`
 * and a line that has `before` (its last value in the period before), also how far the last value moved.
 */
function valueLegend(label, series, format, change) {
  const compared = change && series.some((s) => finite(s.before));
  return table(
    `${label}: values`,
    ['', 'Last', 'Min', 'Max', ...(compared ? ['Change'] : [])],
    series.map((s) => {
      const values = s.points.map((p) => p.value);
      return [html('span', s.name, `key c${s.color}`), format(values.at(-1)), format(Math.min(...values)), format(Math.max(...values)), ...(compared ? [finite(s.before) ? change(values.at(-1), s.before) : '–'] : [])];
    }),
    { explained: false }, // the graph's own "i" says what its lines are
  );
}

/**
 * A line graph. `series`: [{ name, color: 1-8, points: [{ t, n, value, note }] }], where t is the moment
 * and n the iteration. `change(now, before)` words the difference for lines with a `before`. `axis` is 'date' or 'iteration'. `ceiling` caps the scale (1 for a share);
 * `whole` keeps the scale to whole numbers. `up` names the vertical axis. `about`, for a graph that needs explaining: { what, up, point }, its meaning, its scale and one point.
 */
const ACROSS_NAMES = { Iteration: 'Iteration (test number)', Day: 'Day number', Round: 'Training round' };
const ACROSS = { Iteration: 'tests in order. #1 is the first.', Round: 'training rounds in order. #1 is the first.' };
function lineGraph(box, { label, series, format, axis = 'date', releases = [], ceiling = Infinity, whole = false, word = 'Iteration', up: upName, about, change }) {
  const lines = series.filter((s) => s.points.length);
  const plot = html('div', undefined, 'plot');
  watched.get(box.firstElementChild)?.disconnect();
  box.replaceChildren(plot);
  const across = `Across: ${axis === 'date' ? 'the date, with times in UTC.' : ACROSS[word]}`;
  const up = about && `Up: ${about.up}`;
  if (about) explainPanel(box, [about.what, up, across, `Each point: ${about.point}.`, ...(axis === 'date' && releases.length ? ['Dashed lines: releases.'] : [])].join('\n'));
  if (!lines.length) {
    plot.append(html('p', 'No figures in this time range.', 'hint'));
    return;
  }
  const at = (p) => (axis === 'date' ? p.t : p.n);
  const spots = [...new Set(lines.flatMap((s) => s.points.map(at)))].sort((a, b) => a - b);
  const [lo, hi] = [spots[0], spots.at(-1)];
  const highest = Math.max(...lines.flatMap((s) => s.points.map((p) => p.value))) || 1;
  const step = niceStep(highest, whole);
  const top = Math.min(Math.ceil(highest / step - 1e-9) * step, ceiling);
  const summary = lines.map((s) => `${s.name}: ${format(s.points[0].value)} to ${format(s.points.at(-1).value)}`).join('; ');
  const spotName = (spot) => (axis === 'date' ? `${dayName(spot)}${spot % DAY ? `, ${clock(spot)}` : ''}` : `${word} ${spot}`);

  const tip = html('div', undefined, 'tip');
  tip.hidden = true;
  // What the arrow keys land on, read out by screen readers.
  const spoken = html('p', '', 'visually-hidden');
  spoken.setAttribute('aria-live', 'polite');

  onWidth(plot, (width) => {
    const height = 272;
    const pad = { left: 62, right: 14, top: 26, bottom: 44 };
    const x = (spot) => (hi === lo ? (pad.left + width - pad.right) / 2 : pad.left + 6 + ((spot - lo) / (hi - lo)) * (width - pad.left - pad.right - 12));
    const y = (v) => height - pad.bottom - (v / top) * (height - pad.top - pad.bottom);
    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'group', 'aria-roledescription': 'graph', tabindex: 0, 'aria-label': `${label}. ${summary}. Use the left and right arrow keys to read each point.`, class: 'graph' });
    for (let v = 0; v <= top + step * 1e-6; v += step) {
      svg.append(el('line', { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: 'grid' }));
      svg.append(el('text', { x: pad.left - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'axis' }, format(v)));
    }

    nameAxes(svg, width, height, upName, axis === 'date' ? 'Date' : ACROSS_NAMES[word]);

    const room = Math.max(1, Math.floor((width - pad.left - pad.right) / 80));
    let ticks;
    if (axis === 'date') {
      const unit = hi - lo > 2 * DAY || spots.every((t) => t % DAY === 0) ? DAY : HOUR;
      const every = Math.max(1, Math.ceil((hi - lo) / unit / room)) * unit;
      ticks = [];
      for (let t = Math.ceil(lo / unit) * unit; t <= hi; t += every) ticks.push([t, unit === DAY ? dayName(t) : `${dayName(t)} ${clock(t)}`]);
      if (!ticks.length) ticks.push([lo, spotName(lo)]);
    } else {
      const every = Math.max(1, Math.ceil((hi - lo) / room));
      ticks = [];
      for (let n = lo; n <= hi; n += every) ticks.push([n, `#${n}`]);
    }
    for (const [spot, name] of ticks) {
      svg.append(el('line', { x1: x(spot), x2: x(spot), y1: pad.top, y2: height - pad.bottom, class: 'grid' }));
      svg.append(el('text', { x: x(spot), y: height - pad.bottom + 18, 'text-anchor': x(spot) > width - 40 ? 'end' : 'middle', class: 'axis' }, name));
    }

    if (axis === 'date') {
      const days = new Map();
      for (const r of releases) days.set(r.date, [...(days.get(r.date) || []), r.tag]);
      for (const [date, tags] of days) {
        const t = dayStart(date);
        if (t < lo || t > hi) continue;
        const mark = el('line', { x1: x(t), x2: x(t), y1: pad.top, y2: height - pad.bottom, class: 'release' });
        mark.append(el('title', {}, `${tags.join(', ')} (${date})`));
        svg.append(mark);
      }
    }

    for (const s of lines) {
      const path = s.points.map((p) => `${x(at(p))},${y(p.value)}`);
      if (lines.length === 1 && path.length > 1) {
        const base = y(0);
        svg.append(el('polygon', { points: `${x(at(s.points[0]))},${base} ${path.join(' ')} ${x(at(s.points.at(-1)))},${base}`, class: `area c${s.color}` }));
      }
      svg.append(el('polyline', { points: path.join(' '), class: `line c${s.color}` }));
      for (const p of s.points) svg.append(el('circle', { cx: x(at(p)), cy: y(p.value), r: s.points.length > 60 ? 2 : 3, class: `dot c${s.color}` }));
    }

    if (about) {
      svg.append(el('rect', { x: 0, y: 0, width: pad.left - 4, height: height - pad.bottom, class: 'hit', 'data-tell': up }));
      svg.append(el('rect', { x: pad.left, y: height - pad.bottom + 4, width: width - pad.left, height: pad.bottom - 4, class: 'hit', 'data-tell': across }));
    }

    const cross = el('line', { y1: pad.top, y2: height - pad.bottom, class: 'cross', visibility: 'hidden' });
    svg.append(cross);
    let index = spots.length - 1;
    const show = (next) => {
      index = Math.max(0, Math.min(spots.length - 1, next));
      const spot = spots[index];
      cross.setAttribute('x1', x(spot));
      cross.setAttribute('x2', x(spot));
      cross.setAttribute('visibility', 'visible');
      tip.replaceChildren(html('p', spotName(spot), 'tip-title'));
      for (const s of lines) {
        for (const p of s.points.filter((point) => at(point) === spot)) {
          const row = html('p');
          row.append(html('span', s.name, `key c${s.color}`), html('b', format(p.value)));
          tip.append(row);
          if (p.note) tip.append(html('p', p.note, 'tip-note'));
        }
      }
      tip.hidden = false;
      const left = x(spot) + 12;
      tip.style.left = `${Math.max(0, left + tip.offsetWidth > width ? x(spot) - tip.offsetWidth - 12 : left)}px`;
    };
    const hide = () => {
      tip.hidden = true;
      cross.setAttribute('visibility', 'hidden');
    };
    const nearest = (event) => {
      if (event.target.matches('[data-tell]')) return hide(); // on an axis, which has its own explanation
      const px = event.clientX - svg.getBoundingClientRect().left;
      let best = 0;
      spots.forEach((spot, i) => {
        if (Math.abs(x(spot) - px) < Math.abs(x(spots[best]) - px)) best = i;
      });
      show(best);
    };
    // pointerdown too: a tap on a phone sends no move, and must win over the focus that follows it.
    svg.addEventListener('pointermove', nearest);
    svg.addEventListener('pointerdown', nearest);
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('focus', () => show(index));
    svg.addEventListener('blur', hide);
    svg.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      show(index + (event.key === 'ArrowLeft' ? -1 : 1));
      spoken.textContent = [...tip.children].map((row) => [...(row.children.length ? row.children : [row])].map((part) => part.textContent).join(' ')).join(', ');
    });
    plot.replaceChildren(svg, tip, spoken);
  });
  box.append(valueLegend(label, lines, format, change));
}

/** A stat panel: a big number, a note, and a small trend line behind it. */
function stat(label, value, note, { trend = [], tone = '', about = MEANS.get(label), color, badge = false } = {}) {
  const box = html('div', undefined, `tile ${tone}`.trim());
  const name = html('p', undefined, 'tile-label');
  name.append(color ? html('span', label, `key c${color}`) : document.createTextNode(label));
  if (about) explain(name, label, trend.length > 1 ? `${about} The small line shows how it changed over time.` : about);
  box.append(name, html('p', value, 'tile-value'));
  if (note) box.append(html('p', note, badge ? 'badge' : 'hint'));
  if (trend.length > 1) {
    const [lo, hi] = [Math.min(...trend), Math.max(...trend)];
    const points = trend.map((v, i) => `${(i / (trend.length - 1)) * 100},${27 - ((v - lo) / (hi - lo || 1)) * 24}`);
    const svg = el('svg', { viewBox: '0 0 100 30', preserveAspectRatio: 'none', 'aria-hidden': 'true', class: 'spark' });
    svg.append(el('polygon', { points: `0,30 ${points.join(' ')} 100,30`, class: 'area' }), el('polyline', { points: points.join(' '), class: 'line' }));
    box.append(svg);
  }
  return box;
}

const picked = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
function onPick(names, draw) {
  for (const input of document.querySelectorAll('input[type="radio"]')) if (names.includes(input.name)) input.addEventListener('change', draw);
}

/** /data/kpi.json, or null after saying why in `status`. */
async function loadKpi(status, sorry) {
  try {
    const response = await fetch('/data/kpi.json', { cache: 'no-cache' });
    if (!response.ok) throw new Error(String(response.status));
    return await response.json();
  } catch {
    status.textContent = sorry;
    return null;
  }
}
const updated = (data) => `Updated ${String(data.generated || '').slice(0, 10) || 'recently'}`;

/** How a tested model compares with the one in use. */
const VERDICTS = { same: 'No clear difference', better: 'Better', worse: 'Worse' };
function verdict(model) {
  if (model.in_use) return 'In use';
  if (!model.evaluation) return 'Being tested';
  return model.against_current ? VERDICTS[model.against_current.verdict] : 'Tested on other photos';
}
/** Photo types, and the names that fit under a phone's columns. */
const SHORT = { angled: 'Angle', cluttered: 'Busy', partial: 'Part', oldcam: 'Old', zoomed: 'Zoom' };
const VIEWS = { full: 'Full', angled: 'Angled', screen: 'Screen', cluttered: 'Cluttered', partial: 'Partial', oldcam: 'Old camera', zoomed: 'Zoomed' };
