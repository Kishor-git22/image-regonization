// The API's address is written in several files. When it moves (#531), all of them must move together.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { addressIn, API, callable } from './api.mjs';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('the address is a plain https origin', () => assert.equal(new URL(API).origin, API));

for (const [script, name, path] of [['team.js', 'API', ''], ['live.js', 'LIVE_API', '/live'], ['updates.js', 'API', '/updates']])
  test(`${script} calls the same API as the scanner`, () => assert.equal(addressIn(script, name), `${API}${path}`));

test('the security policy lets the pages call it', () => {
  const policy = JSON.parse(read('../vercel.json')).headers.flatMap((rule) => rule.headers).find((header) => header.key === 'Content-Security-Policy');
  assert.ok(callable(policy.value).includes(API), policy.value);
});

test('the API docs name it', () => {
  assert.deepEqual(JSON.parse(read('../../api-docs/openapi.json')).servers, [{ url: API }]);
  assert.equal(/^export ARTLENS_API="([^"]+)"$/m.exec(read('../../api-docs/index.mdx'))[1], API);
});
