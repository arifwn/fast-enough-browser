"""``python -m fastenough.js``: the Node-compatible command line of
``js.node`` (ADR 0042), loaded only when it runs.

``--test262`` is handled here, since ``js.node`` may not import the
test262 runner: ``python -m fastenough.js [--engine NAME] --test262 ARGS``.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; the exit status."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--test262" in args:
        index = args.index("--test262")
        before, rest = args[:index], args[index + 1 :]
        engine = "python"
        if before[:1] == ["--engine"] and len(before) == 2:
            engine = before[1]
        elif before:
            print(
                "python -m fastenough.js: only --engine NAME may come before --test262",
                file=sys.stderr,
            )
            return 9
        from fastenough.js.test262 import run

        return run.main(["--engine", engine, *rest])
    from fastenough.js.node.cli import main as node_main

    return node_main(args)


if __name__ == "__main__":
    sys.exit(main())
