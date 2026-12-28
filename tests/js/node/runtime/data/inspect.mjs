// What Node 26.15.0 prints: node tests/js/node/runtime/data/inspect.mjs
// writes inspect.json beside this file. Each case is a function body with
// `util` in scope; the tests run the same bodies.
import { writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import util from 'node:util';

const inspect = (expression, options = '') =>
  `return util.inspect(${expression}${options && `, ${options}`})`;

const values = {
  zero: '-0', numbers: '[0, 1e21, 123456789.5, NaN, -Infinity, 10n, -5n]',
  strings: `['a\\'b', 'a"b\\'', 'a\\nb\\t\\x01\\x1b\\u007f\\u0085\\ud800', '\\'"\`\${', '\\\\']`,
  symbols: "[Symbol('foo'), Symbol(), Symbol.iterator]",
  keys: "({[Symbol('k')]: 1, 'a-b': 3, __p: 4, '1x': 5, 'ü': 6, $a: 7})",
  holes: '[ , 1, , , 2, , ]',
  extraKeys: 'Object.assign([1, 2], {x: 3})',
  many: 'new Array(101).fill(1)',
  nested: '({a: {b: {c: {d: {}}}}, e: [[[[[]]]]]})',
  circular: '(() => { const c = {}; c.self = c; c.arr = [c, {d: c}]; return c })()',
  twoCircles: '(() => { const d = {a: {}}; d.a.d = d; d.b = d.a; return d })()',
  shared: '(() => { const x = {a: 1}; x.b = x; return [x, x] })()',
  functions: "[class A {}, class extends Array {}, function () {}, function f() {}, async () => {}, function* g() {}, async function* h() {}, Math.max, class B extends Error {}, Object.assign(function q() {}, {x: 1})]",
  boxed: "[new Number(-0), new String('ab'), new Boolean(false), Object(Symbol('s')), Object(5n)]",
  collections: 'new Map([[{a: 1}, [1, 2]], [2, new Set([3])]])',
  emptyCollections: '[new Map(), new Set(), new WeakMap(), new WeakSet(), [], {}]',
  dates: '[new Date(0), new Date(NaN), /a/gi]',
  binary: '[new Uint8Array(3), new Float64Array([1.5, -0]), new BigInt64Array(2), new ArrayBuffer(2), new DataView(new ArrayBuffer(1))]',
  promises: "[Promise.resolve(1), new Promise(() => {}), (() => { const p = Promise.reject(4); p.catch(() => {}); return p })()]",
  nullProto: "[Object.create(null), Object.assign(Object.create(null), {a: 1}), Object.create({}), Object.create(Object.create(null))]",
  classes: '[new (class Foo { a = 1 })(), new (class Bar {})(), new (class M extends Map {})([[1, 2]]), new (class S extends Set {})(), new (class A extends Array {})(3).fill(1)]',
  accessors: '({get a() { return 1 }, set b(v) {}, get c() { return 1 }, set c(v) {}})',
  toStringTag: "[{[Symbol.toStringTag]: 'Tag', a: 1}, new (class X { get [Symbol.toStringTag]() { return 'Y' } })()]",
  lyingConstructor: "[{constructor: 'lie'}, Object.assign(Object.create({constructor: function Liar() {}}), {a: 1})]",
  arguments: '(function () { return arguments })(1, 2)',
  iterators: '[new Map().entries(), [1].values(), (function* () {})()]',
  longString: "({x: 'a\\nb'.repeat(20)})",
  longLine: "({a: {b: 1, c: 'long string here and more text to overflow the line width of eighty chars yes'}})",
  pairs: "[[['a', 'b'], ['c', 'd']], {a: Array.from({length: 28}, (_, i) => i + 1)}]",
  records: 'Array.from({length: 8}, (_, i) => ({id: i}))',
  grouped: "Array.from({length: 30}, (_, i) => i * 1000)",
  mixedGroup: "Array.from({length: 27}, (_, i) => i % 2 ? 'x'.repeat(i % 11) : i)",
  wideGroup: "Array.from({length: 40}, (_, i) => i % 3 ? '漢字' : 'abcdefgh')",
  moreItems: 'Array.from({length: 120}, (_, i) => i)',
  set40: 'new Set(Array.from({length: 40}, (_, i) => i))',
  typed200: 'new Uint8Array(200)',
  globalish: '({Math, JSON})',
};
const options = [
  ['{showHidden: true}', '[1, 2, 3]'],
  ['{maxStringLength: 3}', "'x'.repeat(10)"],
  ['{maxArrayLength: 2}', 'Array(200).fill(0)'],
  ['{maxArrayLength: null}', 'Array(3).fill(0)'],
  ['{getters: true}', '({get a() { return 1 }, set b(v) {}, get c() { return {x: 1} }, set c(v) {}})'],
  ['{depth: 0}', '({a: [1, {b: 2}], c: {}})'],
  ['{depth: null}', '({a: {b: {c: {d: {e: 1}}}}})'],
  ['{compact: false}', '({a: [1, 2], b: {}})'],
  ['{compact: true}', '({a: [1, 2], b: {c: {}}})'],
  ['{breakLength: Infinity}', "Array.from({length: 12}, (_, i) => 'aaaaaaaaa' + i)"],
  ['{sorted: true}', "({b: 2, a: 1, c: new Set(['z', 'a'])})"],
  ['{numericSeparator: true}', '[1234567.891, -1234567n, 1000]'],
  ['{colors: true}', "({z: 1, a: [1, 's', null, undefined, true, 10n, Symbol('q'), new Date(0)]})"],
  ['{customInspect: false}', "({[util.inspect.custom]: function f() { return 1 }})"],
];
const bodies = {};
for (const [name, value] of Object.entries(values)) bodies[name] = inspect(value);
options.forEach(([option, value], i) => {
  bodies[`option${i}`] = inspect(value, option);
});
Object.assign(bodies, {
  custom: "return util.inspect({[util.inspect.custom](depth, opts, inspect) { return 'custom ' + depth + ' ' + inspect(1, opts) }})",
  customObject: 'return util.inspect([{[util.inspect.custom]() { return {a: 1} }}])',
  defaults: 'return util.inspect(util.inspect.defaultOptions)',
  deep: "let d = []; for (let i = 0; i < 100; i++) d = [d]; return util.inspect(d, {depth: 3})",
  errorNoStack: "const e = new Error('nostack'); e.stack = ''; return util.inspect([e])",
  errorOwnStack: "const e = new Error('c', {cause: new Error('inner')}); e.code = 'X'; e.stack = 'Error: c\\n    at a (b:1:1)'; e.cause.stack = 'Error: inner\\n    at z (c:1:1)'; return util.inspect({e})",
  errorSubclass: "class MyErr extends Error {} const e = new MyErr('x'); e.stack = 'Error: x\\n    at foo'; const f = new Error('y'); f.name = 'Foo'; f.stack = 'Foo: y'; return util.inspect([e, f])",
});

const formats = [
  "'%s %s %s %s %s', 1, -0, 10n, Symbol('s'), null",
  "'%s %s %s', {a: {b: {}}}, [1, [2, [3]]], new (class P { toString() { return 'P!' } })()",
  "'%s', function foo() {}", "'%s', class C {}", "'%s', new Map([[1, 2]])",
  "'%s', new Date(0)", "'%s', undefined", "'%s', new (class Q { x = 1 })()",
  "'%s %s', {toString() { return 'own' }}, [1, {toString() { return 'x' }}]",
  "'%d %d %d %d', '12', {}, 10n, Symbol()", "'%i %i %f %f', '12.9px', 3.9, '1.5e3', -0",
  "'%j', {a: 1}", "'%j', (() => { const c = {}; c.c = c; return c })()", "'%j', undefined",
  "'%o', {f() {}, a: [1]}", "'%O', {a: {b: {c: {d: 1}}}}", "'%c', 'color:red'",
  "'%% %'", "'%%', 1", "'%x %', 1", "'a', 'b', 1, {x: 'y'}", "'%s'",
  "1, 'a', ['b']", '', "'%', 1", "'%s', null", "'100%', 'a'",
];
formats.forEach((args, i) => {
  bodies[`format${i}`] = `return util.format(${args})`;
});

const others = {
  promisify: "return String(util.promisify((a, cb) => cb(null, a)).name)",
  inherits: 'function P() {} function Q() {} util.inherits(Q, P); return String(new Q() instanceof P && Q.super_ === P)',
  equal: "return JSON.stringify([util.isDeepStrictEqual({a: [1, new Set([1, 2])]}, {a: [1, new Set([2, 1])]}), util.isDeepStrictEqual([1], [1, 2]), util.isDeepStrictEqual(NaN, NaN), util.isDeepStrictEqual({}, Object.create(null)), util.isDeepStrictEqual(new Error('a'), new Error('a')), util.isDeepStrictEqual(new Map([[1, {a: 1}]]), new Map([[1, {a: 1}]])), util.isDeepStrictEqual(new Uint8Array([1]), new Uint8Array([2]))])",
  types: "const t = util.types; return JSON.stringify([t.isPromise(Promise.resolve()), t.isRegExp(/a/), t.isDate(new Date()), t.isMap(new Map()), t.isSet(new Set()), t.isTypedArray(new Uint8Array()), t.isUint8Array(new Int8Array()), t.isArrayBuffer(new ArrayBuffer(1)), t.isAsyncFunction(async () => 1), t.isGeneratorFunction(function* () {}), t.isNativeError(new TypeError()), t.isBoxedPrimitive(Object(1)), t.isNumberObject(1), t.isMap(Object.create(Map.prototype)), t.isWeakMap(new WeakMap()), t.isDataView(new DataView(new ArrayBuffer(1)))])",
  strip: "return util.stripVTControlCharacters('\\u001b[31mred\\u001b[0m')",
  styleText: "return JSON.stringify([util.styleText('red', 'x', {validateStream: false}), util.styleText(['bold', 'underline'], 'y', {validateStream: false})])",
};
Object.assign(bodies, others);

const consoleCases = {
  levels: "console.log('a', -0, ['x']); console.info('i'); console.debug('d'); console.error('e'); console.warn('w %d', 1)",
  groups: "console.group(); console.log('a\\nb'); console.group('G'); console.log({a: 1, b: 'x'.repeat(80)}); console.groupEnd(); console.groupEnd(); console.log('end')",
  table: "console.table([{a: 1, b: 'y'}, {a: 2, c: null}]); console.table({r1: {c: 1}, r2: {c: [1, 2]}}); console.table([1, 'two', {x: 3}]); console.table(5); console.table([[1, 2], [3]]); console.table([{a: 1, b: 2}], ['b']); console.table([]); console.table(new Map([[1, {a: 2}]])); console.table(new Set([3, 4])); console.table([{'héllo wide 漢字': '漢'}])",
  counts: "console.count(); console.count(); console.count('x'); console.countReset(); console.count()",
  asserts: "console.assert(false); console.assert(false, 'm %s', 1); console.assert(false, {a: 1}); console.assert(true)",
  dir: "console.dir({a: {b: {c: {d: 1}}}}, {depth: 0}); console.dirxml({z: 1}, 2)",
  bound: "const {log} = console; log(1, {})",
};

const table = { inspect: {}, console: {} };
for (const [name, code] of Object.entries(bodies)) {
  table.inspect[name] = { code, node: new Function('util', code)(util) };
}
for (const [name, code] of Object.entries(consoleCases)) {
  const run = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  table.console[name] = { code, stdout: run.stdout, stderr: run.stderr };
}
writeFileSync(new URL('inspect.json', import.meta.url),
              `${JSON.stringify(table, null, 1)}\n`);
