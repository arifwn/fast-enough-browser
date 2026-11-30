"""Shared helpers for the html5lib-tests tokenizer runner.

The test module loads this file by path with ``importlib.util``, because pytest
runs with ``--import-mode=importlib`` and ``tests/`` has no ``__init__.py``.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from fastenough.dom.html import (
    Character,
    Comment,
    Doctype,
    EndTag,
    StartTag,
    State,
    Tokenizer,
)

TOKENIZER_DIR = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "html5lib-tests"
    / "tokenizer"
)

# xmlViolation.test has a different top-level key and checks the XML coercion
# rules from "Coercing an HTML DOM into an infoset", which this tokenizer does
# not implement, so it is not part of the runner.
EXCLUDED_FILES = frozenset({"xmlViolation.test"})

STATE_NAMES = {
    "Data state": State.DATA,
    "PLAINTEXT state": State.PLAINTEXT,
    "RCDATA state": State.RCDATA,
    "RAWTEXT state": State.RAWTEXT,
    "Script data state": State.SCRIPT_DATA,
    "CDATA section state": State.CDATA_SECTION,
}

_ESCAPE = re.compile(r"\\u([0-9A-Fa-f]{4})")


@dataclass(frozen=True)
class Case:
    """One tokenizer case, already expanded for one initial state."""

    id: str
    description: str
    input: str
    output: tuple
    errors: tuple
    state: State
    state_name: str
    last_start_tag: str | None = None
    file: str = ""


def discover_cases(root=TOKENIZER_DIR):
    """Return every case under ``root``, ordered by file name and file position."""
    root = Path(root)
    cases = []
    for path in sorted(root.glob("*.test")):
        if path.name in EXCLUDED_FILES:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        cases.extend(_parse_file(data, path.stem, path.name))
    return cases


def _parse_file(data, stem, file):
    cases = []
    for index, raw in enumerate(data["tests"]):
        if raw.get("doubleEscaped"):
            raw = _unescape_case(raw)
        states = raw.get("initialStates", ["Data state"])
        multiple_states = len(states) > 1
        for state_name in states:
            identifier = f"{stem}-{index}"
            if multiple_states:
                identifier += "-" + state_name.replace(" ", "_")
            cases.append(
                Case(
                    id=identifier,
                    description=raw.get("description", ""),
                    input=raw["input"],
                    output=tuple(raw["output"]),
                    errors=tuple(error["code"] for error in raw.get("errors", ())),
                    state=STATE_NAMES[state_name],
                    state_name=state_name,
                    last_start_tag=raw.get("lastStartTag"),
                    file=file,
                )
            )
    return cases


def _unescape_case(case):
    case = dict(case)
    case["input"] = _unescape(case["input"])
    case["output"] = [_unescape_token(token) for token in case["output"]]
    return case


def _unescape(text):
    return _ESCAPE.sub(lambda match: chr(int(match.group(1), 16)), text)


def _unescape_token(token):
    if isinstance(token, str):
        return _unescape(token)
    if isinstance(token, list):
        return [_unescape_token(item) for item in token]
    if isinstance(token, dict):
        return {key: _unescape(value) for key, value in token.items()}
    return token


def run_case(case):
    """Tokenize ``case.input`` and return ``(tokens, error_codes)``."""
    errors = []
    tokenizer = Tokenizer(case.input, on_error=errors.append)
    tokenizer.state = case.state
    tokenizer.last_start_tag = case.last_start_tag
    return list(tokenizer), errors


def to_suite_format(tokens):
    """Convert token objects to the tokenizer suite's list format."""
    result = []
    for token in tokens:
        if isinstance(token, StartTag):
            converted = ["StartTag", token.name, dict(token.attributes)]
            if token.self_closing:
                converted.append(True)
        elif isinstance(token, EndTag):
            converted = ["EndTag", token.name]
        elif isinstance(token, Character):
            converted = ["Character", token.data]
        elif isinstance(token, Comment):
            converted = ["Comment", token.data]
        elif isinstance(token, Doctype):
            converted = [
                "DOCTYPE",
                token.name,
                token.public_id,
                token.system_id,
                not token.force_quirks,
            ]
        else:  # pragma: no cover - a new token type must update the runner
            raise TypeError(f"cannot convert token {token!r}")
        result.append(converted)
    return merge_characters(result)


def merge_characters(tokens):
    """Coalesce adjacent Character tokens, as the suite format requires."""
    merged = []
    for token in tokens:
        if merged and token[0] == "Character" and merged[-1][0] == "Character":
            merged[-1] = ["Character", merged[-1][1] + token[1]]
        else:
            merged.append(token)
    return merged
