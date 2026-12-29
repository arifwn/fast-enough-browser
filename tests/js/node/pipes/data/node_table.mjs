// Writes NAME.json from NAME_cases.json: what Node 26.15.0 prints for each
// program, run in a new directory with its files beside it.
// Run: node node_table.mjs spawn fork
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const here = import.meta.dirname;
for (const table of process.argv.slice(2)) {
  const cases = JSON.parse(readFileSync(join(here, `${table}_cases.json`), 'utf8'));
  const results = {};
  for (const [name, files] of Object.entries(cases)) {
    const cwd = mkdtempSync(join(tmpdir(), 'table-'));
    for (const [file, text] of Object.entries(files)) writeFileSync(join(cwd, file), text);
    mkdirSync(join(cwd, 'sub'));
    const run = spawnSync(process.execPath, ['main.js'], { cwd, encoding: 'utf8', timeout: 30000 });
    results[name] = { stdout: run.stdout, stderr: run.stderr, status: run.status };
  }
  writeFileSync(join(here, `${table}.json`), `${JSON.stringify(results, null, 2)}\n`);
}
