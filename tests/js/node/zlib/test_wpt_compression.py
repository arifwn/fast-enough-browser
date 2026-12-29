"""The Web Platform Tests of the Compression Standard
(``tests/data/js-node/compression``), with the real ``testharness.js``.

Each file runs in a ``Runtime`` of its own. Every subtest that does not pass
must be listed in ``expected_failures.txt`` beside the data, and every
listed one must fail.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

pytestmark = pytest.mark.slow

JS_DATA = Path(__file__).parents[3] / "data" / "js-node"
DATA = JS_DATA / "compression"
HARNESS = JS_DATA / "webstreams" / "resources" / "testharness.js"
EXPECTED_FAILURES = DATA / "expected_failures.txt"

# Passes, but takes over 8 minutes here: it inflates in JS, with pako.
SKIPPED = {"compression-large-flush-output.any.js"}

FILES = sorted(path.name for path in DATA.glob("*.any.js") if path.name not in SKIPPED)

_PRELUDE = """
globalThis.self = globalThis;
globalThis.GLOBAL = { isWindow: () => false, isWorker: () => false,
                      isShadowRealm: () => false };
// WPT reports these itself in a browser; here a test that expects one to go
// unhandled must not end the program.
process.on('unhandledRejection', () => {});
// The harness files are classic scripts, not CommonJS modules.
delete globalThis.module;
delete globalThis.exports;
delete globalThis.require;
// Two files fetch media files of WPT, which are not kept here; any bytes that
// compress do.
globalThis.fetch = async (url) => {
  const text = url.endsWith('.vtt')
    ? 'WEBVTT\\n\\n00:00.000 --> 00:01.000\\nfoo\\n'.repeat(4)
    : 'frame 0123456789 '.repeat(500);
  const bytes = new TextEncoder().encode(text);
  return {
    bytes: async () => bytes.slice(),
    arrayBuffer: async () => bytes.slice().buffer,
  };
};
"""

_REPORT = """
add_completion_callback((tests, status) => {
  globalThis.__results = JSON.stringify({
    harness: status.status === 0 ? null : String(status.message),
    tests: tests.map((t) => [t.name, t.status, String(t.message)]),
  });
});
"""

_STATUS = ["PASS", "FAIL", "TIMEOUT", "NOTRUN", "PRECONDITION_FAILED"]


def _expected_failures() -> dict[str, set[str]]:
    expected: dict[str, set[str]] = {}
    for line in EXPECTED_FAILURES.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, subtest = line.partition(": ")
        expected.setdefault(name, set()).add(subtest)
    return expected


def _scripts(name: str) -> list[Path]:
    path = DATA / name
    wanted = re.findall(
        r"^// META: script=(\S+)", path.read_text("utf-8"), re.MULTILINE
    )
    return [
        (DATA / script[1:]) if script.startswith("/") else (path.parent / script)
        for script in wanted
    ]


def run_file(name: str) -> dict:
    out, err = io.StringIO(), io.StringIO()
    rt = Runtime(cwd=str(DATA), stdout=out, stderr=err, env={})
    rt.run_script(_PRELUDE, url="[eval]")
    scripts = [HARNESS]
    for script in [*scripts, None, *_scripts(name), DATA / name]:
        if script is None:
            rt.realm.evaluate_script(_REPORT)
            continue
        rt.realm.evaluate_script(script.read_text("utf-8"), url=str(script))
    status = rt.run_loop()
    assert status == 0, err.getvalue()
    results = rt.realm.evaluate_script("globalThis.__results")
    if not isinstance(results, str):
        # Something never settled: nothing is left to run, so time is up.
        rt.realm.evaluate_script("timeout()")
        rt.run_loop()
        results = rt.realm.evaluate_script("globalThis.__results")
    assert isinstance(results, str), f"no results; stderr: {err.getvalue()}"
    return json.loads(results)


def _subtest_name(name: str) -> str:
    return name.encode("unicode_escape").decode("ascii")


@pytest.mark.parametrize("name", FILES)
def test_wpt_file(name):
    results = run_file(name)
    assert results["harness"] is None
    failed = {
        _subtest_name(subtest): f"{_STATUS[status]}: {message}"
        for subtest, status, message in results["tests"]
        if status != 0
    }
    expected = _expected_failures().get(name, set())
    unexpected = {key: value for key, value in failed.items() if key not in expected}
    assert not unexpected, json.dumps(unexpected, indent=1)
    assert not expected - failed.keys(), "listed as failing, but did not fail"
