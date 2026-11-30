"""Browser launcher: ``python -m fastenough.browser [URL]`` (or ``feb``).

Parses the command line, picks the shell for this platform from
``fastenough.ui`` and runs it. See docs/adr/0008-browser-launcher-module.md.
"""

import argparse

from fastenough import __version__, ui

__all__ = ["main"]


def main(argv: list[str] | None = None) -> int:
    """Run the browser and return its exit status."""
    parser = argparse.ArgumentParser(description="A web browser written in Python.")
    parser.add_argument("url", nargs="?", help="page to open")
    parser.add_argument(
        "--shell",
        choices=sorted(ui.SHELLS),
        help="user interface to use (default: the best one for this platform)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    args = parser.parse_args(argv)

    try:
        shell = ui.select_shell(args.shell)
    except ui.ShellUnavailableError as exc:
        parser.exit(2, f"{parser.prog}: error: {exc}\n")
    return shell.run(args.url)
