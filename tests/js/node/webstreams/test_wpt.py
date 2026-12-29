"""The Web Platform Tests of the Streams Standard
(``tests/data/js-node/webstreams``), with the real ``testharness.js``.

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

DATA = Path(__file__).parents[3] / "data" / "js-node" / "webstreams"
EXPECTED_FAILURES = DATA / "expected_failures.txt"

SKIPPED = {
    "streams/readable-streams/garbage-collection.any.js": (
        "needs a way to force garbage collection"
    ),
    "streams/writable-streams/garbage-collection.any.js": (
        "needs a way to force garbage collection"
    ),
    "streams/readable-streams/owning-type-message-port.tentative.any.js": (
        "needs MessageChannel and postMessage"
    ),
}

FILES = sorted(
    path.relative_to(DATA).as_posix() for path in DATA.glob("streams/**/*.any.js")
)

_PRELUDE = """
globalThis.self = globalThis;
globalThis.GLOBAL = { isWindow: () => false, isWorker: () => false,
                      isShadowRealm: () => false };
// WPT reports these itself in a browser; here a test that expects one to go
// unhandled must not end the program.
process.on('unhandledRejection', () => {});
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
    scripts = [DATA / "resources" / "testharness.js"]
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
    if name in SKIPPED:
        pytest.skip(SKIPPED[name])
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
