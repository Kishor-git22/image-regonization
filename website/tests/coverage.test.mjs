// The coverage converter (#387): node --test tests/coverage.test.mjs
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { lineHits, toLcov } from './coverage.mjs';

const source = ['function a() {', '  // note', '', '  return 1;', '}', 'function b() {', '  return 2;', '}'].join('\n');
const entry = {
  source,
  functions: [
    { ranges: [{ startOffset: 0, endOffset: source.length, count: 1 }] },
    { ranges: [{ startOffset: 0, endOffset: source.indexOf('}') + 1, count: 2 }] },
    { ranges: [{ startOffset: source.indexOf('function b'), endOffset: source.length, count: 0 }] },
  ],
};

test('lines take the innermost range, and skip blanks, comments and lone braces', () => {
  assert.deepEqual([...lineHits(entry)], [
    [1, 2],
    [4, 2],
    [6, 0],
    [7, 0],
  ]);
});

test('lcov lists every line with its count and the totals', () => {
  assert.equal(
    toLcov(new Map([['website/errors.js', new Map([[4, 2], [1, 2], [7, 0]])]])),
    'SF:website/errors.js\nDA:1,2\nDA:4,2\nDA:7,0\nLF:3\nLH:2\nend_of_record\n',
  );
});

test('every script of the site has its coverage recorded by some test file', () => {
  const site = new URL('../', import.meta.url);
  const specs = readdirSync(new URL('tests/', site)).filter((name) => name.endsWith('.spec.ts'));
  const recorded = specs.flatMap((name) => [...readFileSync(new URL(`tests/${name}`, site), 'utf8').matchAll(/^recordCoverage\((.*)\);$/gm)].flatMap(([, names]) => names.match(/[\w-]+\.js/g)));
  assert.deepEqual(readdirSync(site).filter((name) => name.endsWith('.js') && !recorded.includes(name)), []);
});
