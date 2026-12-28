"""The test262 runner, with a fake executor and a tiny fake checkout."""

import pytest

from fastenough.js.test262 import (
    Execution,
    ExpectedFailures,
    Result,
    compare,
    find_tests,
    parse_test,
    run_test,
)

HEADER = """/*---
description: x
{extra}
---*/
"""


class Recorder:
    """An executor that records the scripts and answers as told."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def execute(self, scripts, *, is_async):
        self.calls.append(([script.url for script in scripts], scripts, is_async))
        return self.answers.pop(0) if self.answers else Execution()


@pytest.fixture
def checkout(tmp_path):
    harness = tmp_path / "harness"
    harness.mkdir()
    for name in ("assert.js", "sta.js", "doneprintHandle.js", "compareArray.js"):
        (harness / name).write_text(f"// {name}\n")
    (tmp_path / "test" / "language").mkdir(parents=True)
    return tmp_path


def write(checkout, name, extra="", body="1;\n"):
    path = checkout / "test" / "language" / name
    path.write_bytes((HEADER.format(extra=extra) + body).encode())
    return f"test/language/{name}"


def test_front_matter():
    test = parse_test(
        "t.js",
        HEADER.format(
            extra="flags: [onlyStrict, async]\nincludes:\n  - compareArray.js\n"
            "  - propertyHelper.js\nfeatures: [Symbol, 'BigInt']\n"
            "negative:\n  phase: parse\n  type: SyntaxError"
        ),
    )
    assert test.flags == {"onlyStrict", "async"}
    assert test.includes == ("compareArray.js", "propertyHelper.js")
    assert test.features == {"Symbol", "BigInt"}
    assert (test.negative_phase, test.negative_type) == ("parse", "SyntaxError")


@pytest.mark.parametrize(
    ("flags", "scenarios"),
    [
        ("", ("sloppy", "strict")),
        ("flags: [onlyStrict]", ("strict",)),
        ("flags: [noStrict]", ("sloppy",)),
        ("flags: [raw]", ("sloppy",)),
    ],
)
def test_scenarios(checkout, flags, scenarios):
    path = write(checkout, "a.js", flags)
    results = run_test(checkout, path, Recorder())
    assert [r.scenario for r in results] == list(scenarios)
    assert all(r.outcome == "pass" for r in results)


def test_harness_and_strict_prefix(checkout):
    path = write(checkout, "a.js", "includes: [compareArray.js]", body="x;\r\n")
    recorder = Recorder()
    run_test(checkout, path, recorder)
    (sloppy_urls, sloppy, _), (_, strict, _) = recorder.calls
    assert sloppy_urls == [
        "harness/assert.js",
        "harness/sta.js",
        "harness/compareArray.js",
        path,
    ]
    assert strict[-1].source.startswith('"use strict";\n/*---')
    assert sloppy[-1].source.endswith("x;\r\n")  # line terminators kept as is


def test_raw_has_no_harness(checkout):
    path = write(checkout, "a.js", "flags: [raw]")
    recorder = Recorder()
    run_test(checkout, path, recorder)
    assert recorder.calls[0][0] == [path]


def test_async(checkout):
    path = write(checkout, "a.js", "flags: [async]")
    recorder = Recorder(
        Execution(output=["Test262:AsyncTestComplete"]),
        Execution(output=["Test262:AsyncTestFailure:Test262Error: no"]),
    )
    sloppy, strict = run_test(checkout, path, recorder)
    assert "harness/doneprintHandle.js" in recorder.calls[0][0]
    assert recorder.calls[0][2] is True
    assert sloppy.outcome == "pass"
    assert (strict.outcome, strict.message) == ("fail", "Test262Error: no")
    (missing,) = run_test(
        checkout, write(checkout, "b.js", "flags: [async, raw]"), Recorder()
    )
    assert missing.outcome == "fail"


def test_negative(checkout):
    path = write(
        checkout,
        "a.js",
        "flags: [noStrict]\nnegative:\n  phase: parse\n  type: SyntaxError",
    )
    assert run_test(checkout, path, Recorder())[0].outcome == "fail"
    right = Execution(threw=True, error_name="SyntaxError")
    assert run_test(checkout, path, Recorder(right))[0].outcome == "pass"
    wrong = Execution(threw=True, error_name="TypeError", message="m")
    result = run_test(checkout, path, Recorder(wrong))[0]
    assert result.outcome == "fail"
    assert "TypeError: m" in result.message


@pytest.mark.parametrize(
    ("execution", "outcome"),
    [
        (Execution(threw=True, error_name="Test262Error", message="m"), "fail"),
        (Execution(outcome="unsupported", message="generators"), "unsupported"),
        (Execution(outcome="timeout"), "timeout"),
        (Execution(outcome="crash", message="KeyError: x"), "fail"),
    ],
)
def test_outcomes(checkout, execution, outcome):
    path = write(checkout, "a.js", "flags: [noStrict]")
    assert run_test(checkout, path, Recorder(execution))[0].outcome == outcome


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        ("features: [Temporal]", "feature Temporal"),
        ("features: [IsHTMLDDA]", "host IsHTMLDDA"),
        ("includes: [detachArrayBuffer.js]", "host detachArrayBuffer"),
    ],
)
def test_skips(checkout, extra, reason):
    path = write(checkout, "a.js", extra)
    recorder = Recorder()
    results = run_test(checkout, path, recorder)
    assert {(r.outcome, r.message) for r in results} == {("skip", reason)}
    assert not recorder.calls


def test_find_tests(checkout):
    write(checkout, "b.js")
    write(checkout, "a.js")
    write(checkout, "a_FIXTURE.js")
    assert list(find_tests(checkout, ["test/language"])) == [
        "test/language/a.js",
        "test/language/b.js",
    ]
    assert list(find_tests(checkout, ["test/language/b.js"])) == ["test/language/b.js"]


def test_expected_failures_round_trip(tmp_path):
    path = tmp_path / "expected.txt"
    path.write_text(
        "# Generators are not written yet\n# (roadmap step 4)\n"
        "a.js [sloppy]\na.js [strict]\n\n# Date\nd.js [strict]\n"
    )
    expected = ExpectedFailures.read(path)
    assert expected.groups == [
        (
            "Generators are not written yet\n(roadmap step 4)",
            ["a.js [sloppy]", "a.js [strict]"],
        ),
        ("Date", ["d.js [strict]"]),
    ]
    updated = expected.update({"a.js [strict]", "new.js [sloppy]"})
    updated.write(path)
    assert path.read_text() == (
        "# Generators are not written yet\n# (roadmap step 4)\na.js [strict]\n\n"
        "# Not sorted yet\nnew.js [sloppy]\n"
    )


def test_compare():
    results = [
        Result("a.js", "sloppy", "fail"),
        Result("b.js", "sloppy", "pass"),
        Result("c.js", "sloppy", "skip"),
        Result("d.js", "sloppy", "timeout"),
    ]
    surprises, fixed = compare(results, {"b.js [sloppy]", "d.js [sloppy]"})
    assert [r.key for r in surprises] == ["a.js [sloppy]"]
    assert [r.key for r in fixed] == ["b.js [sloppy]"]


def test_api_executor_runs_on_the_reference_engine():
    """The real executor: a new agent and realm with ``print`` and ``$262``."""
    from fastenough.js import get_engine
    from fastenough.js.test262 import ApiExecutor, Script

    execution = ApiExecutor(get_engine()).execute(
        [Script("print(1, 'a'); $262.evalScript('print(typeof $262.global)')", "t.js")],
        is_async=False,
    )
    assert (execution.outcome, execution.threw) == (None, False)
    assert execution.output == ["1.0 a", "object"]


@pytest.mark.parametrize("newline", ["\r", "\r\n"])
def test_front_matter_with_other_line_endings(newline):
    source = newline.join(["/*---", "includes: [a.js]", "flags: [raw]", "---*/"])
    case = parse_test("t.js", source)
    assert (case.includes, case.flags) == (("a.js",), frozenset({"raw"}))


def test_main_with_workers_and_expected_failures(checkout, capsys):
    from fastenough.js.test262.run import main

    write(checkout, "good.js")
    write(checkout, "bad.js", body="throw new Error('no');\n")
    expected = checkout / "expected.txt"
    common = [str(checkout), "-j", "2", "--expected", str(expected)]
    assert main([*common, "--update"]) == 0
    assert "bad.js [strict]" in expected.read_text()
    assert "good.js" not in expected.read_text()
    assert main(common) == 0
    assert "2 files: fail 2, pass 2" in capsys.readouterr().out


def test_a_test_whose_worker_died_fails_in_each_scenario(checkout):
    from fastenough.js.test262.run import _died

    path = write(checkout, "a.js", "flags: [onlyStrict]")
    assert [(r.key, r.outcome) for r in _died(checkout, path)] == [
        ("test/language/a.js [strict]", "fail")
    ]


def test_workers_run_in_the_zone_asked_for():
    import subprocess
    import sys

    code = (
        "import os, time\n"
        "from fastenough.js.test262.run import _settle_process\n"
        "_settle_process(None, 'Asia/Kolkata')\n"
        "print(os.environ['TZ'], time.localtime(0).tm_gmtoff)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.split() == ["Asia/Kolkata", "19800"]


def run_module_test(checkout, extra, body, **files):
    from fastenough.js import get_engine
    from fastenough.js.test262 import ApiExecutor

    (checkout / "harness" / "doneprintHandle.js").write_text(
        "function $DONE(e) { print(e ? 'Test262:AsyncTestFailure:' + e "
        ": 'Test262:AsyncTestComplete'); }\n"
    )
    for name, text in files.items():
        path = checkout / "test" / "language" / name.replace("_json", ".json")
        path.with_suffix(path.suffix or ".js").write_text(text)
    path = write(checkout, "m.js", f"flags: [module{extra[0]}]{extra[1]}", body)
    (result,) = run_test(checkout, path, ApiExecutor(get_engine()))
    return result


def test_module_imports_fixtures_and_itself(checkout):
    result = run_module_test(
        checkout,
        ("", ""),
        "import {b} from './b_FIXTURE.js';\nimport * as self from './m.js';\n"
        "export const a = 1;\nif (b !== 2 || self.a !== 1) throw new Error('bad');\n"
        "if (this !== undefined) throw new Error('this');\n",
        b_FIXTURE="export const b = 2;\n",
    )
    assert (result.outcome, result.message) == ("pass", "")


def test_module_json_import(checkout):
    result = run_module_test(
        checkout,
        ("", ""),
        "import v from './d.json' with {type: 'json'};\n"
        "if (v.a !== 1) throw new Error('bad');\n",
        d_json='{"a": 1}',
    )
    assert (result.outcome, result.message) == ("pass", "")


@pytest.mark.parametrize(
    ("phase", "body", "outcome"),
    [
        ("parse", "export x;", "pass"),
        ("resolution", "export x;", "fail"),
        ("resolution", "import {zz} from './b_FIXTURE.js';", "pass"),
        ("resolution", "import './c_FIXTURE.js';", "pass"),
        ("runtime", "import {zz} from './b_FIXTURE.js';", "fail"),
        ("runtime", "null.x;", "fail"),
    ],
)
def test_module_negative_phases(checkout, phase, body, outcome):
    result = run_module_test(
        checkout,
        ("", f"\nnegative:\n  phase: {phase}\n  type: SyntaxError"),
        body + "\n",
        b_FIXTURE="export const b = 2;\n",
        c_FIXTURE="export x;\n",
    )
    assert result.outcome == outcome, result.message


def test_module_async(checkout):
    result = run_module_test(
        checkout,
        (", async", ""),
        "Promise.resolve().then(() => $DONE());\n",
    )
    assert (result.outcome, result.message) == ("pass", "")


def test_top_level_await(checkout):
    result = run_module_test(checkout, ("", ""), "await 1;\n")
    assert (result.outcome, result.message) == ("pass", "")


def run_script_test(checkout, body, **files):
    """The two scenarios of an async script test."""
    from fastenough.js import get_engine
    from fastenough.js.test262 import ApiExecutor

    (checkout / "harness" / "doneprintHandle.js").write_text(
        "function $DONE(e) { print(e ? 'Test262:AsyncTestFailure:' + e "
        ": 'Test262:AsyncTestComplete'); }\n"
    )
    for name, text in files.items():
        (checkout / "test" / "language" / f"{name}.js").write_text(text)
    path = write(checkout, "s.js", "flags: [async]", body)
    return run_test(checkout, path, ApiExecutor(get_engine()))


@pytest.mark.parametrize(
    "specifier",
    [
        "import('./a_FIXTURE.js')",
        "eval('import(\"./a_FIXTURE.js\")')",
        "$262.evalScript('import(\"./a_FIXTURE.js\")')",
        "Function('return import(\"./a_FIXTURE.js\")')()",
    ],
)
def test_import_from_a_script_loads_fixtures(checkout, specifier):
    results = run_script_test(
        checkout,
        f"{specifier}.then(ns => {{ if (ns.x !== 1) throw new Error(); $DONE(); }}, "
        "$DONE);\n",
        a_FIXTURE="export let x = 1;\n",
    )
    assert [r.outcome for r in results] == ["pass", "pass"], results


def test_import_of_a_missing_file_from_a_script_rejects(checkout):
    results = run_script_test(
        checkout,
        "import('./none.js').then($DONE, e => $DONE(e.name === 'TypeError' "
        "? undefined : e));\n",
    )
    assert [r.outcome for r in results] == ["pass", "pass"], results


def test_module_that_fails_after_an_await(checkout):
    result = run_module_test(
        checkout,
        ("", "\nnegative:\n  phase: runtime\n  type: TypeError"),
        "await 1;\nawait Promise.reject(new TypeError());\n",
    )
    assert (result.outcome, result.message) == ("pass", "")
