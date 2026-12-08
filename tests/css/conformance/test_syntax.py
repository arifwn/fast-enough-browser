"""css-parsing-tests conformance suite for the CSS syntax tokenizer and parser.

Every upstream (input, expected) pair becomes one parametrized case with a
stable id: the file stem plus the pair index, for example ``stylesheet-3``.
Cases listed in ``expected_failures.txt`` are marked ``xfail(strict=True)``;
each group in that file names the spec difference or deferred feature behind
it.

Only the files that test CSS Syntax Level 3 are run. ``An+B.json`` belongs to
the selector engine and ``color_*.json`` to the cascade (roadmap step 3).
``stylesheet_bytes.json`` is decoded via
:func:`fastenough.css.stylesheet._decode_stylesheet_bytes` and parsed with
:func:`fastenough.css.parser.parse_stylesheet`.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from fastenough.css import parser
from fastenough.css.stylesheet import _decode_stylesheet_bytes

pytestmark = pytest.mark.conformance

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE.parent.parent / "data" / "css-parsing-tests"
EXPECTED_FAILURES_PATH = HERE / "expected_failures.txt"

# Suite file stem -> entry point. The byte stream file is handled separately.
ENTRY_POINTS = {
    "component_value_list": parser.parse_component_value_list,
    "one_component_value": parser.parse_component_value,
    "declaration_list": parser.parse_declaration_list,
    "one_declaration": parser.parse_declaration,
    "blocks_contents": parser.parse_block_contents,
    "rule_list": parser.parse_rule_list,
    "one_rule": parser.parse_rule,
    "stylesheet": parser.parse_stylesheet,
    "stylesheet_bytes": None,
}


def _load_to_json():
    path = HERE / "to_json.py"
    spec = importlib.util.spec_from_file_location("_fastenough_css_to_json", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.to_json


to_json = _load_to_json()


def _discover_cases():
    cases = []
    for stem in ENTRY_POINTS:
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
    return pytest.param(
        (stem, index, input, expected),
        id=identifier,
        marks=marks,
    )


@pytest.mark.parametrize("case", [_case_param(case) for case in CASES])
def test_syntax(case):
    stem, _index, input, expected = case
    entry_point = ENTRY_POINTS[stem]
    if stem == "stylesheet_bytes":
        raw = input["css_bytes"].encode("latin-1")
        text, enc = _decode_stylesheet_bytes(
            raw,
            protocol_encoding=input.get("protocol_encoding"),
            environment_encoding=input.get("environment_encoding"),
        )
        actual = [to_json(parser.parse_stylesheet(text)), enc.lower()]
        assert actual == expected
        return

    actual = to_json(entry_point(input))

    assert actual == expected
