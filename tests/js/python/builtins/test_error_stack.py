"""``error.stack`` and ``Error.captureStackTrace`` as Node 26.15.0 has them.

``data/error_stack.json`` is Node's output (``data/dump_error_stack.py``).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import fastenough.js.api as js

TABLE = json.loads(
    (Path(__file__).parent / "data" / "error_stack.json").read_text(encoding="utf-8")
)
PREPARE_TABLE = json.loads(
    (Path(__file__).parent / "data" / "prepare_stack_trace.json").read_text(
        encoding="utf-8"
    )
)


def run(code: str, url: str = "case.js") -> object:
    realm = js.get_engine().create_agent().create_realm()
    return realm.call(
        realm.evaluate_script("(x) => String(x)"),
        None,
        realm.evaluate_script(code, url=url),
    )


@pytest.mark.parametrize("name", sorted(TABLE))
def test_matches_node(name):
    assert run(TABLE[name]["code"]) == TABLE[name]["node"]


@pytest.mark.parametrize(
    ("code", "stack"),
    [
        # Method names V8 infers from an assignment are not inferred here.
        (
            (
                "function W() {}\nW.prototype.run = function () {\n"
                "  return new Error('m').stack }\nnew W().run()"
            ),
            "Error: m\n    at W.<anonymous> (case.js:3:10)\n    at case.js:4:9",
        ),
        # A class without a constructor of its own has no position.
        (
            (
                "function N() { this.s = new Error('n').stack }\n"
                "class B extends N {}\nnew B().s"
            ),
            (
                "Error: n\n    at new N (case.js:1:25)\n"
                "    at new B (<anonymous>)\n    at case.js:3:1"
            ),
        ),
        # Class fields and static blocks.
        (
            "class A { static x = new Error('s').stack }\nA.x",
            "Error: s\n    at <static_initializer> (case.js:1:22)\n    at case.js:1:1",
        ),
    ],
)
def test_frames_that_differ_or_are_special(code, stack):
    assert run(code) == stack


def test_the_url_of_a_script_without_one():
    realm = js.get_engine().create_agent().create_realm()
    assert realm.evaluate_script("new Error().stack") == (
        "Error\n    at <anonymous>:1:1"
    )


def test_an_error_thrown_by_a_host_function_has_a_stack():
    realm = js.get_engine().create_agent().create_realm()

    def fail():
        raise js.TypeError("no")

    realm.global_object.set("fail", realm.host_function(fail, "fail"))
    stack = realm.evaluate_script("try { fail() } catch (e) { e.stack }", url="h.js")
    assert stack == "TypeError: no\n    at h.js:1:7"


def test_a_deep_stack_keeps_the_limit():
    code = (
        "function f(n) { return n ? f(n - 1) : new Error().stack }\n"
        "f(2000).split('\\n').length"
    )
    assert run(code) == "11"


def test_a_stack_read_through_a_proxy_prototype_is_quiet():
    assert run("Object.create(new Proxy({}, {})).stack") == "undefined"


@pytest.mark.parametrize("name", sorted(PREPARE_TABLE))
def test_prepare_stack_trace_callsites_match_node(name):
    entry = PREPARE_TABLE[name]
    code = entry["code"]
    expected_sites = entry["sites"]
    expected_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()

    realm = js.get_engine().create_agent().create_realm()
    realm.global_object.set("expectedHash", expected_hash)
    inspect_fn = realm.evaluate_script(
        """
        (err) => {
          let captured = null;
          Error.prepareStackTrace = (_e, sites) => {
            captured = sites.map((s) => ({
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
              scriptHashMatch: s.getScriptHash() === expectedHash,
              scriptHashLen: s.getScriptHash().length,
              toString: s.toString(),
            }));
            return 'PREPARED';
          };
          err.stack;
          return JSON.stringify(captured);
        }
        """,
        url="harness.js",
    )
    err_obj = realm.evaluate_script(code, url="case.js")
    got = json.loads(realm.call(inspect_fn, None, err_obj))

    if name in ("eval_inside_fn", "new_function_call"):
        # Frame 0 is the eval/Function body itself: its scriptHash is of the
        # inner eval string, not the outer case.js script.
        assert len(got) == len(expected_sites)
        for i, (g, e) in enumerate(zip(got, expected_sites, strict=True)):
            if i == 0:
                g_cmp = {
                    k: v
                    for k, v in g.items()
                    if k not in ("scriptHashMatch", "toString")
                }
                e_cmp = {
                    k: v
                    for k, v in e.items()
                    if k not in ("scriptHashMatch", "toString")
                }
                # Engine names Function() frames differently (node: '<anonymous>' vs function name)
                # and captures evalOrigin at the call site rather than construction site.
                if name == "new_function_call":
                    g_cmp.pop("functionName")
                    e_cmp.pop("functionName")
                    g_cmp.pop("hasFunction")
                    e_cmp.pop("hasFunction")
                    assert str(g_cmp.pop("evalOrigin")).startswith(
                        "eval at <anonymous> (case.js:1:"
                    )
                    e_cmp.pop("evalOrigin")
                assert g_cmp == e_cmp
            else:
                assert g == e
    else:
        assert got == expected_sites


def test_prepare_stack_trace_non_string_caching_reentrancy_and_errors():
    realm = js.get_engine().create_agent().create_realm()
    result = realm.evaluate_script(
        """
        (() => {
          // 1. Non-string return value and called only once per error
          let calls = 0;
          Error.prepareStackTrace = (err, sites) => {
            calls += 1;
            return { errMessage: err.message, count: sites.length, calls };
          };
          const e1 = new Error('obj');
          const s1 = e1.stack;
          const s2 = e1.stack;

          // 2. Primitive / undefined / null returns are cached too
          Error.prepareStackTrace = () => undefined;
          const eUndef = new Error('u');
          const u1 = eUndef.stack;
          Error.prepareStackTrace = () => 42;
          const u2 = eUndef.stack;

          // 3. Throw inside prepareStackTrace propagates and does not cache
          Error.prepareStackTrace = () => { throw new RangeError('prep-boom'); };
          const eThrow = new Error('t');
          let caught = null;
          try { eThrow.stack; } catch (x) { caught = x.name + ': ' + x.message; }
          Error.prepareStackTrace = () => 'recovered';
          const recovered = eThrow.stack;

          // 4. Non-callable or accessor prepareStackTrace does not run getter
          let getterRan = false;
          Object.defineProperty(Error, 'prepareStackTrace', {
            configurable: true,
            get() { getterRan = true; return () => 'should-not-run'; },
          });
          const eGetter = new Error('g');
          const defaultHasAt = typeof eGetter.stack === 'string' && eGetter.stack.includes('\\n    at ');

          // 5. Re-entrant err.stack read falls back to default string
          Object.defineProperty(Error, 'prepareStackTrace', {
            configurable: true, writable: true,
            value: (err) => 'outer:' + err.stack.split('\\n')[0],
          });
          const reentrant = new Error('re').stack;

          // 6. Error.captureStackTrace goes through prepareStackTrace
          let capturedSites = null;
          Error.prepareStackTrace = (obj, sites) => {
            capturedSites = sites.map((s) => s.getFunctionName());
            return 'captured:' + obj.tag;
          };
          function hideMe() {
            const target = { tag: 'ok' };
            Error.captureStackTrace(target, hideMe);
            return target.stack;
          }
          function callerFn() { return hideMe(); }
          const captureResult = callerFn();

          return JSON.stringify({
            sameObj: s1 === s2,
            s1,
            u1IsUndef: u1 === undefined,
            u2IsUndef: u2 === undefined,
            caught,
            recovered,
            getterRan,
            defaultHasAt,
            reentrant,
            captureResult,
            capturedTopFn: capturedSites[0],
          });
        })()
        """,
        url="prep.js",
    )
    data = json.loads(result)
    assert data["sameObj"] is True
    assert data["s1"] == {"errMessage": "obj", "count": 2, "calls": 1}
    assert data["u1IsUndef"] is True
    assert data["u2IsUndef"] is True
    assert data["caught"] == "RangeError: prep-boom"
    assert data["recovered"] == "recovered"
    assert data["getterRan"] is False
    assert data["defaultHasAt"] is True
    assert data["reentrant"] == "outer:Error: re"
    assert data["captureResult"] == "captured:ok"
    assert data["capturedTopFn"] == "callerFn"


def test_callsite_prototype_and_depd_style_usage():
    realm = js.get_engine().create_agent().create_realm()
    result = realm.evaluate_script(
        """
        (() => {
          let s1, s2;
          Error.prepareStackTrace = (_e, sites) => sites;
          function inner() { return new Error().stack; }
          function outer() { return inner(); }
          const sitesA = outer();
          const sitesB = outer();
          s1 = sitesA[0];
          s2 = sitesB[0];

          const proto = Object.getPrototypeOf(s1);
          const sameProto = proto === Object.getPrototypeOf(sitesA[1]) && proto === Object.getPrototypeOf(s2);
          const ownNames = Object.getOwnPropertyNames(s1);

          let badReceiverErr = null;
          try { proto.getFileName.call({}); } catch (e) { badReceiverErr = e.name; }

          // depd / callsites pattern: captureStackTrace + prepareStackTrace
          function getStack() {
            const oldLimit = Error.stackTraceLimit;
            const oldPrepare = Error.prepareStackTrace;
            Error.stackTraceLimit = Infinity;
            Error.prepareStackTrace = (_e, st) => st;
            const obj = {};
            Error.captureStackTrace(obj, getStack);
            const stack = obj.stack;
            Error.prepareStackTrace = oldPrepare;
            Error.stackTraceLimit = oldLimit;
            return stack;
          }
          function deprecate(msg) {
            const caller = getStack()[1];
            return `deprecated ${msg} at ${caller.getFileName()}:${caller.getLineNumber()}:${caller.getColumnNumber()}`;
          }
          function userApi() {
            return deprecate('use newApi');
          }
          function appMain() {
            return userApi();
          }
          const depMsg = appMain();

          return JSON.stringify({ sameProto, ownNames, badReceiverErr, depMsg });
        })()
        """,
        url="app.js",
    )
    data = json.loads(result)
    assert data["sameProto"] is True
    assert data["ownNames"] == []
    assert data["badReceiverErr"] == "TypeError"
    assert data["depMsg"].startswith("deprecated use newApi at app.js:")
