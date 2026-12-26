// Local syntax gate for every deployed module. `node --check` needs
// ESM context (package.json "type": "module" provides it); sdk imports
// are not resolved by --check, so this validates grammar, not linking —
// linking is proven by `npx tgcloud push` / `npx tgcloud run`.

import { execFileSync } from 'node:child_process';
import { readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

const tgcloudDir = new URL('../tgcloud', import.meta.url).pathname;

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* walk(path);
    else if (path.endsWith('.js')) yield path;
  }
}

let failed = 0;
for (const file of walk(tgcloudDir)) {
  try {
    execFileSync(process.execPath, ['--check', file], { stdio: 'pipe' });
  } catch (e) {
    failed++;
    console.error(`✗ ${relative(tgcloudDir, file)}\n${e.stderr?.toString() || e.message}`);
  }
}
console.log(failed ? `check FAILED (${failed})` : 'check OK: all tgcloud modules parse');
process.exit(failed ? 1 : 0);
