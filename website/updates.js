// What is new before it is merged (#434), from the API's public /updates: test results that just ended, the
// last automated checks and the latest release. Asked for once per visit, on the dashboard and the models page.
// When the API can't be reached or answers nonsense, the page simply keeps its saved figures. Everything
// from it is inserted as text. Loaded after charts.js.
'use strict';

const updates = (() => {
  const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech/updates';
  const MOMENT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;
  const KINDS = { eval: 'Test run', phone: 'Phone scans' };
  const CHECKS = { passed: 'passed', failed: 'did not pass' };
  const MARK = 'Not merged yet';

  const own = (map, key) => typeof key === 'string' && Object.hasOwn(map, key);
  const count = (value) => Number.isInteger(value) && value >= 0;
  const time = (value) => (typeof value === 'string' && MOMENT.test(value) && Date.parse(value)) || 0;
  const when = (value) => `${dayName(time(value))}, ${clock(time(value))}`;
  const share = (value) => `${(value * 100).toFixed(1)}%`;
  const whole = (value) => value.toLocaleString('en');

  async function ask() {
    try {
      const response = await fetch(API, { mode: 'cors', credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(10000) });
      const answer = response.ok ? await response.json() : null;
      return answer && typeof answer === 'object' ? answer : {};
    } catch {
      return {};
    }
  }
  const answered = ask();

  const isRun = (row) =>
    row?.kind === 'test' && own(KINDS, row.source) && time(row.at) && count(row.scans) && row.scans > 0 && finite(row.p50_ms) && row.p50_ms > 0 && finite(row.p95_ms) && row.p95_ms >= row.p50_ms &&
    (row.source === 'phone' || (finite(row.recall) && row.recall >= 0 && row.recall <= 1 && count(row.wrong) && count(row.artworks)));
  const isModel = (row) =>
    row?.kind === 'model' && typeof row.name === 'string' && typeof row.label === 'string' && row.label.length <= 40 && time(row.at) &&
    ['photos', 'right', 'wrong', 'unknown_photos', 'unknown_wrong', 'unseen_photos', 'unseen_right'].every((key) => count(row[key])) && row.photos > 0 && row.right <= row.photos &&
    (row.verdict === null ? row.baseline_at === null : own(VERDICTS, row.verdict) && time(row.baseline_at) > 0);

  /** The name of a row, with the mark that its figures are not merged yet. */
  function marked(name) {
    const box = html('span', name);
    box.append(html('span', MARK, 'unmerged'));
    return box;
  }

  function runsTable(rows) {
    return table(
      'New test runs, not merged yet',
      ['Test', 'Ended (UTC)', 'Photos', 'Recognised', 'Wrong matches', 'Median', 'Slowest 5%', 'Artworks known'],
      rows.map((row) => {
        const accuracy = row.source === 'eval';
        return [marked(KINDS[row.source]), when(row.at), whole(row.scans), accuracy ? share(row.recall) : '–', accuracy ? whole(row.wrong) : '–', seconds(row.p50_ms), seconds(row.p95_ms), accuracy ? whole(row.artworks) : '–'];
      }),
    );
  }

  /** How a new result compares with the model in use: only when it was compared with the very results this page shows for it. */
  function against(row, known) {
    if (known.get(row.name)?.in_use) return 'In use';
    const current = [...known.values()].find((model) => model.in_use)?.evaluation?.at;
    return row.verdict && row.baseline_at === current ? VERDICTS[row.verdict] : 'Not compared yet';
  }

  function modelsTable(rows, known) {
    return table(
      'New model results, not merged yet',
      ['Model', 'Ended (UTC)', 'Photos', 'Recognised', 'Never trained on', 'Wrong matches', 'Wrong on unknown artworks', 'Against ArtLens Logic'],
      rows.map((row) => {
        const saved = known.get(row.name);
        return [
          marked(saved?.label ?? row.label),
          when(row.at),
          whole(row.photos),
          share(row.right / row.photos),
          row.unseen_photos ? `${row.unseen_right} of ${row.unseen_photos}` : '–',
          whole(row.wrong),
          `${row.unknown_wrong} of ${row.unknown_photos}`,
          against(row, known),
        ];
      }),
    );
  }

  /** Shows the results `data` (the merged figures) does not have yet, newest first. The section stays hidden without any. */
  async function show(data, { runs = false } = {}) {
    const { results } = await answered;
    if (!Array.isArray(results)) return;
    const newest = [...results].reverse();
    const merged = { eval: data.recognition || [], phone: data.speed || [] };
    const known = new Map((data.models || []).map((model) => [model.name, model]));
    const freshRuns = runs ? newest.filter((row) => isRun(row) && !merged[row.source].some((other) => other.at === row.at)) : [];
    const freshModels = newest.filter((row) => isModel(row) && !(known.get(row.name)?.evaluation && moment(known.get(row.name).evaluation) >= time(row.at)));
    const tables = [...(freshRuns.length ? [runsTable(freshRuns)] : []), ...(freshModels.length ? [modelsTable(freshModels, known)] : [])];
    if (!tables.length) return;
    $('new-results').replaceChildren(...tables);
    explain($('new-title'), MARK, 'Every change to ArtLens is checked and approved (“merged”) before it counts. These figures are still waiting for that, so they may change.');
    for (const box of document.querySelectorAll('#new, #new-jump')) box.hidden = false;
  }

  /** Whether the last automated checks passed: never which one failed, or why. */
  async function showChecks() {
    const { checks } = await answered;
    if (!own(CHECKS, checks?.state) || !time(checks.at)) return;
    const line = $('checks-now');
    line.textContent = `The last checks ${CHECKS[checks.state]}: ${when(checks.at)} UTC`;
    line.classList.toggle('warn', checks.state === 'failed');
    explain(line, 'The last checks', 'Every change that goes live is checked automatically once more. This is the newest round that finished.');
    for (const box of document.querySelectorAll('#quality, #quality-jump, #checks-now')) box.hidden = false;
  }

  /** The latest release as a list of one, or of none. */
  async function releases() {
    const { release } = await answered;
    const fits = /^v\d+\.\d+\.\d+$/.test(release?.tag) && /^\d{4}-\d{2}-\d{2}$/.test(release.date) && dayStart(release.date);
    return fits ? [{ tag: release.tag, date: release.date }] : [];
  }

  return { show, showChecks, releases };
})();
