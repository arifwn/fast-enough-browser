"""html5lib-tests tokenizer conformance suite.

Every upstream test becomes a parametrized case with a stable id. A test that
runs in several initial states becomes one case per state, with the state name
appended to the id. Tokens and parse-error codes are compared; line and column
numbers are ignored. Cases in ``tokenizer_expected_failures.txt`` are marked
``xfail(strict=True)``.

``xmlViolation.test`` is left out by the loader: it uses a different top-level
key and tests the XML coercion rules, which this tokenizer does not implement.
"""

import importlib.util
from pathlib import Path

import pytest

pytestmark = [pytest.mark.conformance, pytest.mark.slow]

HERE = Path(__file__).resolve().parent
EXPECTED_FAILURES_PATH = HERE / "tokenizer_expected_failures.txt"


def _load_suite_module():
    path = HERE / "tokenizer_suite.py"
    spec = importlib.util.spec_from_file_location(
        "_fastenough_html5lib_tokenizer_suite", path
    )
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
    if case.id in EXPECTED_FAILURES:
        marks.append(
            pytest.mark.xfail(strict=True, reason="known html5lib tokenizer failure")
        )
    return pytest.param(case, id=case.id, marks=marks)


@pytest.mark.parametrize("case", [_case_param(case) for case in CASES])
def test_tokenizer(case):
    tokens, errors = suite.run_case(case)

    assert suite.to_suite_format(tokens) == suite.merge_characters(case.output), (
        case.description
    )
    assert errors == list(case.errors), case.description


def test_case_ids_are_unique():
    identifiers = [case.id for case in CASES]

    assert len(identifiers) == len(set(identifiers)), "duplicate tokenizer case ids"


def test_expected_failures_refer_to_existing_cases():
    known = {case.id for case in CASES}

    assert not EXPECTED_FAILURES - known, (
        f"tokenizer_expected_failures.txt lists unknown test ids: "
        f"{sorted(EXPECTED_FAILURES - known)}"
    )
