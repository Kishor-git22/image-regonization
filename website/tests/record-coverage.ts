import { randomUUID } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { test } from '@playwright/test';

/** Records Chromium JS coverage of the named page scripts for SonarCloud, for every test in the file that
 *  calls it; tests/coverage.mjs turns the recordings into coverage/lcov.info. */
export function recordCoverage(...scripts: string[]) {
  test.beforeEach(async ({ page, browserName }) => {
    if (browserName === 'chromium') await page.coverage.startJSCoverage({ resetOnNavigation: false });
  });

  test.afterEach(async ({ page, browserName }) => {
    if (browserName !== 'chromium') return;
    const entries = (await page.coverage.stopJSCoverage()).filter((entry) => scripts.includes(new URL(entry.url).pathname));
    if (!entries.length) return;
    const dir = new URL('../coverage/raw/', import.meta.url);
    await mkdir(dir, { recursive: true });
    await writeFile(new URL(`${randomUUID()}.json`, dir), JSON.stringify(entries));
  });
}
