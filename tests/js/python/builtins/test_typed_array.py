"""Typed arrays (``builtins/typed_array.py``).

The expected strings are ``String(value)`` (or ``throws Name``) from Node
v26.15.0.
"""

from __future__ import annotations

import gc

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


CONVERSIONS = [
    (
        "Array.from(new Int8Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,-1,127,-1,-2,1,2,-17,-16,0,0,0,1,-1",
    ),
    (
        "Array.from(new Uint8Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,255,127,255,254,1,2,239,240,0,0,0,1,255",
    ),
    (
        "Array.from(new Uint8ClampedArray([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,255,0,255,0,0,255,254,2,2,255,255,255,255,0,255,0",
    ),
    (
        "Array.from(new Int16Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,-1,-129,255,254,1,2,-17,-16,0,0,0,1,-1",
    ),
    (
        "Array.from(new Uint16Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,65535,65407,255,254,1,2,65519,65520,0,0,0,1,65535",
    ),
    (
        "Array.from(new Int32Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,-1,-129,255,254,1,2,65519,65520,0,0,0,1,2147483647",
    ),
    (
        "Array.from(new Uint32Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "0,0,0,0,0,0,4294967295,4294967167,255,254,1,2,65519,65520,0,0,0,1,2147483647",
    ),
    (
        "Array.from(new Float16Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "NaN,0,-0,Infinity,-Infinity,Infinity,-1,-129,255.5,254.5,1.5,2.5,65504,Infinity,Infinity,Infinity,0.0999755859375,Infinity,-Infinity",
    ),
    (
        "Array.from(new Float32Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "NaN,0,-0,Infinity,-Infinity,9007199254740992,-1,-129,255.5,254.5,1.5,2.5,65519,65520,Infinity,Infinity,0.10000000149011612,4294967296,-2147483648",
    ),
    (
        "Array.from(new Float64Array([NaN, 0, -0, Infinity, -Infinity, 2**53, -1, -129, 255.5, 254.5, 1.5, 2.5, 65519, 65520, 3.4028235677973366e38, 1e39, 0.1, 4294967297, -2147483649]), x => Object.is(x, -0) ? '-0' : x).join()",
        "NaN,0,-0,Infinity,-Infinity,9007199254740992,-1,-129,255.5,254.5,1.5,2.5,65519,65520,3.4028235677973366e+38,1e+39,0.1,4294967297,-2147483649",
    ),
    (
        "new BigInt64Array([0n, -1n, 2n**63n, -(2n**63n) - 1n, 2n**64n + 5n, 2n**100n, true, '12']).join()",
        "0,-1,-9223372036854775808,9223372036854775807,5,0,1,12",
    ),
    (
        "new BigUint64Array([0n, -1n, 2n**63n, -(2n**63n) - 1n, 2n**64n + 5n, 2n**100n, true, '12']).join()",
        "0,18446744073709551615,9223372036854775808,9223372036854775807,5,0,1,12",
    ),
    ("new BigInt64Array([1])", "throws TypeError"),
    ("new Uint8Array([1n])", "throws TypeError"),
    ("new Int8Array(new BigInt64Array(1))", "throws TypeError"),
    ("new Uint8Array(new Float64Array([-1.5, 300])).join()", "255,44"),
    ("new Float32Array(new Int32Array([16777217])).join()", "16777216"),
    (
        "new Uint8ClampedArray(new Float64Array([-3, 1.5, 2.5, 999])).join()",
        "0,2,2,255",
    ),
    ("const b = new Uint8Array(new Int16Array([258]).buffer); b.join()", "2,1"),
]

ARRAYS = [
    ("new Uint8Array(3).join()", "0,0,0"),
    ("new Uint8Array([1,2,3]).length", "3"),
    ("new Uint8Array({length: 2, 0: 5, 1: 6}).join()", "5,6"),
    ("new Uint8Array(new Set([4,5])).join()", "4,5"),
    (
        "const b = new ArrayBuffer(8); [new Int16Array(b, 2).length, new Int16Array(b, 2, 1).byteLength, new Int16Array(b, 4).byteOffset].join()",
        "3,2,4",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 16}); const a = new Uint16Array(b); const x = a.length; b.resize(9); [x, a.length, a.byteLength].join()",
        "2,4,8",
    ),
    (
        "const b = new ArrayBuffer(8, {maxByteLength: 16}); const a = new Uint16Array(b, 2, 3); b.resize(4); [a.length, a.byteLength, a.byteOffset, String(a[0]), Object.keys(a).length].join()",
        "0,0,0,undefined,0",
    ),
    ("new Int16Array(new ArrayBuffer(8), 1)", "throws RangeError"),
    ("new Int16Array(new ArrayBuffer(3))", "throws RangeError"),
    ("new Int16Array(new ArrayBuffer(8), 2, 4)", "throws RangeError"),
    ("new Uint8Array(-1)", "throws RangeError"),
    ("new Uint8Array(2**40)", "throws RangeError"),
    ("Uint8Array(1)", "throws TypeError"),
    ("new (Object.getPrototypeOf(Uint8Array))()", "throws TypeError"),
    (
        "[Uint8Array.BYTES_PER_ELEMENT, new Float64Array(1).BYTES_PER_ELEMENT, Float16Array.BYTES_PER_ELEMENT].join()",
        "1,8,2",
    ),
    ("Uint8Array.from([1,2,3], x => x * 2).join()", "2,4,6"),
    ("Uint8Array.from({length: 3}, (_, i) => i).join()", "0,1,2"),
    ("Int8Array.of(1, 200, 3).join()", "1,-56,3"),
    ("Object.prototype.toString.call(new Float32Array(1))", "[object Float32Array]"),
    (
        "class A extends Uint8Array {}; const a = new A([1,2,3]).map(x => x); [a instanceof A, a.join()].join()",
        "true,1,2,3",
    ),
    (
        "const a = new Uint8Array([1,2,3]); a[5] = 9; a[-1] = 9; a['1.5'] = 9; [a[5], a[-1], a['1.5'], Object.keys(a)].join('|')",
        "|||0,1,2",
    ),
    (
        "const a = new Uint8Array([1,2,3]); a.foo = 1; a['01'] = 2; Object.keys(a).join()",
        "0,1,2,foo,01",
    ),
    (
        "const a = new Uint8Array(2); [1 in a, 2 in a, '-0' in a, delete a[0], delete a[9]].join()",
        "true,false,false,false,true",
    ),
    (
        "JSON.stringify(Object.getOwnPropertyDescriptor(new Uint8Array([7]), 0))",
        '{"value":7,"writable":true,"enumerable":true,"configurable":true}',
    ),
    (
        "Object.defineProperty(new Uint8Array(1), 0, {value: 3, enumerable: true, writable: true, configurable: true})[0]",
        "3",
    ),
    (
        "Object.defineProperty(new Uint8Array(1), 0, {value: 3, writable: false})",
        "throws TypeError",
    ),
    ("Object.defineProperty(new Uint8Array(1), 1, {value: 3})", "throws TypeError"),
    ("Object.freeze(new Uint8Array(1))", "throws TypeError"),
    ("Object.isFrozen(Object.freeze(new Uint8Array(0)))", "true"),
    ("Object.seal(new Uint8Array(1))", "throws TypeError"),
    (
        "const b = new ArrayBuffer(1, {maxByteLength: 2}); Object.preventExtensions(new Uint8Array(b))",
        "throws TypeError",
    ),
    (
        "const a = new Uint8Array(1); Object.create(a)[5] = 1; const o = Object.create(a); o[0] = 4; [a[0], o[0], Object.keys(o)].join('|')",
        "0|4|0",
    ),
    ("JSON.stringify(new Uint8Array([1,2]))", '{"0":1,"1":2}'),
    ("[].concat(new Uint8Array([1,2])).length", "1"),
    ("[...new Uint8Array([1,2]).entries()].join(';')", "0,1;1,2"),
    ("[...new Uint8Array([1,2]).keys()].join()", "0,1"),
    ("[...new Uint8Array([1,2])].join()", "1,2"),
    ("Array.prototype.map.call(new Uint8Array([1,2]), x => x * 2).join()", "2,4"),
    (
        "const a = new Uint8Array(2); const i = a.values(); a.buffer.transfer(); i.next()",
        "throws TypeError",
    ),
    ("new Uint8Array([1,2,3]).at(-1)", "3"),
    ("new Uint8Array([1,2,3]).at(3)", "undefined"),
    ("new Uint8Array([1,2,3,4,5]).copyWithin(1, 0, 3).join()", "1,1,2,3,5"),
    ("new Uint8Array([1,2,3,4,5]).copyWithin(0, 2).join()", "3,4,5,4,5"),
    ("new Uint8Array([1,2,3]).every(x => x > 0)", "true"),
    ("new Uint8Array([1,2,3]).some(x => x > 2)", "true"),
    ("new Uint8Array(4).fill(258, 1, -1).join()", "0,2,2,0"),
    ("new Uint8Array([1,2,3,4]).filter(x => x % 2).join()", "1,3"),
    (
        "[new Uint8Array([1,2,3]).find(x => x > 1), new Uint8Array([1,2,3]).findIndex(x => x > 1), new Uint8Array([1,2,3]).findLast(x => x < 3), new Uint8Array([1,2,3]).findLastIndex(x => x > 5)].join()",
        "2,1,2,-1",
    ),
    (
        "const r = []; new Uint8Array([1,2]).forEach((v, i) => r.push(v + ':' + i)); r.join()",
        "1:0,2:1",
    ),
    (
        "const a = new Float64Array([NaN, -0, 1]); [a.includes(NaN), a.indexOf(NaN), a.indexOf(0), a.lastIndexOf(1), a.includes('1'), a.indexOf(1, -1), a.indexOf(1, 9)].join()",
        "true,-1,1,2,false,2,-1",
    ),
    ("new BigInt64Array([1n, 2n]).indexOf(2n)", "1"),
    ("new Uint8Array([1,2]).join('-')", "1-2"),
    ("new Float64Array([1e21, -0, 0.5]).toString()", "1e+21,0,0.5"),
    ("new Uint8Array([1,2]).toLocaleString()", "1,2"),
    ("new Uint8Array([1,2]).map(x => x * 200).join()", "200,144"),
    ("new Uint8Array([1,2,3]).reduce((a, b) => a + b)", "6"),
    ("new Uint8Array([1,2,3]).reduceRight((a, b) => a + ',' + b, 'i')", "i,3,2,1"),
    ("new Uint8Array(0).reduce(x => x)", "throws TypeError"),
    ("new Uint8Array([1,2,3]).reverse().join()", "3,2,1"),
    ("new Int16Array([1,2,3]).toReversed().join()", "3,2,1"),
    ("const a = new Uint8Array(5); a.set([1,2], 3); a.join()", "0,0,0,1,2"),
    (
        "const a = new Uint8Array(5); a.set(new Int16Array([257,2]), 1); a.join()",
        "0,1,2,0,0",
    ),
    (
        "const a = new Uint8Array([1,2,3,4,5]); a.set(a.subarray(0, 3), 2); a.join()",
        "1,2,1,2,3",
    ),
    (
        "const a = new Uint8Array(8); a.set([1,2,3,4]); new Uint16Array(a.buffer, 0, 2).set(a.subarray(0, 2)); a.join()",
        "1,0,2,0,0,0,0,0",
    ),
    ("new Uint8Array(2).set([1,2,3])", "throws RangeError"),
    ("new Uint8Array(2).set([1], -1)", "throws RangeError"),
    ("new BigInt64Array(1).set(new Uint8Array(1))", "throws TypeError"),
    ("new Uint8Array([1,2,3,4]).slice(1, -1).join()", "2,3"),
    ("new Uint8Array([1,2,3,4]).subarray(-2).join()", "3,4"),
    (
        "const a = new Uint8Array([1,2,3,4]); a.subarray(1, 3)[0] = 9; a.join()",
        "1,9,3,4",
    ),
    (
        "const a = new Uint8Array([1,2,3,4,5]); class S extends Uint8Array { static get [Symbol.species]() { return function () { return new Uint8Array(a.buffer, 1); }; } }; a.constructor = S; a.slice(0, 4).join() + '/' + a.join()",
        "1,1,1,1/1,1,1,1,1",
    ),
    (
        "new Float64Array([3, NaN, -0, 0, -Infinity, 1]).sort().map(x => x).join() + '|' + Object.is(new Float64Array([0, -0]).sort()[0], -0)",
        "-Infinity,0,0,1,3,NaN|true",
    ),
    ("new Int8Array([3, -1, 2]).sort((a, b) => b - a).join()", "3,2,-1"),
    ("new BigUint64Array([3n, 1n, 2n]).sort().join()", "1,2,3"),
    ("new Uint8Array([10, 9, 1]).toSorted().join()", "1,9,10"),
    ("new Uint8Array([1,2,3]).sort(1)", "throws TypeError"),
    (
        "const a = new Uint8Array([1,2,3]); const b = a.with(-1, 7); a.join() + b.join()",
        "1,2,31,2,7",
    ),
    ("new Uint8Array([1,2,3]).with(3, 7)", "throws RangeError"),
    ("Uint8Array.prototype.values === Uint8Array.prototype[Symbol.iterator]", "true"),
    (
        "Object.getPrototypeOf(Uint8Array.prototype).toString === Array.prototype.toString",
        "true",
    ),
    ("Uint8Array.prototype.length", "throws TypeError"),
]

# A detach (transfer) or a shrink from inside a callback or a conversion.
CALLBACKS = [
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.sort((x, y) => { if (!b.detached && b.byteLength === 4) b.transfer(); return x - y; }); [r.join(), a.length].join('|')",
        "throws TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.set({length: 3, get 0() { b.transfer(); return 9; }, 1: 8, 2: 7}); [a.join(), a.length].join('|')",
        "throws TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.fill({valueOf() { b.transfer(); return 9; }}).join(); } catch (e) { r = e.name; } [r, a.length].join('|')",
        "TypeError|0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.slice({valueOf() { b.transfer(); return 0; }}).join(); } catch (e) { r = e.name; } r",
        "TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.map(x => { if (b.byteLength === 4) b.transfer(); return x === undefined ? 9 : x + 1; }); [r.join(), a.length].join('|')",
        "5,9,9,9|0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); [a.indexOf(1, {valueOf() { b.transfer(); return 0; }}), a.length].join()",
        "-1,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.indexOf(undefined, {valueOf() { b.transfer(); return 0; }})",
        "-1",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.includes(undefined, {valueOf() { b.transfer(); return 0; }})",
        "true",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.lastIndexOf(3, {valueOf() { b.transfer(); return 3; }})",
        "-1",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.join({toString() { b.transfer(); return '-'; }})",
        "---",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const seen = []; a.forEach(x => { seen.push(String(x)); if (b.byteLength === 4) b.transfer(); }); seen.join()",
        "4,undefined,undefined,undefined",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.copyWithin(0, {valueOf() { b.transfer(); return 1; }}).join(); } catch (e) { r = e.name; } r",
        "TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.with(0, {valueOf() { b.transfer(); return 9; }}).join(); } catch (e) { r = e.name; } r",
        "RangeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.subarray({valueOf() { b.transfer(); return 1; }}).join(); } catch (e) { r = e.name; } r",
        "TypeError",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.reverse; a.filter(x => { if (b.byteLength === 4) b.transfer(); return true; }).join()",
        "4,0,0,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.at({valueOf() { b.transfer(); return 3; }})",
        "undefined",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.sort((x, y) => { if (!b.detached && b.byteLength === 4) b.resize(2); return x - y; }); [r.join(), a.length].join('|')",
        "1,2|2",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.set({length: 3, get 0() { b.resize(2); return 9; }, 1: 8, 2: 7}); [a.join(), a.length].join('|')",
        "9,8|2",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.fill({valueOf() { b.resize(2); return 9; }}).join(); } catch (e) { r = e.name; } [r, a.length].join('|')",
        "9,9|2",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.slice({valueOf() { b.resize(2); return 0; }}).join(); } catch (e) { r = e.name; } r",
        "4,3,0,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.map(x => { if (b.byteLength === 4) b.resize(2); return x === undefined ? 9 : x + 1; }); [r.join(), a.length].join('|')",
        "5,4,9,9|2",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); [a.indexOf(1, {valueOf() { b.resize(2); return 0; }}), a.length].join()",
        "-1,2",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.indexOf(undefined, {valueOf() { b.resize(2); return 0; }})",
        "-1",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.includes(undefined, {valueOf() { b.resize(2); return 0; }})",
        "true",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.lastIndexOf(3, {valueOf() { b.resize(2); return 3; }})",
        "1",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.join({toString() { b.resize(2); return '-'; }})",
        "4-3--",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const seen = []; a.forEach(x => { seen.push(String(x)); if (b.byteLength === 4) b.resize(2); }); seen.join()",
        "4,3,undefined,undefined",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.copyWithin(0, {valueOf() { b.resize(2); return 1; }}).join(); } catch (e) { r = e.name; } r",
        "3,3",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.with(0, {valueOf() { b.resize(2); return 9; }}).join(); } catch (e) { r = e.name; } r",
        "9,3,0,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); let r; try { r = a.subarray({valueOf() { b.resize(2); return 1; }}).join(); } catch (e) { r = e.name; } r",
        "3",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); const r = a.reverse; a.filter(x => { if (b.byteLength === 4) b.resize(2); return true; }).join()",
        "4,3,0,0",
    ),
    (
        "const b = new ArrayBuffer(4, {maxByteLength: 4}); const a = new Uint8Array(b); a.set([4,3,2,1]); a.at({valueOf() { b.resize(2); return 3; }})",
        "undefined",
    ),
]


@pytest.mark.parametrize(("source", "expected"), CONVERSIONS)
def test_conversion(source, expected):
    assert evaluate(source) == expected


@pytest.mark.parametrize(("source", "expected"), ARRAYS)
def test_typed_array(source, expected):
    assert evaluate(source) == expected


@pytest.mark.parametrize(("source", "expected"), CALLBACKS)
def test_a_buffer_changed_while_a_method_runs(source, expected):
    assert evaluate(source) == expected


BIG = "const a = new Float64Array(10_000_000);"


def test_ten_million_elements_are_filled_and_summed():
    script = "const a = new Uint8Array(10_000_000).fill(3); a.lastIndexOf(3)"
    assert evaluate(script) == "9999999"


@pytest.mark.slow
@pytest.mark.parametrize(
    "script",
    [
        BIG + "a.fill(1); let s = 0; for (let i = 0; i < a.length; i++) s += a[i]",
        BIG + "a.fill(1); a.reduce((s, x) => s + x)",
        BIG + "for (;;) a.fill(1)",
        BIG + "for (;;) a.indexOf(2)",
        BIG + "for (;;) a.reverse()",
        BIG + "for (;;) a.set(a)",
        BIG + "for (;;) a.sort()",
        BIG + "a.join()",
        BIG + "Object.keys(a)",
        "for (;;) new ArrayBuffer(1 << 24)",
        (
            "const b = new ArrayBuffer(0, {maxByteLength: 1 << 24});"
            "for (;;) { b.resize(1 << 24); b.resize(0) }"
        ),
    ],
)
def test_the_step_budget_stops_work_over_a_large_array(script):
    with pytest.raises(js.Terminated):
        evaluate(script, steps=100_000)
    gc.collect()  # a realm is a cycle, and its 80 MB would wait for a collection


def test_interrupt_stops_work_over_a_large_array():
    agent = js.get_engine("python").create_agent()
    realm = agent.create_realm()
    stop = realm.host_function(agent.interrupt, "stop", 0)
    realm.global_object.set("stop", stop)
    with pytest.raises(js.Terminated):
        realm.evaluate_script(BIG + "stop(); a.fill(1); a.fill(2)")
    del agent, realm, stop
    gc.collect()


# An Array source is read at once where no script can tell, and only there.
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("new Uint8Array([1, , 3]).join()", "1,0,3"),
        ("Array.prototype[1] = 7; new Uint8Array([1, , 3]).join()", "1,7,3"),
        (
            (
                "const a = [1, 2]; a[Symbol.iterator] = function* () { yield 9 };"
                "new Uint8Array(a).join()"
            ),
            "9",
        ),
        (
            (
                "const next = [][Symbol.iterator]().__proto__.next;"
                "let n = 0; [][Symbol.iterator]().__proto__.next = function () {"
                "  return n++ ? {done: true} : {value: 5, done: false} };"
                "new Uint8Array([1, 2]).join()"
            ),
            "5",
        ),
        (
            (
                "const a = [{valueOf() { a.length = 0; return 1 }}, 2];"
                "new Uint8Array(a).join()"
            ),
            "1,2",
        ),
    ],
)
def test_construction_from_an_array(source, expected):
    assert evaluate(source) == expected


def test_slice_into_another_type_over_the_same_buffer_reads_what_it_wrote():
    script = """
    const a = new Uint8Array([1, 2, 3, 4]);
    class Over extends Uint8Array {
      static get [Symbol.species]() {
        return function () { return new Int8Array(a.buffer, 1); };
      }
    }
    a.constructor = Over;
    a.slice(0, 3);
    a.join()
    """
    assert evaluate(script) == "1,1,1,1"
