// The Vercel build step for error reporting (#387): node --test tests/glitchtip-config.test.mjs
import assert from 'node:assert/strict';
import { mkdtemp, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { configFor, main } from '../scripts/glitchtip-config.mjs';

const SAMPLE = ['abcdef01', '23456789'].join('').repeat(2); // made up, built at runtime

test('a good DSN gives the key and project', () => {
  assert.deepEqual(configFor(`https://${SAMPLE}@app.glitchtip.com/42`), { key: SAMPLE, project: '42' });
  assert.deepEqual(configFor(` https://${SAMPLE}@app.glitchtip.com/42\n`), { key: SAMPLE, project: '42' });
});

test('unset or empty means off', () => {
  assert.deepEqual(configFor(undefined), {});
  assert.deepEqual(configFor(''), {});
  assert.deepEqual(configFor('   '), {});
});

for (const bad of [
  `http://${SAMPLE}@app.glitchtip.com/42`,
  `https://${SAMPLE}@evil.example/42`,
  `https://${SAMPLE}@app.glitchtip.com.evil.example/42`,
  'https://short@app.glitchtip.com/42',
  `https://${SAMPLE}@app.glitchtip.com/x`,
  `https://${SAMPLE}:secret@app.glitchtip.com/42`,
  'not a dsn',
]) {
  test(`refused without printing it: ${bad.slice(0, 20)}…`, () => {
    assert.throws(() => configFor(bad), (error) => !error.message.includes(bad) && !error.message.includes(SAMPLE));
  });
}

test('main writes the config file', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'glitchtip-'));
  const out = join(dir, 'glitchtip.json');
  await main({ GLITCHTIP_DSN_WEBSITE: `https://${SAMPLE}@app.glitchtip.com/42` }, out);
  assert.deepEqual(JSON.parse(await readFile(out, 'utf8')), { key: SAMPLE, project: '42' });
  await main({}, out);
  assert.deepEqual(JSON.parse(await readFile(out, 'utf8')), {});
});
