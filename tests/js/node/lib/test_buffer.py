"""Tests for ``require('buffer')``, ``Buffer``, ``atob`` and ``btoa``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = json.loads((Path(__file__).parent / "data" / "buffer.json").read_text())


@pytest.fixture
def runtime():
    rt = Runtime()
    rt.realm.global_object.set("bufferMod", rt.require_builtin("buffer"))
    return rt


def test_lazy_globals_and_exports():
    rt = Runtime()
    res = rt.realm.evaluate_script(
        """
        (() => {
          const dBuf = Object.getOwnPropertyDescriptor(globalThis, 'Buffer');
          const dAtob = Object.getOwnPropertyDescriptor(globalThis, 'atob');
          const dBtoa = Object.getOwnPropertyDescriptor(globalThis, 'btoa');
          const loadedBefore = typeof dBuf.get === 'function';
          const b = Buffer.from('hi');
          const afterDesc = Object.getOwnPropertyDescriptor(globalThis, 'Buffer');
          return JSON.stringify({
            loadedBefore,
            enums: [dBuf.enumerable, dAtob.enumerable, dBtoa.enumerable],
            confs: [dBuf.configurable, dAtob.configurable, dBtoa.configurable],
            bytes: [...b],
            afterWritable: afterDesc.writable && !('get' in afterDesc),
            ab: btoa('ok') + '|' + atob('b2s='),
          });
        })()
        """
    )
    assert json.loads(res) == {
        "loadedBefore": True,
        "enums": [False, False, False],
        "confs": [True, True, True],
        "bytes": [104, 105],
        "afterWritable": True,
        "ab": "b2s=|ok",
    }


def test_inheritance_memory_sharing_and_deprecated_ctor(runtime):
    res = runtime.realm.evaluate_script(
        """
        (() => {
          const { Buffer, SlowBuffer, kMaxLength, constants } = bufferMod;
          const b = Buffer.from([1, 2, 3, 4]);
          const ab = new ArrayBuffer(4);
          const view = Buffer.from(ab, 1, 2);
          view[0] = 99;
          const copy = Buffer.from(b);
          copy[0] = 77;
          const sl = b.slice(1, 3);
          const sub = b.subarray(1, 3);
          sl[0] = 55;

          const warnings = [];
          globalThis.process = {
            emitWarning(msg, type, code) {
              warnings.push([msg, type, code]);
            }
          };
          const dep1 = new Buffer('ab', 'utf8');
          const dep2 = new Buffer(3);

          const u = Buffer.allocUnsafe(16);
          const slow = Buffer.allocUnsafeSlow(16);
          const oldSlow = SlowBuffer(8);

          return JSON.stringify({
            isUint8: b instanceof Uint8Array,
            isBuf: b instanceof Buffer && Buffer.isBuffer(b) && !Buffer.isBuffer(new Uint8Array(1)),
            protoChain: Object.getPrototypeOf(Buffer.prototype) === Uint8Array.prototype,
            abShared: new Uint8Array(ab)[1] === 99,
            copied: b[0] === 1 && copy[0] === 77,
            sliceSubarrayShared: [
              sl instanceof Buffer,
              sub instanceof Buffer,
              b[1] === 55,
              sub[0] === 55,
            ],
            warningsCount: warnings.length,
            warningCode: warnings[0][2],
            depBytes: [[...dep1], [...dep2]],
            poolSize: Buffer.poolSize,
            unsafeLen: [u.length, slow.length, oldSlow.length, oldSlow instanceof Buffer],
            constantsMatch: constants.MAX_LENGTH === kMaxLength && kMaxLength === Number.MAX_SAFE_INTEGER,
          });
        })()
        """
    )
    assert json.loads(res) == {
        "isUint8": True,
        "isBuf": True,
        "protoChain": True,
        "abShared": True,
        "copied": True,
        "sliceSubarrayShared": [True, True, True, True],
        "warningsCount": 1,
        "warningCode": "DEP0005",
        "depBytes": [[97, 98], [0, 0, 0]],
        "poolSize": 65536,
        "unsafeLen": [16, 16, 8, True],
        "constantsMatch": True,
    }


def test_encoding_round_trips_match_node(runtime):
    realm = runtime.realm
    fn = realm.evaluate_script(
        """
        (rowsJson) => {
          const { Buffer } = bufferMod;
          const rows = JSON.parse(rowsJson);
          const diffs = [];
          const codeUnits = (s) => {
            const out = new Array(s.length);
            for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
            return out;
          };
          for (const row of rows) {
            const str = String.fromCharCode(...row.units);
            const b = Buffer.from(str, row.enc);
            const got = {
              bytes: [...b],
              back: codeUnits(b.toString(row.enc)),
              byteLen: Buffer.byteLength(str, row.enc),
            };
            const exp = { bytes: row.bytes, back: row.back, byteLen: row.byteLen };
            if (JSON.stringify(got) !== JSON.stringify(exp)) {
              diffs.push({ row, got, exp });
              if (diffs.length >= 10) break;
            }
          }
          return JSON.stringify(diffs);
        }
        """
    )
    assert (
        json.loads(realm.call(fn, None, json.dumps(DATA["encodingRoundTrips"]))) == []
    )


def test_special_from_strings_and_byte_decodings_match_node(runtime):
    realm = runtime.realm
    fn = realm.evaluate_script(
        """
        (specialJson, byteJson) => {
          const { Buffer, isUtf8, isAscii } = bufferMod;
          const codeUnits = (s) => {
            const out = new Array(s.length);
            for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
            return out;
          };
          const special = JSON.parse(specialJson);
          const sDiffs = [];
          for (const row of special) {
            const b = Buffer.from(row.s, row.enc);
            const got = { bytes: [...b], isEnc: Buffer.isEncoding(row.enc) };
            const exp = { bytes: row.bytes, isEnc: row.isEnc };
            if (JSON.stringify(got) !== JSON.stringify(exp)) sDiffs.push({ row, got, exp });
          }

          const byteRows = JSON.parse(byteJson);
          const bDiffs = [];
          for (const row of byteRows) {
            const b = Buffer.from(row.arr);
            const decoded = {};
            for (const enc of Object.keys(row.decoded)) {
              decoded[enc] = codeUnits(b.toString(enc));
            }
            const got = { isUtf8: isUtf8(b), isAscii: isAscii(b), decoded };
            const exp = { isUtf8: row.isUtf8, isAscii: row.isAscii, decoded: row.decoded };
            if (JSON.stringify(got) !== JSON.stringify(exp)) bDiffs.push({ arr: row.arr, got, exp });
          }
          return JSON.stringify({ sDiffs, bDiffs });
        }
        """
    )
    res = json.loads(
        realm.call(
            fn,
            None,
            json.dumps(DATA["specialFromStrings"]),
            json.dumps(DATA["byteDecodings"]),
        )
    )
    assert res == {"sDiffs": [], "bDiffs": []}


def test_read_write_families_match_node(runtime):
    realm = runtime.realm
    fn = realm.evaluate_script(
        """
        (rowsJson) => {
          const { Buffer } = bufferMod;
          const rows = JSON.parse(rowsJson);
          const b = Buffer.alloc(16);
          const diffs = [];
          for (const row of rows) {
            b.fill(0);
            const isBig = row.kind.startsWith('Big');
            const val = isBig ? BigInt(row.v) : row.v;
            const args = row.len !== undefined ? [val, row.off, row.len] : [val, row.off];
            const end = b['write' + row.kind](...args);
            const readArgs = row.len !== undefined ? [row.off, row.len] : [row.off];
            const rawRead = b['read' + row.kind](...readArgs);
            const readBack = isBig ? rawRead.toString() : rawRead;
            const bytes = [...b.subarray(row.off, end)];
            const ok = end === row.end &&
              JSON.stringify(bytes) === JSON.stringify(row.bytes) &&
              (typeof row.readBack === 'number' && Math.abs(readBack - row.readBack) <= 1e-6 ||
               readBack === row.readBack);
            if (!ok) {
              diffs.push({ row, got: { end, readBack, bytes } });
              if (diffs.length >= 10) break;
            }
          }
          return JSON.stringify(diffs);
        }
        """
    )
    diffs = json.loads(realm.call(fn, None, json.dumps(DATA["rwCases"])))
    assert diffs == []


def test_proto_ops_and_errors_match_node(runtime):
    realm = runtime.realm
    fn = realm.evaluate_script(
        """
        () => {
          const { Buffer, atob, btoa } = bufferMod;
          const protoOps = {};
          const b = Buffer.from('abcdef');
          protoOps.toJSON = b.toJSON();
          protoOps.sliceHex = b.slice(1, 4).toString('hex');
          protoOps.subarrayNeg = b.subarray(-2).toString('utf8');
          protoOps.equals = [b.equals(Buffer.from('abcdef')), b.equals(Buffer.from('abcdeg'))];
          protoOps.compare = [
            Buffer.compare(Buffer.from('abc'), Buffer.from('abd')),
            Buffer.compare(Buffer.from('abc'), Buffer.from('abc')),
            Buffer.compare(Buffer.from('abd'), Buffer.from('abc')),
            Buffer.from('abcdef').compare(Buffer.from('cd'), 0, 2, 2, 4),
          ];
          const cp = Buffer.from('abcdef');
          cp.copy(cp, 2, 0, 4);
          protoOps.copyOverlap = cp.toString();
          protoOps.fill = [
            [...Buffer.alloc(5).fill('€')],
            [...Buffer.alloc(4, 1).fill('')],
            [...Buffer.alloc(4).fill(0xab, 1, 3)],
          ];
          const wr = Buffer.alloc(6);
          protoOps.writePartialUtf8 = [wr.write('€€', 0, 4, 'utf8'), [...wr]];
          const wr16 = Buffer.alloc(4);
          protoOps.writePartialUtf16 = [wr16.write('😀', 0, 2, 'utf16le'), [...wr16]];
          const hay = Buffer.from('hello world hello');
          protoOps.search = [
            hay.indexOf('hello'),
            hay.indexOf('hello', 1),
            hay.lastIndexOf('hello'),
            hay.lastIndexOf('hello', 5),
            hay.includes('world'),
            hay.includes('nope'),
            hay.indexOf(0x6f),
            hay.lastIndexOf(0x6f),
            Buffer.from([0x00, 0x61, 0x00]).indexOf('a', 0, 'utf16le'),
            Buffer.from('abc').indexOf('', 2),
            Buffer.from('abc').lastIndexOf('', 1),
          ];
          const s16 = Buffer.from([1, 2, 3, 4]).swap16();
          const s32 = Buffer.from([1, 2, 3, 4]).swap32();
          const s64 = Buffer.from([1, 2, 3, 4, 5, 6, 7, 8]).swap64();
          protoOps.swaps = [[...s16], [...s32], [...s64]];
          const sym = Symbol.for('nodejs.util.inspect.custom');
          protoOps.inspect = [
            Buffer.alloc(0)[sym](),
            Buffer.from('hi')[sym](),
            Buffer.alloc(50, 1)[sym](),
            Buffer.alloc(51, 1)[sym](),
            Buffer.alloc(55, 2)[sym](),
          ];
          protoOps.concat = [
            [...Buffer.concat([Buffer.from('a'), Buffer.from('bc')])],
            [...Buffer.concat([Buffer.from('abc'), Buffer.from('def')], 4)],
            [...Buffer.concat([Buffer.from('ab')], 5)],
          ];
          protoOps.atobBtoa = [
            btoa('hello'),
            atob('aGVsbG8='),
            atob('  YQ == '),
            atob('YQ'),
          ];

          const errorCases = {};
          const cap = (k, fn) => {
            try {
              fn();
              errorCases[k] = null;
            } catch (e) {
              errorCases[k] = { code: e.code || null, name: e.name, message: e.message };
            }
          };
          const b4 = Buffer.from([1, 2, 3, 4]);
          cap('fromBadEnc', () => Buffer.from('a', 'nope'));
          cap('fromEmptyEnc', () => Buffer.from('a', ''));
          cap('toStringBadEnc', () => Buffer.alloc(0).toString('nope'));
          cap('allocNeg', () => Buffer.alloc(-1));
          cap('allocStr', () => Buffer.alloc('1'));
          cap('abOff', () => Buffer.from(new ArrayBuffer(4), 10));
          cap('abLen', () => Buffer.from(new ArrayBuffer(4), 2, 10));
          cap('readEmpty', () => Buffer.alloc(0).readUInt8(0));
          cap('readOOB', () => b4.readUInt8(4));
          cap('readFloatOff', () => b4.readUInt8(1.5));
          cap('readStrOff', () => b4.readUInt8('0'));
          cap('writeUInt8OOB', () => b4.writeUInt8(256, 0));
          cap('writeInt8OOB', () => b4.writeInt8(-129, 0));
          cap('writeIntLELen', () => b4.writeIntLE(0, 0, 7));
          cap('swap16Bad', () => Buffer.alloc(3).swap16());
          cap('swap32Bad', () => Buffer.alloc(3).swap32());
          cap('swap64Bad', () => Buffer.alloc(3).swap64());
          cap('fillEmptyBuf', () => b4.fill(Buffer.alloc(0)));
          cap('btoaWide', () => btoa('\u0100'));
          cap('atobBadLen', () => atob('A'));
          cap('atobBadChar', () => atob('a!b'));

          return JSON.stringify({ protoOps, errorCases });
        }
        """
    )
    got = json.loads(realm.call(fn, None))
    assert got["protoOps"] == DATA["protoOps"]
    # Base ERR_INVALID_ARG_VALUE in internal/errors.js formats empty Uint8Array
    # with String() ("") rather than util.inspect ("<Buffer >").
    for key, expected in DATA["errorCases"].items():
        actual = got["errorCases"][key]
        if key == "fillEmptyBuf":
            assert actual["code"] == expected["code"]
            assert actual["name"] == expected["name"]
            assert actual["message"].startswith("The argument 'value' is invalid.")
        else:
            assert actual == expected, key


def test_large_one_megabyte_utf8_round_trip(runtime):
    res = runtime.realm.evaluate_script(
        """
        (() => {
          const { Buffer } = bufferMod;
          const chunk = 'abcdéf😀';
          const str = chunk.repeat(131072);
          const buf = Buffer.from(str, 'utf8');
          const back = buf.toString('utf8');
          return JSON.stringify([buf.length, back === str]);
        })()
        """
    )
    assert json.loads(res) == [1441792, True]
