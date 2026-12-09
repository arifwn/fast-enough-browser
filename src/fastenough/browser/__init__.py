"""Browser launcher: ``python -m fastenough.browser [URL]`` (or ``feb``).

Parses the command line and asks ``fastenough.ui`` to run the best shell for
this platform. See docs/adr/0008 and docs/adr/0009.
"""

from __future__ import annotations

import argparse

from fastenough import __version__, ui

__all__ = ["main"]


def main(argv: list[str] | None = None) -> int:
    """Run the browser and return its exit status."""
    parser = argparse.ArgumentParser(description="A web browser written in Python.")
    parser.add_argument("url", nargs="?", help="page to open")
    parser.add_argument(
        "--shell",
        choices=list(ui.installed_shells()),
        help="user interface to use (default: the best one for this platform)",
    )
    parser.add_argument(
        "--list-shells",
        action="store_true",
        help="show the shells, in the order they are tried, and whether each "
        "can run here, then exit",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    args = parser.parse_args(argv)

    if args.list_shells:
        results = ui.probe_shells()
        width = max(len(name) for name, _ in results)
        for name, reason in results:
            print(f"{name:<{width}}  {'ok' if reason is None else reason}")
        return 0

    try:
        return ui.launch(args.url, args.shell)
    except ui.ShellUnavailableError as exc:
        parser.exit(2, f"{parser.prog}: error: {exc}\n")
