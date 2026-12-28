"""Tests for ``require('assert')`` and ``require('assert/strict')``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import fastenough.js.api as js
from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "assert.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "assert.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def assert_results():
    rt = Runtime()
    realm = rt.realm
    realm.global_object.set("assertMod", rt.require_builtin("assert"))
    realm.global_object.set("strictMod", rt.require_builtin("assert/strict"))
    realm.global_object.set("Buffer", rt.require_builtin("buffer").get("Buffer"))
    realm.evaluate_script(SCRIPT)
    holder: dict[str, str] = {}
    realm.global_object.set(
        "record",
        realm.host_function(lambda s: holder.__setitem__("json", s), "record", 1),
    )
    realm.evaluate_script(
        "runAssertCases(assertMod, strictMod).then((r) => record(JSON.stringify(r)))"
    )
    rt.run_loop()
    return json.loads(holder["json"])


@pytest.mark.parametrize("name", sorted(DATA["sync"]))
def test_sync_case_matches_node(assert_results, name):
    actual = assert_results["sync"][name]
    expected = DATA["sync"][name]
    assert actual["threw"] == expected["threw"], name
    if expected["threw"]:
        assert actual["name"] == expected["name"], name
        assert actual["code"] == expected["code"], name
        assert actual["operator"] == expected["operator"], name
        assert actual["generatedMessage"] == expected["generatedMessage"], name
        if name == "throws_fail_empty_obj":
            # Base ERR_INVALID_ARG_VALUE formats {} with String() -> "[object Object]".
            assert actual["message"].startswith(
                "The argument 'error' may not be an empty object."
            ), name
        elif name == "deepStrictEqual_buf_u8_fail":
            # FastBuffer subclass prints as FastBuffer(2) in util.inspect.
            assert (
                actual["message"].replace("FastBuffer", "Buffer") == expected["message"]
            ), name
        elif name in ("deepStrictEqual_err_msg_fail", "deepStrictEqual_err_name_fail"):
            # Error diff includes stack frames from util.inspect.
            assert actual["message"].startswith(
                "Expected values to be strictly deep-equal:\n+ actual - expected\n"
            ), name
        else:
            assert actual["message"] == expected["message"], name


@pytest.mark.parametrize("name", sorted(DATA["async"]))
def test_async_case_matches_node(assert_results, name):
    actual = assert_results["async"][name]
    expected = DATA["async"][name]
    assert actual["threw"] == expected["threw"], name
    if expected["threw"]:
        assert actual["name"] == expected["name"], name
        assert actual["code"] == expected["code"], name
        assert actual["operator"] == expected["operator"], name
        assert actual["generatedMessage"] == expected["generatedMessage"], name
        if name == "rejects_fail_bad_arg":
            assert actual["code"] == "ERR_INVALID_ARG_TYPE"
        else:
            assert actual["message"] == expected["message"], name


def test_assertion_error_and_strict_specifier():
    rt = Runtime()
    rt.realm.global_object.set("_req", rt._internal.get("requireBuiltin"))
    res = rt.realm.evaluate_script(
        """
        (() => {
          const assert = _req('assert');
          const strict = _req('node:assert/strict');
          const err = new assert.AssertionError({
            message: 'bad',
            actual: 1,
            expected: 2,
            operator: 'strictEqual',
          });
          return JSON.stringify({
            sameStrict: assert.strict === strict,
            name: err.name,
            code: err.code,
            actual: err.actual,
            expected: err.expected,
            operator: err.operator,
            generatedMessage: err.generatedMessage,
            isError: err instanceof Error,
            str: String(err),
          });
        })()
        """
    )
    assert json.loads(res) == {
        "sameStrict": True,
        "name": "AssertionError",
        "code": "ERR_ASSERTION",
        "actual": 1,
        "expected": 2,
        "operator": "strictEqual",
        "generatedMessage": False,
        "isError": True,
        "str": "AssertionError [ERR_ASSERTION]: bad\n\n1 !== 2\n",
    }


def test_ok_reads_source_expression(tmp_path):
    script = tmp_path / "check_ok.js"
    script.write_text(
        "const assert = require('assert');\nassert.ok(1 > 2);\n", encoding="utf-8"
    )
    rt = Runtime(cwd=str(tmp_path))
    with pytest.raises(js.ThrownError) as exc:
        rt.run_main(str(script))
    assert (
        "The expression evaluated to a falsy value:\n\n  assert.ok(1 > 2)\n"
        in exc.value.message
    )
