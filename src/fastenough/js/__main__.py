"""``python -m fastenough.js``: run a script.

Only ``js.api`` is used, so that any engine can run it. The ``console`` and
``print`` installed here are minimal; ``js.node`` will replace them.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastenough import js

__all__ = ["main"]

_HELP = """\
console.log and console.error write their arguments joined by spaces, print
writes one argument to a line. These are minimal stand-ins; js.node will
replace them."""


class _Formatter:
    """Values as text, close to Node's ``util.inspect`` for primitives, plain
    objects and arrays, one level deep.
    """

    def __init__(self, realm: Any) -> None:
        self.realm = realm
        # Taken before the script runs, so that it cannot replace them.
        self.to_string = realm.evaluate_script("(value) => '' + value")
        self.tag = realm.evaluate_script("Object.prototype.toString")

    def __call__(self, value: Any, depth: int = 0) -> str:
        if isinstance(value, str):
            return value if depth == 0 else _quote(value)
        if isinstance(value, js.BigInt):
            return f"{int(value)}n"
        if isinstance(value, float):
            if value == 0 and str(value).startswith("-"):
                return "-0"
            return self.realm.call(self.to_string, None, value)
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is js.Undefined:
            return "undefined"
        if value is js.Null:
            return "null"
        if isinstance(value, js.Symbol):
            return f"Symbol({value.description or ''})"
        return self._object(value, depth)

    def _object(self, value: Any, depth: int) -> str:
        if value.is_callable:
            name = value.get("name")
            if isinstance(name, str) and name:
                return f"[Function: {name}]"
            return "[Function (anonymous)]"
        kind = self.realm.call(self.tag, value)[8:-1]
        if kind == "Error":
            name, message = value.get("name"), value.get("message")
            return f"{self(name, 1).strip(chr(39))}: {self(message)}"
        array = kind == "Array"
        if depth > 1:
            return "[Array]" if array else "[Object]"
        if array:
            items = [
                self(value.get(str(i)), depth + 1)
                if value.has(str(i))
                else "<1 empty item>"
                for i in range(min(int(value.get("length")), 100))
            ]
            if value.get("length") > 100:
                items.append("... more items")
            return f"[ {', '.join(items)} ]" if items else "[]"
        entries = [
            f"{_key(key)}: {self(value.get(key), depth + 1)}"
            for key in value.keys()  # noqa: SIM118
        ]
        return f"{{ {', '.join(entries)} }}" if entries else "{}"


def _quote(text: str) -> str:
    quote = "'" if "'" not in text or '"' in text else '"'
    escaped = text.replace("\\", "\\\\").replace("\n", "\\n")
    return f"{quote}{escaped.replace(quote, chr(92) + quote)}{quote}"


def _key(key: str) -> str:
    plain = key.isascii() and key.replace("$", "_").isidentifier()
    return key if plain else _quote(key)


def _write(stream: Any, text: str) -> None:
    # A JS string may hold lone surrogates, which no encoding takes.
    stream.write(text.encode("utf-8", "replace").decode("utf-8") + "\n")


def _install(realm: Any, formatter: _Formatter) -> None:
    def writer(stream_name: str) -> Any:
        def write(*args: Any) -> None:
            stream = getattr(sys, stream_name)
            _write(stream, " ".join(formatter(a) for a in args))

        return write

    def print_(*args: Any) -> None:
        for argument in args:
            _write(sys.stdout, formatter(argument))

    console = realm.evaluate_script("({})")
    console.set("log", realm.host_function(writer("stdout"), "log"))
    console.set("error", realm.host_function(writer("stderr"), "error"))
    realm.global_object.set("console", console)
    realm.global_object.set("print", realm.host_function(print_, "print", 1))


def _report(
    error: js.ThrownError, source: str, url: str, formatter: _Formatter
) -> None:
    frames = error.frames
    if error.name == "SyntaxError" and frames and frames[0].url == url:
        line, column = frames[0].line, frames[0].column
        lines = source.splitlines()
        if line and column and line <= len(lines):
            _write(sys.stderr, f"{url}:{line}")
            _write(sys.stderr, lines[line - 1])
            _write(sys.stderr, " " * (column - 1) + "^")
    if error.name is None:
        _write(sys.stderr, f"Uncaught {formatter(error.value, 1)}")
    else:
        _write(sys.stderr, f"Uncaught {error}")
    for frame in frames:
        place = f"{frame.url or '<anonymous>'}:{frame.line}:{frame.column}"
        name = frame.function_name
        _write(sys.stderr, f"    at {name} ({place})" if name else f"    at {place}")


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m fastenough.js",
        description="Run JavaScript.",
        epilog=_HELP,
    )
    what = parser.add_mutually_exclusive_group()
    what.add_argument("-e", dest="code", metavar="CODE", help="run CODE")
    what.add_argument(
        "-p", dest="expression", metavar="CODE", help="run CODE and print its value"
    )
    what.add_argument("file", nargs="?", help="a script, or - for standard input")
    what.add_argument(
        "--test262",
        nargs=argparse.REMAINDER,
        metavar="DIR [PATH ...]",
        help="run test262; the arguments go to the test262 runner",
    )
    parser.add_argument(
        "--engine",
        default="python",
        help=f"the engine (available: {', '.join(js.available_engines())})",
    )
    options = parser.parse_args(argv)
    if (
        options.code is None
        and options.expression is None
        and options.file is None
        and options.test262 is None
    ):
        parser.error("give -e CODE, -p CODE, FILE, - or --test262 DIR")
    if options.engine not in js.available_engines():
        parser.error(f"no engine named {options.engine!r}")
    return options


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; the exit status."""
    options = _arguments(argv)
    if options.test262 is not None:
        from fastenough.js.test262 import run

        return run.main(["--engine", options.engine, *options.test262])
    try:
        if options.code is not None:
            source, url = options.code, "[eval]"
        elif options.expression is not None:
            source, url = options.expression, "[eval]"
        elif options.file == "-":
            source, url = sys.stdin.read(), "[stdin]"
        else:
            source, url = Path(options.file).read_text(encoding="utf-8"), options.file
    except (OSError, UnicodeError) as error:
        print(f"cannot read the script: {error}", file=sys.stderr)
        return 1
    realm = js.get_engine(options.engine).create_agent().create_realm()
    formatter = _Formatter(realm)
    _install(realm, formatter)
    try:
        value = realm.evaluate_script(source, url=url)
        if options.expression is not None:
            _write(sys.stdout, formatter(value))
    except js.ThrownError as error:
        _report(error, source, url, formatter)
        return 1
    except js.Terminated:
        print("the script was terminated", file=sys.stderr)
        return 1
    except NotImplementedError as error:
        print(f"not supported yet: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
