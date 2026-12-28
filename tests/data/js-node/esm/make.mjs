// Rebuilds expected.txt: what Node prints for probe.mjs in the tree.
//   node tests/data/js-node/esm/make.mjs
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const here = import.meta.dirname;
const tree = JSON.parse(fs.readFileSync(path.join(here, 'resolve-tree.json'), 'utf8'));
const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'esm-')));
for (const [name, content] of Object.entries(tree)) {
  fs.mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
  fs.writeFileSync(path.join(root, name), content);
}
fs.copyFileSync(path.join(here, 'probe.mjs'), path.join(root, 'probe.mjs'));
const output = execFileSync(process.execPath,
  [path.join(root, 'probe.mjs'), path.join(here, 'cases.json')],
  { cwd: root, encoding: 'utf8' });
fs.writeFileSync(path.join(here, 'expected.txt'), output);
fs.rmSync(root, { recursive: true });
