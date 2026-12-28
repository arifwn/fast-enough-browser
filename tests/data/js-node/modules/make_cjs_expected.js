// Writes cjs_expected.json: what Node prints for each program of
// cjs_cases.json. Run with Node:
// `node tests/data/js-node/modules/make_cjs_expected.js`.
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');

const cases = JSON.parse(
  fs.readFileSync(path.join(__dirname, 'cjs_cases.json'), 'utf8'));
const expected = {};
const scratch = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'cjs-')));
const preload = path.join(scratch, 'print.js');
fs.writeFileSync(preload,
                 "globalThis.print = (...a) => console.log(a.join(' '));\n");

for (const [name, { tree, main }] of Object.entries(cases)) {
  const root = path.join(scratch, name);
  for (const [file, content] of Object.entries(tree)) {
    const full = path.join(root, file);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    if (typeof content === 'string') fs.writeFileSync(full, content);
    else fs.symlinkSync(content.symlink, full);
  }
  expected[name] = execFileSync(
    process.execPath, ['--require', preload, main],
    { cwd: root, encoding: 'utf8' }).split('\n').slice(0, -1);
}
fs.rmSync(scratch, { recursive: true });

fs.writeFileSync(path.join(__dirname, 'cjs_expected.json'),
                 `${JSON.stringify(expected, null, 1)}\n`);
