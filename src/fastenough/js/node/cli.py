"""``python -m fastenough.js``: the command line of ``js.node``, as close to
Node's as it goes (ADR 0042).

Only ``js.api`` is used, so that any engine can run it. The ``console`` and
``print`` installed here are minimal stand-ins until js-node-runtime writes
Node's ``console`` in ``lib/``.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import fastenough.js.api as js

from .runtime import NODE_VERSION, ProcessExit, Runtime

__all__ = ["main"]

_USAGE = """\
usage: python -m fastenough.js [options] [script.js | -] [arguments]
       python -m fastenough.js --test262 CHECKOUT [PATHS] [runner options]

options:
  -e, --eval CODE    run CODE
  -p, --print CODE   run CODE and print its value
  --engine NAME      the engine (available: {engines})
  -h, --help         show this help
  -v, --version      print the Node version this runtime follows
  --                 end of options; the next argument is the script

console.log and console.error write their arguments joined by spaces, print
writes one argument to a line, and queueMicrotask queues a microtask. These
are minimal stand-ins; js.node will replace them. Microtasks run after the
script; an uncaught error in one, or a rejection nothing handles, exits
with status 1."""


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

    def _plain(self, value: Any, depth: int) -> str:
        """A string as it is, anything else one level further in."""
        return value if isinstance(value, str) else self(value, depth + 1)

    def _object(self, value: Any, depth: int) -> str:
        if value.is_callable:
            name = value.get("name")
            if isinstance(name, str) and name:
                return f"[Function: {name}]"
            return "[Function (anonymous)]"
        kind = self.realm.call(self.tag, value)[8:-1]
        if kind in ("Promise", "Error") and depth > 1:
            return f"[{kind}]"  # one may hold itself
        if kind == "Promise":
            try:
                state = self.realm.promise_state(value)
            except TypeError:
                pass  # only its toStringTag says so
            else:
                if state == "pending":
                    return "Promise { <pending> }"
                mark = "<rejected> " if state == "rejected" else ""
                inner = self(self.realm.promise_result(value), depth + 1)
                return f"Promise {{ {mark}{inner} }}"
        if kind == "Error":
            name, message = value.get("name"), value.get("message")
            return f"{self._plain(name, depth)}: {self._plain(message, depth)}"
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


def _error_text(error: Any, formatter: _Formatter) -> str:
    """An error as Node shows one that nothing handled, without its stack."""
    name, message = error.get("name"), error.get("message")
    head = formatter._plain(name, 0)
    if message != "":
        text = formatter._plain(message, 0)
        head = f"{head}: {text}" if head else text
    extra = [
        f"  {_key(key)}: {formatter(error.get(key), 1)}"
        for key in error.keys()  # noqa: SIM118
    ]
    return "\n".join([f"{head} {{", ",\n".join(extra), "}"]) if extra else head


def _reason_text(reason: Any, formatter: _Formatter) -> str:
    """How Node names a rejection reason that is not an error."""
    if isinstance(reason, js.Symbol):
        return formatter(reason)
    if isinstance(reason, js.BigInt):
        return str(int(reason))
    if not isinstance(reason, js.Object):
        return formatter.realm.call(formatter.to_string, None, reason)
    if reason.is_callable:
        return formatter.realm.call(formatter.to_string, None, reason)
    if reason.get("toString") == formatter.tag:
        constructor = reason.get("constructor")
        if isinstance(constructor, js.Object):
            name = constructor.get("name")
            if isinstance(name, str) and name:
                return f"#<{name}>"
    return formatter.realm.call(formatter.tag, reason)


def _report_rejection(reason: Any, formatter: _Formatter) -> None:
    try:
        if (
            isinstance(reason, js.Object)
            and formatter.realm.call(formatter.tag, reason) == "[object Error]"
        ):
            _write(sys.stderr, _error_text(reason, formatter))
            return
        text = _reason_text(reason, formatter)
    except js.ThrownError:  # a getter or toString of the reason threw
        text = "[object Object]"
    _write(
        sys.stderr,
        "UnhandledPromiseRejection: This error originated either by throwing "
        "inside of an async function without a catch block, or by rejecting a "
        "promise which was not handled with .catch(). The promise rejected "
        f"with the reason \"{text}\". {{\n  code: 'ERR_UNHANDLED_REJECTION'\n}}",
    )


class _Host:
    """What the command line, as a host, keeps of the script's promises."""

    def __init__(self) -> None:
        #: Rejected promises without a handler, in order (the runtime's).
        self.unhandled: dict[Any, None] = {}
        #: The first uncaught throw of a microtask.
        self.failure: js.ThrownError | None = None
        self.agent: Any = None

    def uncaught(self, error: BaseException) -> None:
        """Node stops at the first uncaught throw of a microtask."""
        if isinstance(error, js.ThrownError):
            if self.failure is None:
                self.failure = error
                self.agent.interrupt()
        else:
            logging.getLogger("fastenough.js").error(
                "uncaught exception in a host function", exc_info=error
            )


def _install(realm: Any, formatter: _Formatter, agent: Any) -> None:
    def writer(stream_name: str) -> Any:
        def write(*args: Any) -> None:
            stream = getattr(sys, stream_name)
            _write(stream, " ".join(formatter(a) for a in args))

        return write

    def print_(*args: Any) -> None:
        for argument in args:
            _write(sys.stdout, formatter(argument))

    def queue_microtask(*args: Any) -> None:
        callback = args[0] if args else None
        if not (isinstance(callback, js.Object) and callback.is_callable):
            raise js.TypeError('The "callback" argument must be of type function')
        agent.enqueue_microtask(callback)

    console = realm.evaluate_script("({})")
    console.set("log", realm.host_function(writer("stdout"), "log"))
    console.set("error", realm.host_function(writer("stderr"), "error"))
    realm.global_object.set("console", console)
    realm.global_object.set(
        "queueMicrotask", realm.host_function(queue_microtask, "queueMicrotask", 1)
    )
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


@dataclass
class Options:
    """The command line, read as Node reads its own."""

    code: str | None = None
    print_value: bool = False
    script: str | None = None
    #: ``process.argv`` after the script (or after ``-e CODE``).
    arguments: list[str] = field(default_factory=list)
    #: The options before the script (``process.execArgv``).
    exec_argv: list[str] = field(default_factory=list)
    engine: str = "python"
    action: str = "run"  # "run", "help", "version"


class UsageError(Exception):
    """A command line Node would refuse."""


def parse_arguments(argv: Sequence[str]) -> Options:
    """Read options up to the script; everything after it is the
    program's. Node's exit status for a bad option is 9.
    """
    options = Options()
    index = 0
    argv = list(argv)
    while index < len(argv):
        arg = argv[index]
        if arg == "--":
            index += 1
            break
        if arg == "-" or not arg.startswith("-"):
            break
        name, equals, inline = arg.partition("=")
        if name in ("-e", "--eval", "-p", "--print", "--engine"):
            if equals:
                value = inline
            elif index + 1 < len(argv):
                index += 1
                value = argv[index]
            else:
                raise UsageError(f"{name} requires an argument")
            options.exec_argv += [name, value] if not equals else [arg]
            if name == "--engine":
                options.engine = value
            else:
                options.code = value
                options.print_value = name in ("-p", "--print")
        elif name in ("-h", "--help"):
            options.action = "help"
        elif name in ("-v", "--version"):
            options.action = "version"
        else:
            raise UsageError(f"bad option: {arg}")
        index += 1
    rest = argv[index:]
    if options.code is None and rest:
        options.script, rest = rest[0], rest[1:]
    options.arguments = rest
    return options


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; the exit status."""
    try:
        options = parse_arguments(sys.argv[1:] if argv is None else argv)
    except UsageError as error:
        print(f"python -m fastenough.js: {error}", file=sys.stderr)
        return 9
    if options.action == "help":
        print(_USAGE.format(engines=", ".join(js.available_engines())))
        return 0
    if options.action == "version":
        print(f"v{NODE_VERSION}")
        return 0
    if options.engine not in js.available_engines():
        print(
            f"python -m fastenough.js: no engine named {options.engine!r}",
            file=sys.stderr,
        )
        return 9
    if options.code is None and options.script is None:
        # Node starts its REPL here (js.node's second wave).
        print(
            "python -m fastenough.js: give -e CODE, -p CODE, a script or -",
            file=sys.stderr,
        )
        return 9
    try:
        if options.code is not None:
            source, url = options.code, "[eval]"
        elif options.script == "-":
            source, url = sys.stdin.read(), "[stdin]"
        else:
            url = options.script
            with open(url, encoding="utf-8") as file:
                source = file.read()
    except (OSError, UnicodeError) as error:
        print(f"cannot read the script: {error}", file=sys.stderr)
        return 1
    host = _Host()
    script = [] if options.code is not None else [options.script]
    runtime = Runtime(
        engine=options.engine,
        argv=[*script, *options.arguments],
        exec_argv=options.exec_argv,
    )
    runtime.unhandled = host.unhandled
    host.agent = agent = runtime.agent
    agent.set_error_reporter(host.uncaught)
    realm = runtime.realm
    formatter = _Formatter(realm)
    _install(realm, formatter, agent)
    try:
        if options.code is None and options.script != "-":
            runtime.run_main(url)
            value = js.Undefined
        else:
            value = runtime.run_script(source, url=url)
        try:
            runtime.run_loop()
        except js.Terminated:
            if host.failure is None:
                raise
        if options.print_value:
            _write(sys.stdout, formatter(value))
        if host.failure is not None:
            _report(host.failure, source, url, formatter)
            return 1
        if host.unhandled:
            promise = next(iter(host.unhandled))
            _report_rejection(realm.promise_result(promise), formatter)
            return 1
    except ProcessExit as exit_:
        return exit_.code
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
