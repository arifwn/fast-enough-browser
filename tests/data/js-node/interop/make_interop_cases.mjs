// Writes interop_cases.json: small programs that mix require() and import,
// with what Node prints for them.
//   node make_interop_cases.mjs
//
// A file is given as its lines. Each program prints only what does not differ
// between Node and fastenough.js by design (no stack traces, no paths).

import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

// Prints an error that require() threw, without the directory it names.
const attempt = [
  'const attempt = (name) => {',
  '  try {',
  '    console.log(name, require(name));',
  '  } catch (e) {',
  '    const message = e.message.split(__dirname).join("<dir>");',
  '    console.log(name, e.constructor.name, e.code, message);',
  '  }',
  '};',
];

const importing = {
  'named exports': {
    'main.mjs': [
      "import d, { a, b, 'c-d' as cd } from './c.cjs';",
      "import * as ns from './c.cjs';",
      'console.log(a, b, cd, d.a, ns);',
    ],
    'c.cjs': ['exports.a = 1; exports.b = 2; exports["c-d"] = 3;'],
  },
  'reexport chain': {
    'main.mjs': ["import * as ns from './a.cjs'; console.log(ns);"],
    'a.cjs': ["module.exports = require('./b');"],
    'b.js': ["module.exports = require('./c.cjs');"],
    'c.cjs': ["module.exports = require('./d');"],
    'd.js': ['exports.deep = 4; exports.er = 5;'],
  },
  'reexport cycle': {
    'main.mjs': ["import * as ns from './a.cjs'; console.log(ns);"],
    'a.cjs': ["exports.a = 1; module.exports = require('./b.cjs');"],
    'b.cjs': ["exports.b = 2; module.exports = require('./a.cjs');"],
  },
  'babel and typescript star exports': {
    'main.mjs': ["import * as ns from './a.cjs'; console.log(ns);"],
    'a.cjs': [
      '"use strict";',
      "Object.defineProperty(exports, '__esModule', { value: true });",
      "var _b = require('./b.cjs');",
      'Object.keys(_b).forEach(function (k) {',
      "  if (k === 'default' || k === '__esModule') return;",
      '  Object.defineProperty(exports, k, { enumerable: true, get: function () { return _b[k]; } });',
      '});',
      "__exportStar(require('./c.cjs'), exports);",
      'function __exportStar(m, to) { for (var p in m) to[p] = m[p]; }',
    ],
    'b.cjs': ['exports.fromB = 1;'],
    'c.cjs': ['exports.fromC = 2;'],
  },
  '__esModule with a default': {
    'main.mjs': [
      "import d, * as ns from './c.cjs';",
      "import { default as e } from './c.cjs';",
      'console.log(d, e === d, ns);',
    ],
    'c.cjs': [
      "Object.defineProperty(exports, '__esModule', { value: true });",
      "exports.default = 'the default'; exports.x = 1;",
    ],
  },
  'exports changed after loading': {
    'main.mjs': [
      "import d, { a } from './c.cjs';",
      "import * as ns from './c.cjs';",
      "d.change();",
      "setTimeout(() => console.log(a, ns.a, d.a, ns.late), 5);",
    ],
    'c.cjs': [
      'exports.a = 1;',
      'exports.change = () => { exports.a = 2; exports.late = 3; };',
      "if (false) exports.late = 0;",
    ],
  },
  'a getter that throws and a name never set': {
    'main.mjs': ["import * as ns from './c.cjs'; console.log(ns);"],
    'c.cjs': [
      "Object.defineProperty(exports, 'bad', { enumerable: true, get: function () { return q.p; } });",
      'if (false) exports.never = 1;',
    ],
  },
  'module.exports is not an object': {
    'main.mjs': ["import d, * as ns from './c.cjs'; console.log(d, ns);"],
    'c.cjs': ["exports.a = 1; module.exports = 'text';"],
  },
  'a module required first': {
    'main.mjs': [
      "import { createRequire } from 'node:module';",
      'const require = createRequire(import.meta.url);',
      "const first = require('./c.cjs');",
      "const ns = await import('./c.cjs');",
      'console.log(ns.default === first, ns.a);',
    ],
    'c.cjs': ["console.log('once'); exports.a = 1;"],
  },
};

const requiring = {
  'the namespace': {
    'main.js': [
      "const a = require('./a.mjs');",
      "console.log(a, Object.keys(a), a === require('./a.mjs'));",
      "import('./a.mjs').then((ns) => console.log(ns === a, ns, ns.a === a.a));",
      "console.log(module.children.length, require.cache[require.resolve('./a.mjs')].exports === a);",
      "console.log(require.cache[require.resolve('./a.mjs')].loaded);",
    ],
    'a.mjs': ["export const a = {}; export default 'd';"],
  },
  '__esModule and module.exports': {
    'main.js': [
      "console.log(require('./none.mjs'), require('./own.mjs'));",
      "console.log(require('./def.mjs'), require('./def.mjs').__esModule);",
      "console.log(require('./as.mjs'), require('./zero.mjs'));",
      "console.log(require('./typed/t.js'));",
    ],
    'none.mjs': ['export const n = 1;'],
    'own.mjs': ['export default 1; export const __esModule = false;'],
    'def.mjs': ['export default function f() {}; export const q = 2;'],
    'as.mjs': ['export default 1; const x = { y: 2 }; export { x as "module.exports" };'],
    'zero.mjs': ['const v = 0; export { v as "module.exports" };'],
    'typed/package.json': ['{"type": "module"}'],
    'typed/t.js': ['export const t = 2;'],
  },
  'bindings stay live': {
    'main.js': [
      "const a = require('./a.mjs'), b = require('./b.mjs');",
      'console.log(a.n, b.n); a.up(); b.up(); console.log(a.n, b.n, b.default);',
    ],
    'a.mjs': ['export let n = 1; export function up() { n++; }'],
    'b.mjs': ['export let n = 1; export function up() { n++; } export default 0;'],
  },
  'a graph of both kinds': {
    'main.js': ["console.log(require('./a.mjs').all);"],
    'a.mjs': [
      "import b from './b.cjs';",
      "import { c } from './c.mjs';",
      "import d from './d.json' with { type: 'json' };",
      "import { join } from 'node:path';",
      "console.log('a');",
      "export const all = [b, c, d.d, join('x', 'y')].join();",
    ],
    'b.cjs': ["console.log('b'); module.exports = require('./e.mjs').e;"],
    'c.mjs': ["console.log('c'); export const c = 'C';"],
    'd.json': ['{"d": "D"}'],
    'e.mjs': ["console.log('e'); export const e = 'E';"],
  },
  'errors': {
    'main.js': [
      ...attempt,
      "attempt('./bad.mjs');",
      "attempt('./bad.mjs');",
      "attempt('./missing.mjs');",
      "attempt('./export.mjs');",
      "attempt('./json.mjs');",
      'let first, second;',
      "try { require('./bad.mjs'); } catch (e) { first = e; }",
      "try { require('./bad.mjs'); } catch (e) { second = e; }",
      'console.log(first === second, Object.keys(require.cache).length, module.children.length);',
    ],
    'bad.mjs': ["console.log('bad runs'); throw new TypeError('boom');"],
    'export.mjs': ["import { nope } from './empty.mjs';"],
    'empty.mjs': [''],
    'json.mjs': ["import d from './d.json';"],
    'd.json': ['{}'],
  },
  'top-level await': {
    'main.js': [
      ...attempt,
      "attempt('./tla.mjs');",
      "attempt('./parent.mjs');",
      "attempt('./tla.mjs');",
      'console.log(Object.keys(require.cache).length);',
    ],
    'tla.mjs': ['await 0; export const a = 1;'],
    'parent.mjs': ["import './tla.mjs'; export const b = 2;"],
  },
  'cycles': {
    'main.js': [
      ...attempt,
      "attempt('./through-cjs.mjs');",
      "attempt('./through-import.mjs');",
      "attempt('./deep.mjs');",
      "attempt('./own.mjs');",
    ],
    'through-cjs.mjs': ["import './back.cjs'; export const a = 1;"],
    'back.cjs': [...attempt, "attempt('./through-cjs.mjs');"],
    'through-import.mjs': ["import './through-import.cjs'; export const a = 1;"],
    'through-import.cjs': ["require('./through-import.mjs');"],
    'deep.mjs': ["import './mid.mjs'; export const k = 1;"],
    'mid.mjs': ["import './deep.cjs';"],
    'deep.cjs': [...attempt, "attempt('./mid.mjs'); attempt('./deep.mjs');"],
    'own.mjs': [
      "import { createRequire } from 'node:module';",
      'export const own = 1;',
      'const require = createRequire(import.meta.url);',
      "try { require('./own.mjs'); } catch (e) { console.log(e.code); }",
    ],
  },
  'a cycle in the main ES module': {
    'main.mjs': ["import './c.cjs'; export const k = 1;"],
    'c.cjs': ["try { require('./main.mjs'); } catch (e) { console.log(e.code); }"],
  },
  'top-level await runs nothing': {
    'main.js': [
      'const show = (e) => console.log(e.name, e.code, Object.keys(e),',
      '  e.message.split(__dirname).join("<dir>"),',
      '  e.requireStack.map((s) => s.slice(__dirname.length)));',
      "try { require('./t.mjs'); } catch (e) { show(e); }",
      "try { require('./t.mjs'); } catch (e) { console.log(e.code); }",
      'console.log(Object.keys(require.cache).length, module.children.length);',
      "import('./t.mjs').then((ns) => console.log('imported', ns.a));",
    ],
    's.mjs': ["console.log('dependency');"],
    't.mjs': [
      "import './s.mjs'; console.log('before'); await null;",
      "console.log('after'); export const a = 1;",
    ],
  },
  'top-level await that import has finished': {
    'main.js': [
      ...attempt,
      "import('./t.mjs').then(() => {",
      "  attempt('./t.mjs');",
      "  attempt('./u.mjs');",
      '});',
    ],
    't.mjs': ['await null; export const a = 1;'],
    'u.mjs': ["import './t.mjs';"],
  },
  'top-level await that import is evaluating': {
    'main.js': [
      ...attempt,
      "import('./t.mjs').then(() => console.log('t done'));",
      "setTimeout(() => { attempt('./t.mjs'); attempt('./e.mjs'); }, 3);",
    ],
    't.mjs': ['await new Promise((r) => setTimeout(r, 30));'],
    'e.mjs': ["console.log('e'); import './t.mjs';"],
  },
  'top-level await that import has failed': {
    'main.js': [
      ...attempt,
      "import('./t.mjs').catch((e) => { console.log(e.message); attempt('./t.mjs'); });",
    ],
    't.mjs': ["await null; throw new Error('boom');"],
  },
  'a cycle through a CommonJS file that import is evaluating': {
    'main.mjs': ["import x from './c.cjs'; console.log('main', x);"],
    'c.cjs': [
      ...attempt,
      "exports.a = 1; attempt('./e.mjs'); attempt('./e.mjs'); exports.b = 2;",
      "setTimeout(() => attempt('./e.mjs'), 1);",
    ],
    'e.mjs': ["console.log('e'); import v from './c.cjs'; export const w = v;"],
  },
  'a cycle through a CommonJS file that require is running': {
    'main.js': ["require('./c.cjs');"],
    'c.cjs': [
      ...attempt,
      "exports.a = 1; attempt('./e.mjs'); attempt('./e.mjs'); exports.b = 2;",
      "setTimeout(() => attempt('./e.mjs'), 1);",
    ],
    'e.mjs': ["import './s.mjs'; import v from './c.cjs'; export const w = v;"],
    's.mjs': ["console.log('s');"],
  },
  'a cycle found deeper in the graph': {
    'main.mjs': ["import './c.cjs'; import './d.cjs';"],
    'd.cjs': [...attempt, "attempt('./e.mjs');"],
    'c.cjs': [...attempt, "attempt('./e.mjs');"],
    'e.mjs': ["import './s.mjs'; import './f.mjs'; export const ok = 1;"],
    'f.mjs': ["export * from './c.cjs';"],
    's.mjs': ["console.log('s');"],
  },
  'a cycle before top-level await': {
    'main.js': ["require('./c.cjs');"],
    'c.cjs': [...attempt, "attempt('./e.mjs');"],
    'e.mjs': ["import './c.cjs'; await 1;"],
  },
  'a cycle to ES modules that are being evaluated': {
    'main.mjs': ["import './a.mjs'; console.log('main');"],
    'a.mjs': ["import './c.cjs';"],
    'c.cjs': [
      ...attempt,
      "attempt('./e.mjs'); attempt('./a.mjs'); attempt('./main.mjs');",
    ],
    'e.mjs': ["import './a.mjs';"],
  },
  'a CommonJS file of the graph that has not run yet': {
    'main.mjs': ["import './c.cjs'; import './d.cjs'; console.log('main');"],
    'c.cjs': [...attempt, "attempt('./e.mjs'); console.log('c done');"],
    'd.cjs': ["console.log('d'); exports.d = 1;"],
    'e.mjs': ["import d from './d.cjs'; export const w = d;"],
  },
  'required while the graph waits for it': {
    'main.mjs': ["import './c.cjs'; import './f.mjs'; console.log('main');"],
    'c.cjs': ["console.log('c', require('./f.mjs'));"],
    'f.mjs': ["console.log('f'); export const q = 1;"],
  },
};

const root = mkdtempSync(join(tmpdir(), 'interop-'));
const results = {};
let number = 0;
for (const [group, programs] of Object.entries({ importing, requiring })) {
  results[group] = [];
  for (const [name, files] of Object.entries(programs)) {
    const directory = join(root, `${number += 1}`);
    for (const [file, lines] of Object.entries(files)) {
      mkdirSync(dirname(join(directory, file)), { recursive: true });
      writeFileSync(join(directory, file), `${lines.join('\n')}\n`);
    }
    const main = 'main.js' in files ? 'main.js' : 'main.mjs';
    const done = spawnSync(process.execPath, [main], { cwd: directory, encoding: 'utf8' });
    if (done.status !== 0 || done.stderr) throw new Error(`${name}: ${done.stderr}`);
    results[group].push({ name, main, files, stdout: done.stdout });
    process.stdout.write(`=== ${name}\n${done.stdout}`);
  }
}
rmSync(root, { recursive: true });
writeFileSync(new URL('interop_cases.json', import.meta.url),
  `${JSON.stringify(results, null, 1)}\n`);
