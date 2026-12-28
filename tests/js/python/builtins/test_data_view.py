"""``DataView`` (``builtins/data_view.py``).

The expected strings are ``String(value)`` (or ``throws Name``) from Node
v26.15.0, except that ``byteLength`` and ``byteOffset`` of a view out of
bounds give 0 as the current draft and test262 have it (V8 throws).
"""

from __future__ import annotations

import pytest

from fastenough import js


def evaluate(source, **limits):
    agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
    realm = agent.create_realm()
    try:
        return realm.global_object.get("String").call(
            None, realm.evaluate_script(source)
        )
    except js.ThrownError as error:
        return f"throws {error.name}"


DATA_VIEW = [
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt8(1, -2); [u(), String(v.getInt8(1))].join('|')",
        "0,254,0,0,0,0,0,0,0,0,0,0|-2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt8(1, -2, true); [u(), String(v.getInt8(1, true)), String(v.getInt8(1))].join('|')",
        "0,254,0,0,0,0,0,0,0,0,0,0|-2|-2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(1, 258); [u(), String(v.getUint8(1))].join('|')",
        "0,2,0,0,0,0,0,0,0,0,0,0|2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(1, 258, true); [u(), String(v.getUint8(1, true)), String(v.getUint8(1))].join('|')",
        "0,2,0,0,0,0,0,0,0,0,0,0|2|2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt16(1, -2); [u(), String(v.getInt16(1))].join('|')",
        "0,255,254,0,0,0,0,0,0,0,0,0|-2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt16(1, -2, true); [u(), String(v.getInt16(1, true)), String(v.getInt16(1))].join('|')",
        "0,254,255,0,0,0,0,0,0,0,0,0|-2|-257",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint16(1, 65537); [u(), String(v.getUint16(1))].join('|')",
        "0,0,1,0,0,0,0,0,0,0,0,0|1",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint16(1, 65537, true); [u(), String(v.getUint16(1, true)), String(v.getUint16(1))].join('|')",
        "0,1,0,0,0,0,0,0,0,0,0,0|1|256",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt32(1, -2); [u(), String(v.getInt32(1))].join('|')",
        "0,255,255,255,254,0,0,0,0,0,0,0|-2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setInt32(1, -2, true); [u(), String(v.getInt32(1, true)), String(v.getInt32(1))].join('|')",
        "0,254,255,255,255,0,0,0,0,0,0,0|-2|-16777217",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint32(1, 4294967297); [u(), String(v.getUint32(1))].join('|')",
        "0,0,0,0,1,0,0,0,0,0,0,0|1",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint32(1, 4294967297, true); [u(), String(v.getUint32(1, true)), String(v.getUint32(1))].join('|')",
        "0,1,0,0,0,0,0,0,0,0,0,0|1|16777216",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(1, 1.337); [u(), String(v.getFloat16(1))].join('|')",
        "0,61,89,0,0,0,0,0,0,0,0,0|1.3369140625",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(1, 1.337, true); [u(), String(v.getFloat16(1, true)), String(v.getFloat16(1))].join('|')",
        "0,89,61,0,0,0,0,0,0,0,0,0|1.3369140625|167.625",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(1, 1.337); [u(), String(v.getFloat32(1))].join('|')",
        "0,63,171,34,209,0,0,0,0,0,0,0|1.3370000123977661",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(1, 1.337, true); [u(), String(v.getFloat32(1, true)), String(v.getFloat32(1))].join('|')",
        "0,209,34,171,63,0,0,0,0,0,0,0|1.3370000123977661|-43666108416",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat64(1, 1.337); [u(), String(v.getFloat64(1))].join('|')",
        "0,63,245,100,90,28,172,8,49,0,0,0|1.337",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat64(1, 1.337, true); [u(), String(v.getFloat64(1, true)), String(v.getFloat64(1))].join('|')",
        "0,49,8,172,28,90,100,245,63,0,0,0|1.337|1.7455039067793158e-72",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setBigInt64(1, -2n); [u(), String(v.getBigInt64(1))].join('|')",
        "0,255,255,255,255,255,255,255,254,0,0,0|-2",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setBigInt64(1, -2n, true); [u(), String(v.getBigInt64(1, true)), String(v.getBigInt64(1))].join('|')",
        "0,254,255,255,255,255,255,255,255,0,0,0|-2|-72057594037927937",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setBigUint64(1, 2n**64n + 258n); [u(), String(v.getBigUint64(1))].join('|')",
        "0,0,0,0,0,0,0,1,2,0,0,0|258",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setBigUint64(1, 2n**64n + 258n, true); [u(), String(v.getBigUint64(1, true)), String(v.getBigUint64(1))].join('|')",
        "0,2,1,0,0,0,0,0,0,0,0,0|258|144396663052566528",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, NaN); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "NaN",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, NaN); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "NaN",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, NaN); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, -0); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "-0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, -0); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "-0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, -0); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, Infinity); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, Infinity); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, Infinity); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, -Infinity); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "-Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, -Infinity); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "-Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, -Infinity); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, 65520); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, 65520); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "65520",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, 65520); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "240",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, 65519); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "65504",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, 65519); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "65519",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, 65519); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "239",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, 3.4028235677973366e38); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, 3.4028235677973366e38); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, 3.4028235677973366e38); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat16(0, 1e39); const r = v.getFloat16(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setFloat32(0, 1e39); const r = v.getFloat32(0); Object.is(r, -0) ? '-0' : r",
        "Infinity",
    ),
    (
        "const b = new ArrayBuffer(12); const v = new DataView(b); const u = () => new Uint8Array(b).join(); v.setUint8(0, 1e39); const r = v.getUint8(0); Object.is(r, -0) ? '-0' : r",
        "0",
    ),
    ("new DataView(new ArrayBuffer(4), 1).byteLength", "3"),
    ("new DataView(new ArrayBuffer(4), 1, 2).byteOffset", "1"),
    ("new DataView(new ArrayBuffer(4), 4).byteLength", "0"),
    ("new DataView(new ArrayBuffer(4), 5)", "throws RangeError"),
    ("new DataView(new ArrayBuffer(4), 1, 4)", "throws RangeError"),
    ("new DataView(new Uint8Array(4))", "throws TypeError"),
    ("new DataView({})", "throws TypeError"),
    ("DataView(new ArrayBuffer(1))", "throws TypeError"),
    ("new DataView(new ArrayBuffer(4)).getInt32(1)", "throws RangeError"),
    ("new DataView(new ArrayBuffer(4)).getInt8(-1)", "throws RangeError"),
    ("new DataView(new ArrayBuffer(4)).setInt8(4, 1)", "throws RangeError"),
    ("new DataView(new ArrayBuffer(8)).setBigInt64(0, 1)", "throws TypeError"),
    ("new DataView(new ArrayBuffer(8)).setInt8(0, 1n)", "throws TypeError"),
    (
        "Object.prototype.toString.call(new DataView(new ArrayBuffer(1)))",
        "[object DataView]",
    ),
    (
        "const b = new ArrayBuffer(2, {maxByteLength: 8}); const v = new DataView(b); const x = v.byteLength; b.resize(8); [x, v.byteLength, v.getInt32(4)].join()",
        "2,8,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 8}); const v = new DataView(b, 2); b.resize(1); v.byteLength",
        "0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 8}); const v = new DataView(b, 2); b.resize(1); v.byteOffset",
        "0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 8}); const v = new DataView(b, 0, 4); b.resize(2); v.getInt8(0)",
        "throws TypeError",
    ),
    (
        "const b = new ArrayBuffer(4); const v = new DataView(b); b.transfer(); v.byteLength",
        "0",
    ),
    (
        "const b = new ArrayBuffer(4); const v = new DataView(b); b.transfer(); v.buffer === b",
        "true",
    ),
    (
        "const b = new ArrayBuffer(4); const v = new DataView(b); v.getInt8({valueOf() { b.transfer(); return 0; }})",
        "throws TypeError",
    ),
    (
        "const b = new ArrayBuffer(4); const v = new DataView(b); v.setInt8(0, {valueOf() { b.transfer(); return 0; }})",
        "throws TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const v = new DataView(b); v.setInt16(2, {valueOf() { b.resize(2); return 0; }})",
        "throws RangeError",
    ),
    (
        "[ArrayBuffer.isView(new Uint8Array(1)), ArrayBuffer.isView(new DataView(new ArrayBuffer(1))), ArrayBuffer.isView(new ArrayBuffer(1)), ArrayBuffer.isView([])].join()",
        "true,true,false,false",
    ),
]


@pytest.mark.parametrize(("source", "expected"), DATA_VIEW)
def test_data_view(source, expected):
    assert evaluate(source) == expected
