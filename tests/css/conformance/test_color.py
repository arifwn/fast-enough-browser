"""css-parsing-tests conformance suite for ``<color>`` parsing.

Each upstream (input, expected serialization) pair becomes one parametrized
case, with the same id scheme as ``test_syntax.py``: the file stem plus the
pair index, for example ``color_hsl_4-3``. ``null`` means the input is an
invalid color. Cases are serialized with
:func:`fastenough.css.values.serialize_color`, the CSSOM sRGB serialization.

Only the sRGB files are run: the ``lab``, ``lch``, ``oklab``, ``oklch``,
``hwb``, ``color()`` and CSS Color 5 files are out of scope for step 3b.
"""

import json
from pathlib import Path

import pytest

from fastenough.css import parser, values

pytestmark = pytest.mark.conformance

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE.parent.parent / "data" / "css-parsing-tests"
EXPECTED_FAILURES_PATH = HERE / "color_expected_failures.txt"

FILES = (
    "color_keywords_3",
    "color_hexadecimal_3",
    "color_hsl_3",
    "color_keywords_4",
    "color_hexadecimal_4",
    "color_hsl_4",
)


def _discover_cases():
    cases = []
    for stem in FILES:
        data = json.loads((DATA_DIR / f"{stem}.json").read_text(encoding="utf-8"))
        for index, (input, expected) in enumerate(
            zip(data[::2], data[1::2], strict=True)
        ):
            cases.append((stem, index, input, expected))
    return cases


def _read_expected_failures(path):
    identifiers = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        identifier = line.split("#", 1)[0].strip()
        if identifier:
            identifiers.add(identifier)
    return identifiers


EXPECTED_FAILURES = _read_expected_failures(EXPECTED_FAILURES_PATH)
CASES = _discover_cases()


def _case_param(case):
    stem, index, input, expected = case
    identifier = f"{stem}-{index}"
    marks = []
    if identifier in EXPECTED_FAILURES:
        marks.append(
            pytest.mark.xfail(
                strict=True, reason="known css-parsing-tests disagreement"
            )
        )
    return pytest.param((stem, input, expected), id=identifier, marks=marks)


def _serialize(color):
    return None if color is None else values.serialize_color(color)


@pytest.mark.parametrize("case", [_case_param(case) for case in CASES])
def test_color(case):
    _stem, input, expected = case
    component_values = parser.parse_component_value_list(input)

    assert _serialize(values.parse_color(component_values)) == expected
