"""Writes ``prepare_stack_trace.json``: what Node 26.15.0 produces for
``Error.prepareStackTrace`` and ``CallSite`` methods.

    python tests/js/python/builtins/data/dump_prepare_stack_trace.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess

CASES = {
    "top_level_sloppy": "new Error('top')",
    "sloppy_ctor_and_fn": (
        "function Foo() { return new Error('c') }\n"
        "function outer() { return new Foo() }\n"
        "outer()"
    ),
    "strict_method": (
        "'use strict';\nclass Bar { m() { return new Error('m') } }\nnew Bar().m()"
    ),
    "class_static_and_getter": (
        "class C { static s() { return new Error('s') } "
        "get g() { return new Error('g') } }\n"
        "new C().g"
    ),
    "nested_inner_fn": (
        "function outer() {\n"
        "  function inner() { return new Error('in') }\n"
        "  return inner()\n"
        "}\n"
        "outer()"
    ),
    "anonymous_arrow": "(() => new Error('anon'))()",
    "eval_inside_fn": ("function h() { return eval(\"new Error('ev')\") }\nh()"),
    "new_function_call": "new Function(\"return new Error('fn')\")()",
}

_HARNESS = r"""
const vm = require('vm');
const crypto = require('crypto');
const cases = JSON.parse(process.argv[1]);
const out = {};

for (const [name, code] of Object.entries(cases)) {
  const prev = Error.prepareStackTrace;
  let captured = null;
  Error.prepareStackTrace = (err, sites) => {
    captured = sites
      .filter((s) => {
        const f = s.getFileName();
        return !f || (!f.startsWith('node:') && f !== '[eval]' && f !== '[eval]-wrapper');
      })
      .map((s) => ({
        fileName: s.getFileName() === undefined ? null : s.getFileName(),
        fileNameUndef: s.getFileName() === undefined,
        lineNumber: s.getLineNumber(),
        columnNumber: s.getColumnNumber(),
        functionName: s.getFunctionName(),
        hasFunction: typeof s.getFunction(),
        hasThis: typeof s.getThis(),
        typeName: s.getTypeName(),
        methodName: s.getMethodName(),
        isNative: s.isNative(),
        isToplevel: s.isToplevel(),
        isEval: s.isEval(),
        isConstructor: s.isConstructor(),
        isAsync: s.isAsync(),
        isPromiseAll: s.isPromiseAll(),
        promiseIndex: s.getPromiseIndex(),
        scriptNameOrSourceURL:
          s.getScriptNameOrSourceURL() === undefined
            ? null
            : s.getScriptNameOrSourceURL(),
        evalOrigin: s.getEvalOrigin() === undefined ? null : s.getEvalOrigin(),
        scriptHashMatch:
          s.getScriptHash() ===
          crypto.createHash('sha256').update(code).digest('hex'),
        scriptHashLen: s.getScriptHash().length,
        toString: s.toString(),
      }));
    return 'PREPARED';
  };
  try {
    const err = vm.runInThisContext(code, { filename: 'case.js' });
    err.stack;
    out[name] = { code, sites: captured };
  } finally {
    Error.prepareStackTrace = prev;
  }
}

process.stdout.write(JSON.stringify(out, null, 2) + '\n');
"""


def main() -> None:
    proc = subprocess.run(
        ["node", "-e", _HARNESS, json.dumps(CASES)],
        capture_output=True,
        text=True,
        check=True,
    )
    path = pathlib.Path(__file__).with_name("prepare_stack_trace.json")
    path.write_text(proc.stdout, encoding="utf-8")


if __name__ == "__main__":
    main()
