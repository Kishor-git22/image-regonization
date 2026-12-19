// Vercel build step (#387): writes glitchtip.json from the GLITCHTIP_DSN_WEBSITE build variable.
// Unset or empty: an empty config, so error reporting stays off. The owner sets the variable in
// Vercel; it is never committed. Only an https DSN on app.glitchtip.com is accepted, and an
// error never prints the value.
import { writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

export const DSN = /^https:\/\/([A-Za-z0-9]{16,64})@app\.glitchtip\.com\/([0-9]{1,10})$/;

export function configFor(value) {
  const dsn = (value || '').trim();
  if (!dsn) return {};
  const match = DSN.exec(dsn);
  if (!match) throw new Error('GLITCHTIP_DSN_WEBSITE must be https://<key>@app.glitchtip.com/<project id>');
  return { key: match[1], project: match[2] };
}

export async function main(env = process.env, out = new URL('../glitchtip.json', import.meta.url)) {
  const config = configFor(env.GLITCHTIP_DSN_WEBSITE);
  await writeFile(out, `${JSON.stringify(config)}\n`);
  console.log(config.key ? 'glitchtip.json written: error reporting on' : 'glitchtip.json written: error reporting off');
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  main().catch((error) => {
    console.error(error.message);
    process.exit(1);
  });
}
