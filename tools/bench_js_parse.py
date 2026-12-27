"""Lexing and parsing time of the JavaScript parser over npm's own sources.

Usage: ``python tools/bench_js_parse.py [--sources DIR] [--runs N]``. Lexing
(tokenizing every file in full) and parsing (which lexes too) are timed apart,
per megabyte of source.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser import JSSyntaxError, parse_module, parse_script
from fastenough.js.python.parser.lexer import Lexer

NPM = Path("/home/arif/.asdf/installs/nodejs/26.15.0/lib/node_modules/npm")


def is_module(path: Path) -> bool:
    if path.suffix != ".js":
        return path.suffix == ".mjs"
    for directory in path.parents:
        manifest = directory / "package.json"
        if manifest.is_file():
            return json.loads(manifest.read_text()).get("type") == "module"
    return False


def lex(source: str, module: bool) -> None:
    """All tokens, telling a regular expression from a division by the last one."""
    lexer = Lexer(source, module=module)
    pos = 0
    previous = None
    braces: list[str] = []
    while True:
        token = lexer.lex(pos)
        if token.kind == "eof":
            return
        value = token.value if token.kind == "punct" else None
        if value in ("/", "/=") and (
            previous is None
            or (previous.kind == "punct" and previous.value not in (")", "]", "}"))
            or previous.value in ("return", "typeof", "case")
        ):
            token = lexer.regexp(token.start)
        elif value == "{":
            braces.append("{")
        elif value == "}" and braces and braces.pop() == "`":
            token = lexer.template_part(token.start)
        if token.kind == "template" and not token.tail:
            braces.append("`")
        previous = token
        pos = token.end


def measure(files: list[tuple[str, bool]], function, runs: int) -> float:
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        for source, module in files:
            try:
                function(source, module)
            except JSSyntaxError:
                pass  # the few files that are not what their package says
        best = min(best, time.perf_counter() - start)
    return best


def parse(source: str, module: bool) -> None:
    (parse_module if module else parse_script)(source)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--sources", type=Path, default=NPM)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    paths = sorted(
        p
        for p in args.sources.rglob("*")
        if p.suffix in (".js", ".mjs", ".cjs") and p.is_file()
    )
    files = [
        (to_code_units(p.read_bytes().decode("utf-8", "replace")), is_module(p))
        for p in paths
    ]
    megabytes = sum(len(source) for source, _ in files) / 1e6
    print(f"{len(files)} files, {megabytes:.2f} MB (code units)")
    largest = max(range(len(files)), key=lambda i: len(files[i][0]))
    for label, selected, size in (
        ("all files", files, megabytes),
        (
            f"largest ({paths[largest].name})",
            [files[largest]],
            len(files[largest][0]) / 1e6,
        ),
    ):
        lexing = measure(selected, lex, args.runs)
        parsing = measure(selected, parse, args.runs)
        print(
            f"{label}: {size:.2f} MB, lexing {lexing:.2f} s ({lexing / size:.2f} s/MB), "
            f"parsing {parsing:.2f} s ({parsing / size:.2f} s/MB)"
        )


if __name__ == "__main__":
    main()
