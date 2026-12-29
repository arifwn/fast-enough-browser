"""``node:readline`` against what Node 26.15.0 gives for the programs of
``data/`` (``data/generate.sh``).
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = Path(__file__).parent / "data"


def _run(source: str, *, url: str = "[eval]") -> str:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(cwd=str(DATA), stdout=out, stderr=err, env={})
    runtime.run_script(source, url=url)
    status = runtime.run_loop()
    assert (status, err.getvalue()) == (0, "")
    return out.getvalue()


@pytest.mark.slow
@pytest.mark.parametrize("name", ["basic", "cursor", "keys"])
def test_like_node(name):
    expected = (DATA / f"{name}.txt").read_text("utf-8")
    got = _run((DATA / f"{name}.js").read_text("utf-8"))
    assert got.splitlines() == expected.splitlines()


def test_lines_of_a_large_input_are_not_split_in_js():
    # One 'data' chunk of 10,000 lines, read with for await.
    source = """
    const readline = require('readline');
    const { PassThrough } = require('stream');
    const input = new PassThrough();
    const rl = readline.createInterface({ input });
    (async () => {
      let count = 0;
      let last;
      for await (const line of rl) { count++; last = line; }
      console.log(count, last);
    })();
    input.end(Array.from({ length: 10000 }, (_, i) => `line ${i}`).join('\\n'));
    """
    assert _run(source) == "10000 line 9999\n"


def _render(written: str, columns: int) -> tuple[list[str], int, int]:
    """The screen a terminal would show: the rows, and the cursor. Only what
    readline writes is understood.
    """
    rows: list[list[str]] = [[]]
    row = column = 0

    def line() -> list[str]:
        while len(rows) <= row:
            rows.append([])
        return rows[row]

    for token in re.finditer(r"\x1b\[([0-9;]*)([A-Za-z])|(.)", written, re.DOTALL):
        parameters, command, char = token.groups()
        if command:
            numbers = [int(n) for n in parameters.split(";") if n]
            count = numbers[0] if numbers else 1
            if command == "G":
                column = count - 1
            elif command == "C":
                column += count
            elif command == "D":
                column = max(0, column - count)
            elif command == "A":
                row = max(0, row - count)
            elif command == "B":
                row += count
            elif command == "H":
                row, column = 0, 0
            elif command == "J":
                del line()[column:]
                del rows[row + 1 :]
            else:
                raise AssertionError(f"unexpected CSI {command}")
        elif char == "\r":
            column = 0
        elif char == "\n":
            row += 1
            line()
        else:
            width = 2 if unicodedata.east_asian_width(char) in "WF" else 1
            if column + width > columns:
                row, column = row + 1, 0
            cells = line()
            cells.extend(" " * (column + width - len(cells)))
            cells[column : column + width] = [char] + [""] * (width - 1)
            column += width
    return ["".join(cells).rstrip() for cells in rows], row, column


def _terminal_cases() -> dict:
    return json.loads((DATA / "terminal_cases.json").read_text("utf-8"))


@pytest.mark.slow
@pytest.mark.skipif(
    not hasattr(os, "openpty") or sys.platform == "win32", reason="no pseudo-terminal"
)
@pytest.mark.parametrize("name", list(_terminal_cases()))
def test_terminal_like_node(name, drive):
    case = _terminal_cases()[name]
    expected = json.loads((DATA / "terminal_expected.json").read_text("utf-8"))[name]
    got = drive.run_case([sys.executable, "-m", "fastenough.js"], case)
    assert got["log"] == expected["log"]
    assert (got["status"], got["restored"]) == (0, True)
    columns = case.get("columns", 80)
    rows, row, column = _render(got["screen"], columns)
    node_rows, node_row, node_column = _render(expected["screen"], columns)
    if name == "wide":
        # Node goes up one row too many after Delete here and leaves a stale
        # row above the line: compare from the line on.
        stale = len(node_rows) - len(rows)
        node_rows, node_row = node_rows[stale:], node_row - stale
    assert (rows, row, column) == (node_rows, node_row, node_column)
