// Writes stdin.json: what Node 26.15.0 prints for each case in stdin_cases.json,
// given its standard input. Run: node stdin.mjs
import { spawn } from 'node:child_process';
import { closeSync, openSync, readFileSync, writeFileSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const here = import.meta.dirname;
const cases = JSON.parse(readFileSync(join(here, 'stdin_cases.json'), 'utf8'));
const scratch = mkdtempSync(join(tmpdir(), 'stdin-'));
const results = {};

for (const [name, { code, feed }] of Object.entries(cases)) {
  let input = 'pipe';
  if (feed.file !== undefined) {
    const path = join(scratch, name);
    writeFileSync(path, feed.file);
    input = openSync(path, 'r');
  } else if (feed.devnull) {
    input = 'ignore';
  }
  const child = spawn(process.execPath, ['-e', code], { stdio: [input, 'pipe', 'pipe'] });
  let stdout = '';
  child.stdout.on('data', (d) => { stdout += d; });
  // A chunk is written once the program has printed what the one before led to.
  const chunks = [...(feed.chunks ?? [])];
  const after = () => {
    if (chunks.length === 0) {
      if (!feed.keepOpen) child.stdin.end();
      return;
    }
    child.stdin.write(chunks.shift());
    setTimeout(after, 250);
  };
  if (child.stdin) setTimeout(after, 250);
  const status = await new Promise((resolve) => child.on('close', resolve));
  if (typeof input === 'number') closeSync(input);
  results[name] = { stdout, status };
}
writeFileSync(join(here, 'stdin.json'), `${JSON.stringify(results, null, 2)}\n`);
