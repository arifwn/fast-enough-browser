// Differential test cases for Node's `querystring` module.
// Run with `node tests/js/node/web2/data/querystring.js > tests/js/node/web2/data/querystring.json`.
'use strict';

const qs = require('querystring');

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return { err: true, name: e.name, code: e.code || null, message: e.message };
  }
}

function ownCopy(obj) {
  const res = {};
  for (const k of Object.keys(obj)) {
    Object.defineProperty(res, k, {
      value: obj[k],
      enumerable: true,
      writable: true,
      configurable: true,
    });
  }
  return res;
}

function runQuerystringCases() {
  const out = {};

  out.escapeCases = [
    '',
    'hello world!~*()\'-_.',
    'a+b=c&d#e?f/g:h@i',
    'café € 😀',
    123,
    true,
    false,
    null,
    undefined,
    { toString() { return 'custom'; } },
  ].map((v) => cap(() => qs.escape(v)));

  out.escapeLoneSurrogate = cap(() => qs.escape('\ud800'));
  out.escapeSymbol = cap(() => qs.escape(Symbol('x')));

  out.unescapeCases = [
    ['', false],
    ['hello%20world+foo%2Bbar', false],
    ['hello%20world+foo%2Bbar', true],
    ['%E4%B8%AD%E6%96%87', false],
    ['%E0%A4%A', false],
    ['%E0%A4%A+b', true],
    ['%ZZ%1%a%', false],
    ['%2', false],
    ['%20', false],
  ].map(([s, sp]) => cap(() => qs.unescape(s, sp)));

  out.unescapeBufferCases = [
    ['a+b%20%25%ZZ', true],
    ['a+b%20%25%ZZ', false],
    ['%', false],
    ['%2', false],
    ['%20', false],
    ['%e4%b8%ad', false],
  ].map(([s, sp]) => [...qs.unescapeBuffer(s, sp)]);

  out.unescapeBufferArray = [...qs.unescapeBuffer([65, 43, 37, 50, 48, 66], true)];
  out.unescapeBufferTyped = [...qs.unescapeBuffer(new Uint8Array([97, 37, 50, 48, 98]), false)];
  out.unescapeBufferErr = cap(() => qs.unescapeBuffer(123));

  const parseInputs = [
    ['', undefined, undefined, undefined],
    ['a=1&b=2&a=3', undefined, undefined, undefined],
    ['a=b=c&d', undefined, undefined, undefined],
    ['a=1&&b=2&', undefined, undefined, undefined],
    ['a=1&=&b=2', undefined, undefined, undefined],
    ['=1&=', undefined, undefined, undefined],
    ['&&&', undefined, undefined, undefined],
    ['__proto__=1&toString=2&hasOwnProperty=3&constructor=4', undefined, undefined, undefined],
    ['a+b=c+d', undefined, undefined, undefined],
    ['a+1&b+2', '&', '+', undefined],
    ['a==1;;b==2;;c==3', ';;', '==', undefined],
    ['a=1&b=2', '', '', undefined],
    ['a=1&b=2&c=3', null, null, { maxKeys: 0 }],
    ['a=1&b=2&c=3', null, null, { maxKeys: -1 }],
    ['a=1&b=2&c=3', null, null, { maxKeys: NaN }],
    ['a=1&b=2&c=3', null, null, { maxKeys: 2 }],
    ['a=1&b=2&c=3', null, null, { maxKeys: 1.5 }],
    ['&&a=1&b=2', null, null, { maxKeys: 2 }],
    ['a+b=c+d', null, null, { decodeURIComponent: (s) => `[${s}]` }],
    ['x=%E0%A4%A', undefined, undefined, undefined],
  ];

  out.parseCases = parseInputs.map(([s, sep, eq, opts]) => {
    const parsed = qs.parse(s, sep, eq, opts);
    return {
      nullProto: Object.getPrototypeOf(parsed) === null,
      data: ownCopy(parsed),
    };
  });

  const manyKeys = Array.from({ length: 1005 }, (_, i) => `k${i}=1`).join('&');
  out.parseDefaultLimit = Object.keys(qs.parse(manyKeys)).length;

  out.stringifyCases = [
    [{ a: 1, b: [2, 'x'], c: true, d: null, e: undefined, f: NaN, g: Infinity, h: 10n }],
    [{ a: [], b: '1' }],
    [{ a: 'hello world', b: 'c+d' }],
    [{ a: Symbol('x') }],
    [{ a: 1, b: [2, 3] }, ';', ':'],
    [{ a: '1', b: '2' }, null, null, { encodeURIComponent: (s) => s.toUpperCase() }],
    [null],
    [123],
    ['abc'],
  ].map(([obj, sep, eq, opts]) => cap(() => qs.stringify(obj, sep, eq, opts)));

  out.aliases = {
    encodeEq: qs.encode === qs.stringify,
    decodeEq: qs.decode === qs.parse,
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runQuerystringCases(), null, 2) + '\n');
}
