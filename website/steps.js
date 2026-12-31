// Next steps and open risks on the team dashboard (#374), from the repository's public issues. The browser
// asks GitHub itself, without the team key, so the list is always current. Loaded before team.js and uses
// its helpers. Anyone can write an issue's title: it is inserted as text, and links are built from numbers.
'use strict';

const ISSUES = 'https://github.com/Kishor-git22/image-regonization/issues';
const ISSUES_API = 'https://api.github.com/repos/Kishor-git22/image-regonization/issues?state=open&per_page=100';
const STATUS_ISSUE = 274; // the overview itself, linked above the list
// Written by .github/scripts/error_issues.py. Only its own issues count: anyone can copy the text.
const FIX_BY = /<!-- glitchtip:\d{1,20} due:(\S{1,40})(?: done)? -->/;

/** The fields we use from one GitHub issue; null for a pull request or anything unexpected. */
function readIssue(issue) {
  if (!Number.isSafeInteger(issue?.number) || issue.number < 1 || typeof issue.title !== 'string' || !Array.isArray(issue.labels)) return null;
  if (issue.pull_request || issue.number === STATUS_ISSUE) return null;
  const labels = issue.labels.map((label) => label?.name).filter((name) => typeof name === 'string');
  const tracked = labels.includes('glitchtip') && issue.user?.login === 'github-actions[bot]';
  const due = tracked ? Date.parse(FIX_BY.exec(issue.body)?.[1]) : NaN;
  const named = (kind) => labels.find((name) => name.startsWith(kind))?.slice(kind.length);
  return {
    number: issue.number,
    title: issue.title,
    error: labels.includes('glitchtip'),
    due,
    overdue: labels.includes('overdue') || due < Date.now(),
    priority: named('priority: '),
    status: named('status: '),
  };
}

/** Errors by fix-by time (one without a time first, to be safe), then the oldest issue. */
function inOrder(a, b) {
  if (a.error !== b.error) return a.error ? -1 : 1;
  return (a.error ? (a.due || 0) - (b.due || 0) : 0) || a.number - b.number;
}

function stepRow(issue) {
  const row = document.createElement('li');
  const link = document.createElement('a');
  link.href = `${ISSUES}/${issue.number}`;
  link.rel = 'noopener noreferrer';
  link.textContent = `#${issue.number} ${issue.title}`;
  const facts = [
    issue.overdue && 'Overdue',
    issue.due && `Fix by ${new Date(issue.due).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}`,
    issue.priority && `${issue.priority} priority`,
    issue.status,
  ].filter(Boolean);
  row.append(link);
  if (facts.length) {
    const small = document.createElement('span');
    const text = facts.join(' · ');
    small.textContent = text[0].toUpperCase() + text.slice(1);
    row.append(small);
  }
  return row;
}

function stepGroup(name, hint, issues, none) {
  const title = document.createElement('h3');
  title.textContent = `${name} (${issues.length})`;
  const about = document.createElement('p');
  about.className = 'hint';
  about.textContent = issues.length ? hint : none;
  const list = document.createElement('ul');
  list.append(...issues.map(stepRow));
  return issues.length ? [title, about, list] : [title, about];
}

function clearSteps() {
  $('steps').replaceChildren();
  $('steps-note').hidden = true;
}

function noteSteps(text) {
  $('steps-note').textContent = text;
  $('steps-note').hidden = !text;
}

/** Never rejects: when GitHub can't be read, only this list says so. */
async function showSteps() {
  const asked = generation;
  noteSteps('Asking GitHub…');
  try {
    const response = await fetch(ISSUES_API, {
      headers: { Accept: 'application/vnd.github+json' },
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) throw new Error(String(response.status));
    const answer = await response.json();
    if (!Array.isArray(answer)) throw new Error('not a list');
    if (asked !== generation) return; // signed out meanwhile
    const issues = answer.map(readIssue).filter(Boolean).sort(inOrder);
    const waiting = issues.filter((issue) => issue.status === 'blocked');
    const risky = (issue) => issue.overdue || issue.error || ['critical', 'high'].includes(issue.priority);
    $('steps').replaceChildren(
      ...stepGroup('Open risks', 'Errors, and issues that are overdue or marked critical or high priority. Blocked issues are a risk too: see Waiting.', issues.filter(risky), 'No errors, and nothing overdue or high priority.'),
      ...stepGroup('Next steps', 'What can be worked on now, in this order.', issues.filter((issue) => issue.status !== 'blocked'), 'Nothing to do right now.'),
      ...stepGroup('Waiting', 'Blocked: each waits for something else to finish first.', waiting, 'Nothing is blocked.'),
    );
    noteSteps(answer.length < 100 ? '' : 'Only the newest 100 open issues and pull requests are read, so older ones can be missing.');
  } catch {
    if (asked !== generation) return;
    clearSteps();
    noteSteps("The issues can't be read from GitHub right now. Open them with the link above, or reload in a few minutes.");
  }
}
