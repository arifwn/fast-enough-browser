// Writes lexer_cases.json, the names Node finds in CommonJS sources:
//   node --expose-internals make_lexer_cases.mjs
//
// "cases" go through `import * as m from './x.cjs'`: the source is written
// behind a `return;` (so that it never runs; Node lexes it all the same) and
// every module it may reexport exports one name of its own, "from:REQUEST".
// "quirks" depend on where the source starts, or are names that Node gives a
// meaning of their own, so they ask Node's lexer (merve) directly.

import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

const compiled = JSON.parse(
  readFileSync(new URL('compiled_sources.json', import.meta.url), 'utf8'));

const babelStar = (from, body) => `var _x = require("${from}");
Object.keys(_x).forEach(function (key) {
  ${body}
});`;
const copy = 'exports[key] = _x[key];';
const getter = 'Object.defineProperty(exports, key, { enumerable: true, get: function () { return _x[key]; } });';
const skip = 'if (key === "default" || key === "__esModule") return;';

const cases = {
  ...compiled,
  // The shapes of the README of cjs-module-lexer.
  'readme-usage': `module.exports.a = 'a';
(function () { exports.b = 'b'; })();
Object.defineProperty(exports, 'c', { value: 'c' });
/* exports.d = 'not detected'; */
if (maybe) module.exports = require('./dep1');
if (another) module.exports = require('./dep2');
module.exports = { a, b: c, d, 'e': f }
Object.defineProperty(module.exports, '__esModule', { value: true })`,
  'readme-scope': `(function (exports, Object) {
  exports.a = 'a';
  exports['b'] = 'b';
  if (false) exports.c = 'c';
})(NOT_EXPORTS, NOT_OBJECT);`,
  'readme-renamed': `(function (e) { e.a = 'a'; e['b'] = 'b'; })(exports);`,
  'readme-getters': `Object.defineProperty(exports, 'a', {
  enumerable: true, get: function () { return q.p; } });
Object.defineProperty(exports, 'b', {
  enumerable: true, get: function () { return q['p']; } });
Object.defineProperty(exports, 'c', { enumerable: true, get () { return b; } });
Object.defineProperty(exports, 'd', { value: 'd' });
Object.defineProperty(exports, '__esModule', { value: true });`,
  'readme-getters-rejected': `Object.defineProperty(exports, 'a', { enumerable: false, get () { return p; } });
Object.defineProperty(exports, 'b', { configurable: true, get () { return p; } });
Object.defineProperty(exports, 'c', { get: () => p });
Object.defineProperty(exports, 'd', { enumerable: true, get: function () { return dynamic(); } });
Object.defineProperty(exports, 'e', { enumerable: true, get () { return 'str'; } });
Object.defineProperties(exports, { f: { value: 1 } });`,
  'readme-object': `module.exports = { a, 'b': b, c: c, ...d };`,
  'readme-object-bails': `module.exports = { a, ...d, b: require('c'), c: "no" };`,
  'readme-reexport-last': `module.exports = require('a');
(module => module.exports = require('b'))(NOT_MODULE);
if (false) module.exports = require('c');`,
  'readme-reexport-spread': `module.exports = require('ignored');
module.exports = { ...require('a'), ...require('b') };`,
  'readme-babel': `"use strict";
exports.__esModule = true;
${babelStar('external', `${skip}\n  ${copy}`)}`,
  'readme-typescript': `"use strict";
function __export(m) { for (var p in m) if (!exports.hasOwnProperty(p)) exports[p] = m[p]; }
Object.defineProperty(exports, "__esModule", { value: true });
__export(require("external"));`,
  // Members.
  'members': `exports.a = 1; exports['b-c'] = 2; exports["d e"] = 3; exports /* c */ . // c
  f = 4; module . exports . g = 5; module.exports["h"] = 6; exports.i == 1;
exports.j += 1; exports.k(); foo.exports.l = 1; myexports.m = 1; exports[n] = 1;
exports['o' + p] = 1; x=exports.q=exports.r=void 0; (exports.s = 1); !exports.t=1;`,
  'escapes': String.raw`exports['\u0061b'] = 1; exports["c\x41d"] = 2; exports['\u{1F600}'] = 3;
exports['e\nf'] = 4; exports['\101'] = 5; exports['g\
h'] = 6; exports['\uD83D\uDE01'] = 7; exports['\uD800'] = 8; exports['\z'] = 9;
exports.\u0062 = 10; module.exports = { '\u0069': j, "k\tl": m };`,
  'unicode': `exports.é = 1; exports.π2 = 2; exports.$_ = 3; exports.a—b = 4; exports.ﬁ = 5;
exports.\u{1D4B3} = 6; module.exports = { ü, 'é è': x };`,
  'literal': `module.exports = { a, b: c, 'd': e, "f": g, h: require('./h'), i };`,
  'literal-bails': `module.exports = { a, b: 1, c };`,
  'literal-method': `module.exports = { a, b() {}, c };`,
  'literal-nested': `module.exports = { a, b: { c: 1 }, d };`,
  'literal-member': `module.exports = { a: b.c, d };`,
  'literal-spread': `module.exports = { ...a, b, ...require('./x'), c, ...d.e, f };`,
  'literal-string-only': `module.exports = { 'a', b };`,
  'reexport-reset': `module.exports = require('./a'); module.exports = 1;`,
  'reexport-comment': `module.exports = /* c */ require ( // c
  './a' );`,
  'reexport-variable': `module.exports = require(name); module.exports = require('./a' + 1);`,
  'define-second': `Object.defineProperty(exports, 'a', { value: 1 });
Object.defineProperty(exports, 'a', { get: () => 2 });
Object.defineProperty(exports, 'b', { get: () => 2 });`,
  'define-computed': `Object.defineProperty(exports, key, { value: 1 });
Object.defineProperty(other, 'a', { value: 1 });`,
  // Star exports.
  'star-copy': babelStar('./s', `${skip}\n  ${copy}`),
  'star-getter': babelStar('./s', `${skip}\n  ${getter}`),
  'star-has-own': babelStar('./s', `${skip}
  if (Object.prototype.hasOwnProperty.call(_names, key)) return;
  if (key in exports && exports[key] === _x[key]) return;
  ${getter}`),
  'star-not-default': babelStar('./s', `if (key !== "default") ${copy}`),
  'star-not-default-own': babelStar('./s', `if (key !== 'default' && !_names.hasOwnProperty(key)) ${copy}`),
  'star-not-default-object': babelStar('./s', `if (key !== 'default' && !Object.hasOwnProperty.call(n, key)) ${copy}`),
  'star-other-key': babelStar('./s', `if (key !== "default") exports[k] = _x[key];`),
  'star-other-body': babelStar('./s', `if (key !== "default") other[key] = _x[key];`),
  'star-interop': `var _x = _interopRequireWildcard(require("./s"));
Object.keys(_x).forEach(function (k) { if (k !== "default") exports[k] = _x[k]; });`,
  'star-nested': `function f() { var _x = require("./s");
Object.keys(_x).forEach(function (k) { if (k !== "default") exports[k] = _x[k]; }); }`,
  'star-helpers': `__exportStar(require('./a'), exports); tslib.__export(require('./b'));
__export(require('./c')); if (x) { __exportStar(require('./d'), exports); }`,
  // Hostile: strings, comments, regular expressions, templates and division.
  'in-strings': `'exports.a = 1'; "module.exports = require('./no')"; '/*'; exports.b = 1; "*/";`,
  'in-comments': `// exports.a = 1
/* exports.b = 1; module.exports = require('./no') */ exports.c = 1; // "`,
  'in-regexps': `var r = /exports.a = 1/; var s = /[/]exports.b = 2/g; if (x) /'/.test(y);
exports.c = 1; var t = a / 2; var u = "/"; exports.d = x++ / 2; exports.e = (1) / 2;
exports.f = 1. / 2; exports.g = a[0] / 2 / b; return /"/.test(s); exports.h = 1;`,
  'regexp-after-block': `if (x) {} /'/.test(y); exports.a = 1; (() => {}); x = {} / 2;
function f() {} /'/.test(z); exports.b = 1;`,
  'templates': '`exports.a = 1 ${exports.b = 2} ${`${"}"} exports.c = 3`} {`; exports.d = `\\``;',
  'template-braces': '({ a: `${ { b: `}` }.b }` }); exports.a = 1;',
  'unterminated': `exports.a = 1; var s = 'x`,
  'unbalanced': `exports.a = 1; )`,
  'esm-import': `exports.a = 1; import x from 'y';`,
  'esm-export': `exports.a = 1; export default 1;`,
  'esm-meta': `exports.a = 1; import.meta.url;`,
  'dynamic-import': `import('x'); import.foo; exports.a = 1; obj.import(); obj.export;`,
  'hashbang': `#!/usr/bin/env node exports.no = 1
exports.a = 1;`,
  'crlf': `exports.a = 1;\r\n// c\rexports.b = 2;\r\n`,
  'no-break-space': `exports\u00a0.a = 1; exports.b\u00a0= 2; exports.c = 3;`,
};

const quirks = {
  'block-at-start': `{} /'/; exports.a = 1;`,
  'division-after-block': `x\n{} /'/; exports.a = 1;`,
  'keyword-suffix': `exports.a = 1; bif (a) /'/; x`,
  'var-suffix': `xvar _x = require("./s");
Object.keys(_x).forEach(function (k) { if (k !== "default") exports[k] = _x[k]; });`,
  'literal-require': `module.exports = { a: require('x'), b };`,
  'spread-then-require': `module.exports = { ...require('y'), a: require('x').z };`,
  'define-rejected-later': `exports.a = 1; Object.defineProperty(exports, 'a', { nope });`,
  'module-exports-name': `exports['module.exports'] = 1; exports.default = 2;`,
  'import-metadata': `exports.a = 1; import.metadata;`,
};

const requests = (source) => [...source.matchAll(/require\s*\(\s*(?:\/\/[^\n]*\n\s*)?['"]([^'"\n]+)['"]/g)]
  .map((match) => match[1]);

const root = mkdtempSync(join(tmpdir(), 'lexer-'));
const results = { cases: [], quirks: [] };
let number = 0;
for (const [name, source] of Object.entries(cases)) {
  const directory = join(root, `${number += 1}`);
  mkdirSync(directory);
  for (const request of requests(source)) {
    const file = request.startsWith('.')
      ? join(directory, `${request}.js`)
      : join(directory, 'node_modules', request, 'index.js');
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, `exports[${JSON.stringify(`from:${request}`)}] = 1;\n`);
  }
  const guarded = source.startsWith('#!')
    ? source.replace('\n', '\nreturn;\n') : `return;\n${source}`;
  writeFileSync(join(directory, 'x.cjs'), guarded);
  let keys;
  try {
    keys = JSON.parse(execFileSync(process.execPath, [
      '--input-type=module', '-e',
      "import * as m from './x.cjs'; console.log(JSON.stringify(Object.keys(m)))",
    ], { cwd: directory, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }));
  } catch (error) {
    // Node does not load what does not parse: ask the lexer itself.
    quirks[name] = source;
    continue;
  }
  keys = keys.filter((key) => key !== 'default' && key !== 'module.exports');
  results.cases.push({
    name,
    source,
    names: keys.filter((key) => !key.startsWith('from:')),
    reexports: keys.filter((key) => key.startsWith('from:')).map((key) => key.slice(5)),
  });
}
rmSync(root, { recursive: true });

const { internalBinding } = createRequire(import.meta.url)('internal/test/binding');
const lexer = internalBinding('cjs_lexer');
for (const [name, source] of Object.entries(quirks)) {
  let found = [[], []];
  try {
    found = lexer.parse(source);
  } catch {
    // Rejected: nothing.
  }
  results.quirks.push({
    name, source, names: [...found[0]].sort(), reexports: [...new Set(found[1])].sort(),
  });
}
writeFileSync(new URL('lexer_cases.json', import.meta.url),
  `${JSON.stringify(results, null, 1)}\n`);
console.log(results.cases.length, 'cases,', results.quirks.length, 'quirks');
