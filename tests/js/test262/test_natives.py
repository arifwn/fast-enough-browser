"""The ``buildString`` that the test262 runner does itself (``natives.py``)."""

import subprocess
import sys

import pytest

from fastenough.js import get_engine
from fastenough.js.test262 import ApiExecutor, natives, run_test
from fastenough.js.test262.run import main

# ``buildString`` of test262's harness/regExpUtils.js, as shipped, and the
# helpers after it. Copyright (C) 2017 Mathias Bynens. All rights reserved.
# This code is governed by the BSD license found in test262's LICENSE file.
BUILD_STRING = """\
function buildString(args) {
  // Use member expressions rather than destructuring `args` for improved
  // compatibility with engines that only implement assignment patterns
  // partially or not at all.
  const loneCodePoints = args.loneCodePoints;
  const ranges = args.ranges;
  const CHUNK_SIZE = 10000;
  let result = String.fromCodePoint.apply(null, loneCodePoints);
  for (let i = 0; i < ranges.length; i++) {
    let range = ranges[i];
    let start = range[0];
    let end = range[1];
    let codePoints = [];
    for (let length = 0, codePoint = start; codePoint <= end; codePoint++) {
      codePoints[length++] = codePoint;
      if (length === CHUNK_SIZE) {
        result += String.fromCodePoint.apply(null, codePoints);
        codePoints.length = length = 0;
      }
    }
    result += String.fromCodePoint.apply(null, codePoints);
  }
  return result;
}
"""

HELPERS = r"""
function printCodePoint(codePoint) {
  const hex = codePoint
    .toString(16)
    .toUpperCase()
    .padStart(6, "0");
  return `U+${hex}`;
}

function printStringCodePoints(string) {
  const buf = [];
  for (let symbol of string) {
    let formatted = printCodePoint(symbol.codePointAt(0));
    buf.push(formatted);
  }
  return buf.join(' ');
}

function testPropertyEscapes(regExp, string, expression) {
  if (!regExp.test(string)) {
    for (let symbol of string) {
      let formatted = printCodePoint(symbol.codePointAt(0));
      assert(
        regExp.test(symbol),
        `\`${ expression }\` should match ${ formatted } (\`${ symbol }\`)`
      );
    }
  }
}

function testPropertyOfStrings(args) {
  // Use member expressions rather than destructuring `args` for improved
  // compatibility with engines that only implement assignment patterns
  // partially or not at all.
  const regExp = args.regExp;
  const expression = args.expression;
  const matchStrings = args.matchStrings;
  const nonMatchStrings = args.nonMatchStrings;
  const allStrings = matchStrings.join('');
  if (!regExp.test(allStrings)) {
    for (let string of matchStrings) {
      assert(
        regExp.test(string),
        `\`${ expression }\` should match ${ string } (${ printStringCodePoints(string) })`
      );
    }
  }

  if (!nonMatchStrings) return;

  const allNonMatchStrings = nonMatchStrings.join('');
  if (regExp.test(allNonMatchStrings)) {
    for (let string of nonMatchStrings) {
      assert(
        !regExp.test(string),
        `\`${ expression }\` should not match ${ string } (${ printStringCodePoints(string) })`
      );
    }
  }
}

// The exact same logic can be used to test extended character classes
// as enabled through the RegExp `v` flag. This is useful to test not
// just standalone properties of strings, but also string literals, and
// set operations.
const testExtendedCharacterClass = testPropertyOfStrings;

// Returns a function that validates a RegExp match result.
//
// Example:
//
//    var validate = matchValidator(['b'], 1, 'abc');
//    validate(/b/.exec('abc'));
//
function matchValidator(expectedEntries, expectedIndex, expectedInput) {
  return function(match) {
    assert.compareArray(match, expectedEntries, 'Match entries');
    assert.sameValue(match.index, expectedIndex, 'Match index');
    assert.sameValue(match.input, expectedInput, 'Match input');
  }
}
"""

#: The original under another name, to compare with what replaced it.
ORIGINAL = BUILD_STRING.replace("function buildString(", "function original(")

ASSERT = """
function assert(value, message) { if (!value) throw new Error(message); }
assert.sameValue = (a, b, m) => assert(a === b, m);
assert.compareArray = (a, b, m) => assert(String(a) === String(b), m);
"""


def checkout_with(tmp_path, utils=BUILD_STRING + HELPERS):
    harness = tmp_path / "harness"
    harness.mkdir()
    (harness / "assert.js").write_text(ASSERT)
    (harness / "sta.js").write_text("")
    (harness / "regExpUtils.js").write_text(utils)
    (tmp_path / "test" / "built-ins").mkdir(parents=True)
    return tmp_path


def run(root, body, **options):
    path = "test/built-ins/a.js"
    header = "/*---\nflags: [noStrict]\nincludes: [regExpUtils.js]\n---*/\n"
    (root / path).write_text(header + body)
    executor = ApiExecutor(get_engine(), **options)
    (result,) = run_test(root, path, executor)
    return result


#: A check that the global is the host function (or is not).
IS_NATIVE = "String(buildString).includes('[native code]')"

EQUALITY = [
    ("[]", "[]"),
    ("[0, 65, 0xD800, 0xDFFF, 0xFFFF, 0x10000, 0x10FFFF]", "[]"),
    ("[]", "[[0xD7F0, 0xE010]]"),
    ("[]", "[[0xFFF0, 0x10010]]"),
    ("[]", "[[0, 25000]]"),
    ("[1]", "[[0x10000, 0x12800], [0x10FFF0, 0x10FFFF]]"),
    # a high surrogate and then a low one, from different items
    ("[0xD800]", "[[0xDC00, 0xDC00]]"),
    ("[0xDBFF, 0xDFFF]", "[]"),
    ("[]", "[[0xD800, 0xD800], [0xDC00, 0xDC01]]"),
    ("[0xDC00, 0xD800]", "[]"),
    ("[]", "[[5, 4], [7, 7]]"),
]


def test_the_copied_source_is_the_known_one():
    assert natives.is_known_build_string(BUILD_STRING + HELPERS)
    assert natives.is_known_build_string((BUILD_STRING).replace("\n", "\r\n"))
    assert not natives.is_known_build_string(BUILD_STRING.replace("10000", "1000"))
    assert not natives.is_known_build_string(BUILD_STRING + BUILD_STRING)


@pytest.mark.parametrize(("lone", "ranges"), EQUALITY)
def test_same_results_as_the_original(tmp_path, lone, ranges):
    body = (
        ORIGINAL
        + f"assert({IS_NATIVE}, 'not replaced');\n"
        + f"const args = {{loneCodePoints: {lone}, ranges: {ranges}}};\n"
        + "const got = buildString(args), want = original(args);\n"
        + "assert(got.length === want.length, 'length ' + got.length);\n"
        + "assert(got === want, 'content');\n"
    )
    result = run(checkout_with(tmp_path), body, steps=None)
    assert (result.outcome, result.message) == ("pass", "")


def test_surrogates_from_two_items_make_one_pair(tmp_path):
    body = (
        "const s = buildString({loneCodePoints: [0xD800], "
        "ranges: [[0xDC00, 0xDC00]]});\n"
        "assert(s.length === 2 && s.codePointAt(0) === 0x10000, 'pair');\n"
    )
    assert run(checkout_with(tmp_path), body).outcome == "pass"


@pytest.mark.parametrize(
    "args",
    [
        "{loneCodePoints: [0x110000], ranges: []}",
        "{loneCodePoints: [], ranges: [[0, 0x110000]]}",
        "{loneCodePoints: [], ranges: [[0.5, 2]]}",
        "{loneCodePoints: {length: 1e9}, ranges: []}",
        "{loneCodePoints: [], ranges: Array(5).fill([0, 0x10FFFF])}",
    ],
)
def test_bad_and_oversized_arguments(tmp_path, args):
    body = (
        f"try {{ buildString({args}); }} catch (e) {{ "
        "assert(e instanceof RangeError, e); return_ = 1; }\n"
        "assert(typeof return_ === 'number', 'nothing thrown');\n"
    )
    assert run(checkout_with(tmp_path), "var return_;\n" + body).outcome == "pass"


def test_the_other_helpers_work(tmp_path):
    body = (
        "const s = buildString({loneCodePoints: [], ranges: [[0x61, 0x63]]});\n"
        "testPropertyEscapes(/^[a-c]+$/u, s, 'x');\n"
        "testPropertyOfStrings({regExp: /a/, expression: 'a', "
        "matchStrings: ['a'], nonMatchStrings: ['b']});\n"
        "matchValidator(['b'], 1, 'abc')(/b/.exec('abc'));\n"
        "assert(printCodePoint(0x61) === 'U+000061');\n"
        "let caught;\n"
        "try { testPropertyEscapes(/^a+$/u, s, 'x'); } catch (e) { caught = e; }\n"
        "assert(caught && caught.message.includes('U+000062'), caught);\n"
    )
    result = run(checkout_with(tmp_path), body)
    assert (result.outcome, result.message) == ("pass", "")


def test_original_harness(tmp_path):
    result = run(
        checkout_with(tmp_path),
        f"assert(!{IS_NATIVE}, 'replaced');\n",
        original_harness=True,
    )
    assert (result.outcome, result.message) == ("pass", "")


def test_an_unknown_build_string_is_left_alone(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(natives, "_warned", False)
    changed = BUILD_STRING.replace("10000", "1000") + HELPERS
    root = checkout_with(tmp_path, changed)
    body = f"assert(!{IS_NATIVE}, 'replaced');\n"
    assert run(root, body).outcome == "pass"
    assert run(root, body).outcome == "pass"
    assert capsys.readouterr().err.count("does not know") == 1


@pytest.mark.parametrize(
    ("option", "replaced"), [([], True), (["--original-harness"], False)]
)
def test_command_line_reaches_the_workers(tmp_path, option, replaced):
    root = checkout_with(tmp_path)
    negation = "" if replaced else "!"
    for name in ("a", "b"):
        (root / "test" / "built-ins" / f"{name}.js").write_text(
            "/*---\nincludes: [regExpUtils.js]\n---*/\n"
            f"assert({negation}{IS_NATIVE}, 'wrong helper');\n"
        )
    arguments = [str(root), "test/built-ins", "-j", "2", "--expected"]
    assert main([*arguments, str(root / "expected.txt"), *option]) == 0


def test_command_line_warns_once_about_an_unknown_one(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(natives, "_warned", False)
    root = checkout_with(tmp_path, BUILD_STRING.replace("10000", "1000"))
    for name in ("a", "b"):
        (root / "test" / "built-ins" / f"{name}.js").write_text(
            "/*---\nincludes: [regExpUtils.js]\n---*/\n"
        )
    arguments = [str(root), "test/built-ins", "-j", "2", "--expected"]
    assert main([*arguments, str(root / "expected.txt")]) == 0
    assert capsys.readouterr().err.count("does not know") == 1


@pytest.mark.skipif(sys.platform != "linux", reason="Linux's /proc")
def test_pool_workers_are_first_for_the_oom_killer(tmp_path):
    root = checkout_with(tmp_path)
    code = (
        "from fastenough.js.test262.run import _offer_to_the_oom_killer\n"
        "_offer_to_the_oom_killer()\n"
        "print(open('/proc/self/oom_score_adj').read())\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
    )
    assert out.stdout.strip() == "1000"


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS")
def test_a_run_in_this_process_gives_the_memory_limit_back(tmp_path):
    import resource

    root = checkout_with(tmp_path)
    (root / "test" / "built-ins" / "a.js").write_text("1;\n")
    before = resource.getrlimit(resource.RLIMIT_AS)
    arguments = [str(root), "test/built-ins", "--expected", str(root / "none.txt")]
    assert main([*arguments, "--tz", "host"]) == 0
    assert resource.getrlimit(resource.RLIMIT_AS) == before


def test_a_memory_error_outside_the_engine_fails_the_test(tmp_path, monkeypatch):
    from fastenough.js.test262 import run as runner

    def out_of_memory(*args):
        raise MemoryError

    root = checkout_with(tmp_path)
    (root / "test" / "built-ins" / "a.js").write_text("1;\n")
    monkeypatch.setattr(runner, "run_test", out_of_memory)
    results, _ = runner._run_chunk(
        str(root), ["test/built-ins/a.js"], "python", None, 10.0
    )
    assert {(r.outcome, r.message) for r in results} == {("fail", "out of memory")}


def test_long_ranges_are_made_in_pieces(tmp_path):
    body = (
        "const s = buildString({loneCodePoints: [], "
        "ranges: [[0x41, 0x41], [0x10000, 0x30000]]});\n"
        "assert(s.length === 1 + 2 * 0x20001, s.length);\n"
        "assert(s.codePointAt(s.length - 2) === 0x30000, 'last');\n"
    )
    assert run(checkout_with(tmp_path), body).outcome == "pass"
