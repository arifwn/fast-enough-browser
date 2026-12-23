"""html5lib-tests tree-construction conformance suite.

Every upstream case is a parametrized test with a stable ``<file>-<index>`` id.
Cases in ``expected_failures.txt`` are marked ``xfail(strict=True)``; a case
that starts passing fails the run until its id is removed. Regenerate the file
with ``.venv/bin/python tools/update_html5lib_expected_failures.py``.
"""

import importlib.util
from pathlib import Path

import pytest

pytestmark = [pytest.mark.conformance, pytest.mark.slow]

HERE = Path(__file__).resolve().parent
EXPECTED_FAILURES_PATH = HERE / "expected_failures.txt"


def _load_suite_module():
    path = HERE / "suite.py"
    spec = importlib.util.spec_from_file_location("_fastenough_html5lib_suite", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


suite = _load_suite_module()
CASES = suite.discover_cases()


def _read_expected_failures(path):
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        identifier = line.split("#", 1)[0].strip()
        if identifier:
            ids.add(identifier)
    return ids


EXPECTED_FAILURES = _read_expected_failures(EXPECTED_FAILURES_PATH)


def _case_param(case):
    marks = []
    if case.scripting == "on" and case.file.startswith("scripted/"):
        # These need their scripts run: tests/dom/test_document_write.py.
        marks.append(pytest.mark.skip(reason="the scripts have to run"))
    elif case.id in EXPECTED_FAILURES:
        marks.append(
            pytest.mark.xfail(
                strict=True, reason="known html5lib tree-construction failure"
            )
        )
    return pytest.param(case, id=case.id, marks=marks)


@pytest.mark.parametrize("case", [_case_param(case) for case in CASES])
def test_tree_construction(case):
    actual = suite.parse_and_dump(case)

    assert actual == case.expected


def test_expected_failures_refer_to_existing_cases():
    known = {case.id for case in CASES}

    assert not EXPECTED_FAILURES - known, (
        f"expected_failures.txt lists unknown test ids: "
        f"{sorted(EXPECTED_FAILURES - known)}"
    )
