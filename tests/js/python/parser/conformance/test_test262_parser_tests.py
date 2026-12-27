"""test262-parser-tests conformance suite.

``pass/`` files must parse to the same ESTree (positions and ``raw`` left out)
as their ``pass-explicit/`` twins; ``fail/`` and ``early/`` files must raise
``JSSyntaxError``. Names ending in ``.module.js`` are modules. Cases in
``expected_failures.txt`` are ``xfail(strict=True)``; see
``tests/data/test262-parser-tests/SOURCE`` for the upstream commit.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser import JSSyntaxError, parse_module, parse_script

pytestmark = pytest.mark.conformance

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[3] / "data" / "test262-parser-tests"


def _read_expected_failures(path):
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        identifier = line.split("#", 1)[0].strip()
        if identifier:
            ids.add(identifier)
    return ids


EXPECTED_FAILURES = _read_expected_failures(HERE / "expected_failures.txt")


def _cases(*directories):
    params = []
    for directory in directories:
        for path in sorted((DATA / directory).glob("*.js")):
            identifier = f"{directory}/{path.name}"
            marks = []
            if identifier in EXPECTED_FAILURES:
                # A known "pass" case differs from its twin; it must still parse.
                raises = AssertionError if directory == "pass" else None
                marks.append(
                    pytest.mark.xfail(
                        strict=True, raises=raises, reason="known failure"
                    )
                )
            params.append(pytest.param(path, id=identifier, marks=marks))
    return params


def _parse(path):
    # Read bytes: read_text() would turn CR and CRLF into LF.
    source = to_code_units(path.read_bytes().decode("utf-8"))
    parse = parse_module if path.name.endswith(".module.js") else parse_script
    return parse(source)


def _key_name(prop):
    """The property name a non-computed key stands for.

    The twins were written by a code generator that may turn ``'a': 1`` into
    ``a: 1``; both name the property ``a``.
    """
    key = prop["key"]
    if prop["computed"] or key["type"] == "PrivateIdentifier":
        return key
    if key["type"] == "Identifier":
        return key["name"]
    value = key["value"]
    if isinstance(value, float):
        if value == float("inf"):
            return "Infinity"
        return str(int(value)) if value.is_integer() else repr(value)
    return value


def _expressions(node):
    """``(a, b), c`` as ``a, b, c``: the twins add grouping parentheses."""
    if node["type"] != "SequenceExpression":
        return [node]
    return [e for child in node["expressions"] for e in _expressions(child)]


def _shape(value):
    """An ESTree dict without positions, ``raw`` and grouping."""
    if isinstance(value, dict):
        if value.get("type") == "SequenceExpression":
            value = dict(value, expressions=_expressions(value))
        elif value.get("type") in ("Property", "MethodDefinition"):
            value = dict(value, key=_key_name(value))
        return {k: _shape(v) for k, v in value.items() if k != "raw"}
    if isinstance(value, list):
        return [_shape(item) for item in value]
    return value


@pytest.mark.parametrize("path", _cases("pass"))
def test_pass(path):
    explicit = DATA / "pass-explicit" / path.name

    actual = _shape(_parse(path).to_dict(positions=False))

    assert actual == _shape(_parse(explicit).to_dict(positions=False))


@pytest.mark.parametrize("path", _cases("fail", "early"))
def test_fail(path):
    with pytest.raises(JSSyntaxError):
        _parse(path)


def test_expected_failures_refer_to_existing_cases():
    known = {
        f"{d}/{p.name}"
        for d in ("pass", "fail", "early")
        for p in (DATA / d).glob("*.js")
    }

    assert not EXPECTED_FAILURES - known
