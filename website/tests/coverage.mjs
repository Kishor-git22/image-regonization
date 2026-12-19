// Turns the Chromium JS coverage saved by the Playwright tests (coverage/raw/*.json) into
// coverage/lcov.info for SonarCloud (#387). Line coverage: a line counts as run when the innermost
// V8 range around its first character ran. Blank and comment-only lines are left out.
// Usage: node tests/coverage.mjs   (after `playwright test`)
import { mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = new URL('../coverage/', import.meta.url);
const raw = new URL('raw/', root);

export function lineHits(entry) {
  const ranges = entry.functions.flatMap((fn) => fn.ranges);
  const hits = new Map();
  let offset = 0;
  entry.source.split('\n').forEach((text, index) => {
    const code = text.trim();
    const start = offset + text.length - text.trimStart().length;
    offset += text.length + 1;
    if (!code || code.startsWith('//') || code === '}' || code === '})();') return;
    let best = null;
    for (const range of ranges) {
      if (range.startOffset <= start && start < range.endOffset && (!best || range.endOffset - range.startOffset < best.endOffset - best.startOffset)) best = range;
    }
    hits.set(index + 1, best ? best.count : 0);
  });
  return hits;
}

export function toLcov(files) {
  return [...files]
    .map(([path, hits]) => {
      const lines = [...hits].sort(([a], [b]) => a - b);
      return [`SF:${path}`, ...lines.map(([line, count]) => `DA:${line},${count}`), `LF:${lines.length}`, `LH:${lines.filter(([, count]) => count > 0).length}`, 'end_of_record'].join('\n');
    })
    .join('\n') + '\n';
}

export async function main() {
  const files = new Map();
  let names = [];
  try {
    names = await readdir(raw);
  } catch {
    console.log('No coverage recorded.');
    return;
  }
  for (const name of names.filter((file) => file.endsWith('.json'))) {
    for (const entry of JSON.parse(await readFile(new URL(name, raw), 'utf8'))) {
      const path = `website${new URL(entry.url).pathname}`;
      const merged = files.get(path) || new Map();
      for (const [line, count] of lineHits(entry)) merged.set(line, (merged.get(line) || 0) + count);
      files.set(path, merged);
    }
  }
  await mkdir(root, { recursive: true });
  await writeFile(new URL('lcov.info', root), toLcov(files));
  await rm(raw, { recursive: true, force: true });
  console.log(`coverage/lcov.info written for ${files.size} file(s).`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
