"""Writes ``error_stack.json``: what Node 26.15.0 makes of each case.

    python tests/js/python/builtins/data/dump_error_stack.py

Each case runs as the script ``case.js``; frames of Node's own files are left
out.
"""

from __future__ import annotations

import json
import pathlib
import subprocess

CASES = {
    "named function": "function f() { return new Error('boom').stack }\nf()",
    "constructor and methods": "class Foo { constructor() { this.s = new Error('c').stack } bar() { return new Error('m').stack } static st() { return new Error('s').stack } get g() { return new Error('g').stack } #p() { return new Error('p').stack } q() { return this.#p() } }\n[new Foo().s, new Foo().bar(), Foo.st(), new Foo().g, new Foo().q()].join('\\n')",
    "object methods": "const o = { baz() { return new Error('o').stack }, q: function () { return new Error('q').stack }, 'a b': () => new Error('ab').stack };\n[o.baz(), o.q(), o['a b']()].join('\\n')",
    "anonymous": "[(() => new Error('a').stack)(), (function () { return new Error('b').stack })()].join('\\n')",
    "receivers": "var K = function () { return new Error('k').stack };\n[K.call(5), K.call({}), K.call([]), K.call('s')].join('\\n')",
    "construct": "function N() { this.s = new Error('n').stack }\nnew N().s",
    "subclass errors": "class T extends Error { constructor() {\n  super('t') } }\nclass E2 extends Error {}\n[new T().stack, new E2('e2').stack].join('\\n')",
    "engine errors": "const out = [];\nfor (const f of [() => null.x, () => undefined.foo(), () => ({}).b.c, () => nothing]) {\n  try { f() } catch (e) { out.push(e.stack.split('\\n').slice(1, 3).join()) }\n}\nout.join('\\n')",
    "throw site": "function thr() {\n  throw new Error('x')\n}\nfunction g() { return 1 }\nfunction u() { thr(g()) }\ntry { u() } catch (e) { e.stack }",
    "read late": "const e = new Error('a'); e.message = 'b';\nconst f = new TypeError('x'); f.stack; f.message = 'y';\n[e.stack.split('\\n')[0], f.stack.split('\\n')[0]].join()",
    "set": "const e = new Error('d'); e.stack = 5;\nconst d = Object.getOwnPropertyDescriptor(e, 'stack');\n[e.stack, typeof d.get, typeof d.set, d.enumerable, d.configurable].join()",
    "shape": "const e = new Error('m'); const d = Object.getOwnPropertyDescriptor(e, 'stack');\nconst child = Object.create(e);\n[Object.getOwnPropertyNames(e), 'stack' in Error.prototype, child.stack === e.stack, d.get.call({}), d.set.call({}, 1), d.get === Object.getOwnPropertyDescriptor(new RangeError(), 'stack').get].join()",
    "limit": "function a() { b() } function b() { c() } function c() { out.push(new Error('l').stack) }\nconst out = [];\nfor (const n of [2, 0, -1, NaN, 1.7, 'a']) { Error.stackTraceLimit = n; a() }\nout.map(String).join('|')",
    "limit property": "const d = Object.getOwnPropertyDescriptor(Error, 'stackTraceLimit');\nJSON.stringify([d, Error.captureStackTrace.length, Error.captureStackTrace.name])",
    "no limit": "delete Error.stackTraceLimit;\nconst e = new Error('x'); const o = {}; Error.captureStackTrace(o);\n[Object.getOwnPropertyNames(e), e.stack, o.stack, Object.getOwnPropertyNames(o)].join()",
    "capture": "const o = { name: 'N', message: 'M' };\nfunction h() { Error.captureStackTrace(o, h) }\nfunction k() { h() }\nk(); o.name = 'Z'; const p = {}; Error.captureStackTrace(p);\n[o.stack, p.stack, Object.keys(o), Object.getOwnPropertyNames(p)].join('\\n')",
    "capture not on stack": "const o = {}; Error.captureStackTrace(o, function nothere() {}); o.stack",
    "capture errors": "const out = [];\nfor (const v of [1, undefined, new Proxy({}, {}), Object.preventExtensions({})]) {\n  try { Error.captureStackTrace(v) } catch (e) { out.push(e.name + ': ' + e.message) }\n}\nout.join('\\n')",
    "header throws": "const e = new Error('x'); e.name = { toString() { throw 'bad' } };\nlet r; try { e.stack } catch (t) { r = t }\nr",
    "constructor error": "Object.getOwnPropertyNames(new AggregateError([1], 'ag')).join()",
}

_RUN = (
    "process.stdout.write(String(require('vm')"
    ".runInThisContext(process.argv[1], { filename: 'case.js' })))"
)


def main() -> None:
    table = {}
    for name, code in CASES.items():
        out = subprocess.run(
            ["node", "-e", _RUN, code], capture_output=True, text=True, check=True
        ).stdout
        lines = [
            line
            for line in out.split("\n")
            if "node:" not in line and "[eval]" not in line
        ]
        table[name] = {"code": code, "node": "\n".join(lines)}
    path = pathlib.Path(__file__).with_name("error_stack.json")
    path.write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
