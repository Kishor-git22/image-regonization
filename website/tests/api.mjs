// The ArtLens API's address for every website test, read from scan.js, so a move (#531) changes no test.
import { readFileSync } from 'node:fs';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

/** The address `name` holds in a website script. */
export function addressIn(script, name = 'API') {
  const found = new RegExp(`^ *const ${name} = '(https://[^']+)';$`, 'm').exec(read(`../${script}`));
  if (!found) throw new Error(`no ${name} address in ${script}`);
  return found[1];
}

export const API = addressIn('scan.js');

/** The addresses the API has moved away from, from the phone app: the only other ones a page may still call. */
const FORMER = read('../../mobile/src/settings.ts').match(/FORMER_SERVERS: readonly string\[\] = \[([^\]]*)\]/)[1].match(/https:[^']+/g) ?? [];

/** What a Content-Security-Policy lets the pages call, without the API's former addresses. */
export function callable(policy) {
  const sources = policy.split('; ').find((part) => part.startsWith('connect-src ')).split(' ').slice(1);
  return sources.filter((source) => source === API || !FORMER.includes(source));
}
