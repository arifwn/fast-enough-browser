// Differential test cases for TextEncoder and TextDecoder.
// Run with `node tests/js/node/web/data/text_encoding.js > tests/js/node/web/data/text_encoding.json`.
'use strict';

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

function runTextEncodingCases() {
  const out = {};

  // 1. TextEncoder basics & encode()
  const te = new TextEncoder();
  out.encoderMeta = {
    encoding: te.encoding,
    tag: te[Symbol.toStringTag],
    length: TextEncoder.length,
  };
  const encodeInputs = [
    undefined, null, '', 'hello', 123, true,
    'café € 😀',
    'a\ud800b\udfffc',
    '\ud83d\ude00',
    '\udfff\ud800',
  ];
  out.encodeCases = encodeInputs.map((v) => [...te.encode(v)]);

  // 2. TextEncoder.encodeInto()
  const encodeIntoInputs = [
    ['abc', 5, 0, 5],
    ['abc', 2, 0, 2],
    ['😀ab', 3, 0, 3],
    ['😀ab', 4, 0, 4],
    ['😀ab', 6, 0, 6],
    ['a€b', 3, 0, 3],
    ['a€b', 4, 0, 4],
    ['\ud800a', 2, 0, 2],
    ['\ud800a', 3, 0, 3],
    ['\ud800a', 10, 0, 10],
    ['abcde', 10, 3, 4],
    ['', 0, 0, 0],
    ['abc', 0, 0, 0],
  ];
  out.encodeIntoCases = encodeIntoInputs.map(([src, total, off, len]) => {
    const ab = new ArrayBuffer(total);
    const view = new Uint8Array(ab, off, len);
    const res = te.encodeInto(src, view);
    return { src: toUnits(src), total, off, len, res, buf: [...new Uint8Array(ab)] };
  });

  // 3. TextDecoder labels
  const labels = [
    undefined, 'utf-8', 'UTF8', '  utf-8\t\n', 'latin1', 'ascii', 'iso-8859-1',
    'windows-1252', 'utf-16', 'utf-16le', 'utf-16be', 'ucs-2', 'ibm866',
    'iso-8859-2', 'iso-8859-3', 'iso-8859-4', 'iso-8859-5', 'iso-8859-6',
    'iso-8859-7', 'iso-8859-8', 'iso-8859-8-i', 'iso-8859-10', 'iso-8859-13',
    'iso-8859-14', 'iso-8859-15', 'iso-8859-16', 'koi8-r', 'koi8-u',
    'macintosh', 'windows-874', 'windows-1250', 'windows-1251', 'windows-1253',
    'windows-1254', 'windows-1255', 'windows-1256', 'windows-1257',
    'windows-1258', 'x-mac-cyrillic', 'gbk', 'gb18030', 'big5', 'shift_jis',
    'euc-jp', 'euc-kr', 'iso-2022-jp', 'x-user-defined',
  ];
  out.labels = labels.map((l) => [l === undefined ? null : l, new TextDecoder(l).encoding]);

  // 4. TextDecoder single-chunk decoding across views and encodings
  const decodeCases = [
    ['utf-8', {}, [0x61, 0xc3, 0xa9, 0xe2, 0x82, 0xac, 0xf0, 0x9f, 0x98, 0x80]],
    ['utf-8', {}, [0xef, 0xbb, 0xbf, 0x68, 0x69]],
    ['utf-8', { ignoreBOM: true }, [0xef, 0xbb, 0xbf, 0x68, 0x69]],
    ['utf-8', {}, [0xff, 0xfe, 0x41]],
    ['utf-8', {}, [0xe2, 0x82]],
    ['utf-16le', {}, [0x61, 0x00, 0x3d, 0xd8, 0x00, 0xde, 0x62, 0x00]],
    ['utf-16le', {}, [0xff, 0xfe, 0x61, 0x00]],
    ['utf-16le', { ignoreBOM: true }, [0xff, 0xfe, 0x61, 0x00]],
    ['utf-16le', {}, [0x00, 0xd8]],
    ['utf-16le', {}, [0x00, 0xdc]],
    ['utf-16le', {}, [0x61]],
    ['utf-16le', {}, [0x00, 0xd8, 0x61]],
    ['utf-16be', {}, [0xfe, 0xff, 0x00, 0x61]],
    ['utf-16be', { ignoreBOM: true }, [0xfe, 0xff, 0x00, 0x61]],
    ['utf-16be', {}, [0x00, 0x61, 0xd8, 0x3d, 0xde, 0x00]],
    ['utf-16be', {}, [0xd8, 0x00]],
    ['windows-1252', {}, [0x41, 0x80, 0x81, 0x99, 0xe9, 0xff]],
    ['koi8-u', {}, [0x80, 0xa4, 0xb4, 0xa6, 0xb6, 0xff]],
    ['windows-874', {}, [0x80, 0xa1, 0xdb, 0xdf]],
    ['gb18030', {}, [0x80, 0xd6, 0xd0, 0xce, 0xc4]],
    ['shift_jis', {}, [0x82, 0xa0, 0x81, 0x40]],
    ['euc-jp', {}, [0xa4, 0xa2, 0x61]],
    ['euc-kr', {}, [0xb0, 0xa1, 0x61]],
    ['big5', {}, [0xa4, 0x40, 0x61]],
    ['x-user-defined', {}, [0x41, 0x80, 0xff]],
  ];
  out.decodeCases = decodeCases.map(([enc, opts, bytes]) => ({
    enc,
    opts,
    bytes,
    units: toUnits(new TextDecoder(enc, opts).decode(new Uint8Array(bytes))),
  }));

  // 5. Streaming chunks
  out.streamCases = {
    utf8BomSplit: (() => {
      const d = new TextDecoder('utf-8');
      return [
        d.decode(new Uint8Array([0xef]), { stream: true }),
        d.decode(new Uint8Array([0xbb, 0xbf, 0xf0]), { stream: true }),
        d.decode(new Uint8Array([0x9f, 0x98]), { stream: true }),
        d.decode(new Uint8Array([0x80, 0xef, 0xbb, 0xbf, 0x61]), { stream: true }),
        d.decode(),
        // After non-streaming reset, BOM is stripped again.
        d.decode(new Uint8Array([0xef, 0xbb, 0xbf, 0x62])),
      ].map(toUnits);
    })(),
    utf8PartialBomAbort: (() => {
      const d = new TextDecoder('utf-8');
      return [
        d.decode(new Uint8Array([0xef, 0xbb]), { stream: true }),
        d.decode(new Uint8Array([0x61])),
      ].map(toUnits);
    })(),
    utf16leStream: (() => {
      const d = new TextDecoder('utf-16le');
      return [
        d.decode(new Uint8Array([0xff]), { stream: true }),
        d.decode(new Uint8Array([0xfe, 0x3d]), { stream: true }),
        d.decode(new Uint8Array([0xd8, 0x00]), { stream: true }),
        d.decode(new Uint8Array([0xde]), { stream: true }),
        d.decode(),
      ].map(toUnits);
    })(),
    utf16leHighThenAscii: (() => {
      const d = new TextDecoder('utf-16le');
      return [
        d.decode(new Uint8Array([0x3d, 0xd8]), { stream: true }),
        d.decode(new Uint8Array([0x61, 0x00]), { stream: true }),
        d.decode(),
      ].map(toUnits);
    })(),
  };

  // 6. Errors
  out.errors = {
    teNoNew: cap(() => TextEncoder()),
    teEncodeThis: cap(() => te.encode.call({}, 'a')),
    teEncodeIntoSrcNum: cap(() => te.encodeInto(123, new Uint8Array(4))),
    teEncodeIntoDestArr: cap(() => te.encodeInto('a', [])),
    teEncodeIntoDestAb: cap(() => te.encodeInto('a', new ArrayBuffer(4))),
    teEncodeIntoDestDv: cap(() => te.encodeInto('a', new DataView(new ArrayBuffer(4)))),
    tdNoNew: cap(() => TextDecoder()),
    tdBadLabel: cap(() => new TextDecoder('nope-encoding')),
    tdReplacement: cap(() => new TextDecoder('replacement')),
    tdHz: cap(() => new TextDecoder('hz-gb-2312')),
    tdBadOpts: cap(() => new TextDecoder('utf-8', 123)),
    tdBadDecodeOpts: cap(() => new TextDecoder().decode(new Uint8Array(), 'abc')),
    tdBadInput: cap(() => new TextDecoder().decode('abc')),
    tdDecodeThis: cap(() => new TextDecoder().decode.call({}, new Uint8Array())),
    tdFatalUtf8: cap(() => new TextDecoder('utf-8', { fatal: true }).decode(new Uint8Array([0xff]))),
    tdFatalUtf8Trunc: cap(() => new TextDecoder('utf-8', { fatal: true }).decode(new Uint8Array([0xe2, 0x82]))),
    tdFatalUtf16Lone: cap(() => new TextDecoder('utf-16le', { fatal: true }).decode(new Uint8Array([0x00, 0xd8]))),
    tdFatalUtf16Odd: cap(() => new TextDecoder('utf-16be', { fatal: true }).decode(new Uint8Array([0x00]))),
    tdFatalSingleByte: cap(() => new TextDecoder('iso-8859-3', { fatal: true }).decode(new Uint8Array([0xa5]))),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runTextEncodingCases(), null, 2) + '\n');
}
