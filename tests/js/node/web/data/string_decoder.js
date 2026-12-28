// Differential test cases for Node's `string_decoder` module.
// Run with `node tests/js/node/web/data/string_decoder.js > tests/js/node/web/data/string_decoder.json`.
'use strict';

const { StringDecoder } = require('string_decoder');

function toUnits(s) {
  const out = new Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return { err: true, name: e.name, code: e.code || null, message: e.message };
  }
}

function runStringDecoderCases() {
  const out = {};

  out.encodings = [
    undefined, 'utf8', 'UTF-8', 'utf16le', 'ucs2', 'ucs-2', 'utf-16le',
    'base64', 'base64url', 'hex', 'latin1', 'binary', 'ascii',
  ].map((enc) => [enc === undefined ? null : enc, new StringDecoder(enc).encoding]);

  // Split multi-byte UTF-8 and UTF-16LE strings at every single byte boundary.
  const utf8Sample = Buffer.from('aé€😀b');
  out.utf8AllSplits = [];
  for (let i = 0; i <= utf8Sample.length; i++) {
    const d = new StringDecoder('utf8');
    out.utf8AllSplits.push([
      toUnits(d.write(utf8Sample.subarray(0, i))),
      toUnits(d.write(utf8Sample.subarray(i))),
      toUnits(d.end()),
    ]);
  }
  {
    const d = new StringDecoder('utf8');
    const parts = [];
    for (const b of utf8Sample) parts.push(toUnits(d.write(Buffer.from([b]))));
    parts.push(toUnits(d.end()));
    out.utf8ByteByByte = parts;
  }

  const utf16Sample = Buffer.from('a😀b€😀c', 'utf16le');
  out.utf16AllSplits = [];
  for (let i = 0; i <= utf16Sample.length; i++) {
    const d = new StringDecoder('utf16le');
    out.utf16AllSplits.push([
      toUnits(d.write(utf16Sample.subarray(0, i))),
      toUnits(d.write(utf16Sample.subarray(i))),
      toUnits(d.end()),
    ]);
  }
  {
    const d = new StringDecoder('utf16le');
    const parts = [];
    for (const b of utf16Sample) parts.push(toUnits(d.write(Buffer.from([b]))));
    parts.push(toUnits(d.end()));
    out.utf16ByteByByte = parts;
  }

  const chunkedCases = [
    ['utf8', [[0xc0], [0xaf]]],
    ['utf8', [[0xe2, 0x82], [0x41]]],
    ['utf8', [[0xe2], [0x41]]],
    ['utf8', [[0xf0, 0x9f], [0x41]]],
    ['utf8', [[0xe0], [0x80, 0xaf]]],
    ['utf8', [[0xf4], [0x90, 0x80, 0x80]]],
    ['utf8', [[0xf4], [0x8f, 0xbf, 0xbf]]],
    ['utf8', [[0xf0, 0x9f]]],
    ['utf8', [[0xed], [0xa0], [0x80]]],
    ['utf16le', [[0x3d, 0xd8], [0x00], [0xde]]],
    ['utf16le', [[0x3d, 0xd8]]],
    ['utf16le', [[0x61]]],
    ['utf16le', [[0x3d, 0xd8], [0x61]]],
    ['utf16le', [[0x3d, 0xd8], [0x61, 0x00]]],
    ['utf16le', [[0x3d, 0xd8], [0x3e, 0xd8], [0x00, 0xde]]],
    ['base64', [[0x61], [0x62], [0x63], [0x64]]],
    ['base64', [[0x61, 0x62]]],
    ['base64url', [[0xfb], [0xff, 0xbf], [0x01]]],
    ['hex', [[0x01], [0xab, 0xff]]],
    ['latin1', [[0x41, 0xe9, 0xff]]],
    ['ascii', [[0x41, 0x80, 0xff]]],
  ];
  out.chunkedCases = chunkedCases.map(([enc, chunks]) => {
    const d = new StringDecoder(enc);
    const res = chunks.map((c) => toUnits(d.write(Buffer.from(c))));
    res.push(toUnits(d.end()));
    return { enc, chunks, res };
  });

  out.misc = {
    endWithBuf: (() => {
      const d = new StringDecoder('base64');
      return [d.write(Buffer.from('ab')), d.end(Buffer.from('c'))];
    })(),
    strInput: new StringDecoder('utf8').write('hello'),
    uint8Input: (() => {
      const d = new StringDecoder('utf8');
      return [d.write(new Uint8Array([0xe2, 0x82])), d.write(new Uint8Array([0xac])), d.end()];
    })(),
    dataViewInput: new StringDecoder('utf8').write(new DataView(new Uint8Array([97, 98]).buffer)),
    badEnc: cap(() => new StringDecoder('nope')),
    badArg: cap(() => new StringDecoder('utf8').write(123)),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runStringDecoderCases(), null, 2) + '\n');
}
