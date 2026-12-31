// Which branches Vercel builds: the free plan allows 100 deployments a day, so the automatic
// pull requests get no preview. Vercel matches branch names with minimatch, as does matchesGlob.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { matchesGlob } from 'node:path';
import { test } from 'node:test';

const { git } = JSON.parse(readFileSync(new URL('../vercel.json', import.meta.url), 'utf8'));

/** Vercel's rule: a branch is built if no rule matches it, or if any matching rule is true. */
function isBuilt(branch) {
  const rules = Object.entries(git.deploymentEnabled).filter(([pattern]) => matchesGlob(branch, pattern));
  return rules.length === 0 || rules.some(([, enabled]) => enabled);
}

for (const branch of [
  'kpi/update',
  'release-please--branches--main--components--artlens',
  'dependabot/npm_and_yarn/website/playwright/test-1.66.0',
  'dependabot/github_actions/actions-1a2b3c',
]) {
  test(`no preview for the automatic branch ${branch}`, () => assert.equal(isBuilt(branch), false));
}

for (const branch of ['main', 'feat/374-status-advice-alerts', 'feat/kpi/update-labels', 'fix/dependabot-labels']) {
  test(`${branch} is still built`, () => assert.equal(isBuilt(branch), true));
}
