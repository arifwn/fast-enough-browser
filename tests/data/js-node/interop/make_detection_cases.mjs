// Writes detection_cases.json: require() of files whose syntax decides what
// they are, with what Node prints for them.
//   node make_detection_cases.mjs
//
// A file is given as its lines. Syntax errors print their name only, since
// the parsers word them differently; <dir> is the program's directory and
// <pid> its process.

import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

const attempt = [
  'const attempt = (name) => {',
  '  try {',
  '    console.log(name, require(name));',
  '  } catch (e) {',
  '    const message = e.name === "SyntaxError" ? ""',
  '      : e.message.split(__dirname).join("<dir>");',
  '    console.log(name, e.name, e.code, message);',
  '  }',
  '};',
];
const P = ['{}'];
const commonjs = ['{ "type": "commonjs" }'];

// The tree of one `require` of `request` by main.js.
const one = (request, files) => ({
  'package.json': P,
  'main.js': [...attempt, `attempt('${request}');`],
  ...files,
});

const cases = {
  'import': one('./x.js', {
    'x.js': ["import { sep } from 'node:path';", 'export const a = sep;'],
  }),
  'export': one('./x.js', { 'x.js': ['export default 1;'] }),
  'top-level await': one('./x.js', { 'x.js': ["console.log('x'); await 1;"] }),
  'top-level for await': one('./x.js', { 'x.js': ['for await (const a of []) {}'] }),
  'import.meta': one('./x.js', {
    'x.js': ["export const name = import.meta.url.split('/').pop();"],
  }),
  'no extension': one('./x', { x: ['export default 1;'] }),
  'another extension': one('./x.foo', { 'x.foo': ['export default 1;'] }),
  'another extension under commonjs': one('./x.foo', {
    'package.json': commonjs,
    'x.foo': ['export default 1;'],
  }),
  'no extension under module': one('./x', {
    'package.json': ['{ "type": "module" }'],
    'main.js': [
      "import { createRequire } from 'node:module';",
      "console.log(createRequire(import.meta.url)('./x'));",
    ],
    x: ['export default 1;'],
  }),
  'no package.json': {
    'main.js': [...attempt, "attempt('./x.js');"],
    'x.js': ['export default 1;'],
  },
  'an unknown type': one('./p/x.js', {
    'p/package.json': ['{ "type": "weird" }'],
    'p/x.js': ['export default 1;'],
  }),
  'inside node_modules': one('d', { 'node_modules/d/index.js': ['export default 1;'] }),
  'a hashbang': one('./x.js', { 'x.js': ['#!/usr/bin/env node', 'export default 3;'] }),
  'module.exports as an export name': one('./x.js', {
    'x.js': ["const a = 5; export { a as 'module.exports' };"],
  }),
  'a wrapper name declared again': one('./x.js', {
    'x.js': ['const module = 1; const require = 2; console.log(module + require);'],
  }),
  'what CommonJS can parse stays CommonJS': one('./x.js', {
    'x.js': ['var await = 1; await (1); import("fs"); module.exports = 2;'],
  }),
  'await inside a function': one('./x.js', { 'x.js': ['function f() { await 1; }'] }),
  'await that no module allows either': one('./x.js', { 'x.js': ['await 1; return;'] }),
  'type commonjs': {
    'package.json': commonjs,
    'main.js': [
      ...attempt,
      "for (const name of ['./a.js', './b.js', './c.js', './d', './e.js', './e.js']) {",
      '  attempt(name);',
      '}',
    ],
    'a.js': ['export default 1;'],
    'b.js': ['console.log(import.meta);'],
    'c.js': ['await 1;'],
    d: ["import 'fs';"],
    'e.js': ['const = 1;'],
  },
  'a .cjs file': one('./x.cjs', { 'x.cjs': ['export default 1;'] }),
  'broken both ways': {
    'package.json': P,
    'main.js': [...attempt, "attempt('./a.js'); attempt('./b.js'); attempt('./c.js');"],
    'a.js': ['const = 1;'],
    'b.js': ["import a from 'fs';", 'const = 1;'],
    'c.js': ['export const a = ;'],
  },
  'an imported file with no type, which warns': one('./x.js', {
    'x.js': ["import y from './y.js'; import z from './z.js'; export default y + z;"],
    'y.js': ['export default 7;'],
    'z.js': ['export default 1;'],
  }),
  'loaded once': {
    'package.json': P,
    'main.js': [
      "const a = require('./x.js');",
      "const b = require('./x.js');",
      "console.log(a === b, require('./y.mjs').default === a.default);",
      "import('./x.js').then((ns) => console.log(ns === a, ns.default === a.default));",
    ],
    'x.js': ["console.log('x'); export default {};"],
    'y.mjs': ["import a from './x.js'; export default a;"],
  },
  'import() before require': {
    'package.json': P,
    'main.js': [
      "import('./x.js').then((ns) => console.log(require('./x.js') === ns, ns));",
    ],
    'x.js': ["console.log('x'); export const a = 1;"],
  },
  'a cycle back to CommonJS': {
    'package.json': P,
    'main.js': [...attempt, "attempt('./x.js');"],
    'x.js': ["import './main.js';"],
  },
  '_compile with no file': {
    'package.json': P,
    'main.js': [
      "const Module = require('node:module');",
      "const m = new Module(__dirname + '/z.js', module);",
      "m._compile('export default 4;', __dirname + '/z.js');",
      'console.log(m.exports);',
    ],
  },
  '_compile as a module': {
    'package.json': P,
    'main.js': [
      "const Module = require('node:module');",
      'const m = new Module(__filename, module);',
      "m._compile('export default 9', __filename, 'module');",
      'console.log(m.exports);',
    ],
  },
};

const results = [];
for (const [name, files] of Object.entries(cases)) {
  const directory = realpathSync(mkdtempSync(join(tmpdir(), 'detection-')));
  for (const [file, lines] of Object.entries(files)) {
    mkdirSync(dirname(join(directory, file)), { recursive: true });
    writeFileSync(join(directory, file), `${lines.join('\n')}\n`);
  }
  const done = spawnSync(process.execPath, ['main.js'], { cwd: directory, encoding: 'utf8' });
  if (done.status !== 0) throw new Error(`${name}: ${done.stderr}`);
  const stderr = done.stderr.split(directory).join('<dir>')
    .replace(/\(node:\d+\)/g, '(node:<pid>)');
  results.push({ name, files, stdout: done.stdout, stderr });
  process.stdout.write(`=== ${name}\n${done.stdout}${stderr}`);
  rmSync(directory, { recursive: true });
}
writeFileSync(new URL('detection_cases.json', import.meta.url),
  `${JSON.stringify(results, null, 1)}\n`);
