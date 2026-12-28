"""``python -m fastenough.js``: the command line of ``js.node``, as close to
Node's as it goes (ADR 0042).

Only ``js.api`` is used, so that any engine can run it.
"""

from __future__ import annotations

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
  -e, --eval CODE        run CODE
  -p, --print CODE       run CODE and print its value
  -i, --interactive      always enter the REPL even if stdin is not a terminal
  --engine NAME          the engine (available: {engines})
  -h, --help             show this help
  -v, --version          print the Node version this runtime follows
  --                     end of options; the next argument is the script

js.node runs the program with Node's globals and its event loop, without
I/O yet. An uncaught exception, or a rejection nothing handles, is written
as Node writes it and exits with status 1."""


def _write(stream: Any, text: str) -> None:
    # A JS string may hold lone surrogates, which no encoding takes.
    stream.write(text.encode("utf-8", "replace").decode("utf-8") + "\n")


@dataclass
class Options:
    """The command line, read as Node reads its own."""

    code: str | None = None
    print_value: bool = False
    interactive: bool = False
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
        if name in ("-e", "--eval", "-p", "--print", "--engine", "--input-type"):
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
            elif name == "--input-type":
                if value not in ("module", "commonjs"):
                    raise UsageError('--input-type must be "module" or "commonjs"')
            else:
                options.code = value
                options.print_value = name in ("-p", "--print")
        elif name in ("-i", "--interactive"):
            options.interactive = True
            options.exec_argv.append(arg)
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
        if options.interactive or sys.stdin.isatty():
            from .repl import start_repl

            return start_repl(engine=options.engine, exec_argv=options.exec_argv)
        options.script = "-"
    try:
        if options.code is not None:
            source, url = options.code, "[eval]"
        elif options.script == "-":
            source, url = sys.stdin.read(), "[stdin]"
        else:
            # The loader reads the main file (run_main).
            source, url = "", options.script
    except (OSError, UnicodeError) as error:
        print(f"cannot read the script: {error}", file=sys.stderr)
        return 1
    script = []
    if options.code is None:
        script = [options.script]
        if options.script != "-":
            script = [url]
    runtime = Runtime(
        engine=options.engine,
        argv=[*script, *options.arguments],
        exec_argv=options.exec_argv,
    )
    return _run(runtime, options, source, url)


def _inspect(runtime: Runtime, value: Any) -> str:
    """``value`` as ``-p`` prints it: ``console.log``'s text for one value."""
    if isinstance(value, str):
        return value
    inspect = runtime.require_builtin("internal/util/inspect")
    return runtime.realm.call(inspect.get("inspect"), None, value)


def _run(runtime: Runtime, options: Options, source: str, url: str) -> int:
    """Run the program in ``runtime`` and then its loop; the exit status."""
    loop = runtime.loop
    if options.code is not None or options.script == "-":
        loop.sources[url] = source
    value: Any = js.Undefined
    try:
        try:
            if options.code is None and options.script != "-":
                runtime.run_main(url)
            else:
                value = runtime.run_script(source, url=url)
            if options.print_value:
                loop.drain()
                _write(runtime.stdout, _inspect(runtime, value))
        except js.ThrownError as error:
            loop.uncaught(error.value, error.frames)
        return runtime.run_loop()
    except ProcessExit as exit_:
        return exit_.code
    except KeyboardInterrupt:  # Ctrl+C: Node says nothing
        runtime.stdout.flush()
        return 130
    except js.Terminated:
        print("the script was terminated", file=sys.stderr)
        return 1
    except NotImplementedError as error:
        print(f"not supported yet: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
