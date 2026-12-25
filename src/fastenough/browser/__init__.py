"""Browser launcher: ``python -m fastenough.browser [URL]`` (or ``fastenough`` and ``fbrowse``).

Parses the command line and asks ``fastenough.ui`` to run the best shell for
this platform. See docs/adr/0008 and docs/adr/0009.
"""

from __future__ import annotations

import argparse
import os

from fastenough import __version__, ui

__all__ = ["main"]


def _positive(text: str) -> int:
    value = int(text)
    if not 0 < value <= 100_000:
        raise argparse.ArgumentTypeError(f"{text} is not between 1 and 100000")
    return value


_SCHEMES = ("light", "dark", "terminal")
_SCHEME_VARIABLE = "FASTENOUGH_COLOR_SCHEME"


def main(argv: list[str] | None = None) -> int:
    """Run the browser and return its exit status."""
    parser = argparse.ArgumentParser(
        description="A web browser written in Python.",
        epilog="In the terminal shell: g edits the address, Tab moves between links, "
        "Enter follows, Backspace goes back, / finds, q quits; press ? or F1 for "
        "all the keys.",
    )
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
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--dump",
        action="store_true",
        help="print the page as text and exit (URL may be a file or -)",
    )
    output.add_argument(
        "--screenshot",
        metavar="FILE",
        help="write the page to a PNG file and exit",
    )
    parser.add_argument("--columns", type=_positive, help="--dump: width in columns")
    parser.add_argument(
        "--color",
        choices=("truecolor", "256", "16", "none"),
        help="--dump: color depth (default: what the terminal can, none in a pipe)",
    )
    parser.add_argument(
        "--images",
        choices=(
            "halfblocks",
            "quadrants",
            "sextants",
            "braille",
            "ascii",
            "alt",
            "none",
        ),
        help="--dump and the terminal browser: how to draw images in text "
        "(default: real images where the terminal shows them, else halfblocks; "
        "alt without color)",
    )
    parser.add_argument(
        "--pixels",
        action="store_true",
        help="terminal browser: start in pixel mode, where the terminal shows images",
    )
    parser.add_argument(
        "--color-scheme",
        choices=_SCHEMES,
        help="the color scheme pages are asked for; terminal: dark when the "
        f"terminal's background is (default: ${_SCHEME_VARIABLE}, else light)",
    )
    parser.add_argument(
        "--colors",
        choices=("page", "terminal"),
        help="text mode: draw with the page's colours (default) or keep the "
        "terminal's background and fix the contrast",
    )
    parser.add_argument(
        "--width", type=_positive, help="--screenshot: CSS pixels (default 1024)"
    )
    parser.add_argument(
        "--height", type=_positive, help="--screenshot: CSS pixels (default 768)"
    )
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="--screenshot: the whole page (at most 16384 pixels tall)",
    )
    parser.add_argument(
        "--fonts",
        choices=("system", "bitmap"),
        help="--screenshot and the terminal browser's pixel mode: the installed "
        "fonts (default) or the built-in bitmap font",
    )
    parser.add_argument(
        "--no-sandbox",
        action="store_true",
        help="render pages in this process, unprotected",
    )
    args = parser.parse_args(argv)

    if args.colors is not None and args.screenshot is not None:
        parser.error("--colors is for text mode, not --screenshot")
    if args.color_scheme is None and not args.list_shells:
        value = os.environ.get(_SCHEME_VARIABLE) or "light"
        if value not in _SCHEMES:
            parser.error(
                f"{_SCHEME_VARIABLE} must be one of {', '.join(_SCHEMES)}, "
                f"not {value!r}"
            )
        args.color_scheme = value
    headless = args.dump or args.screenshot is not None
    for flags, wanted, applies in (
        (("columns", "color"), "--dump", args.dump),
        (("width", "height", "full_page"), "--screenshot", args.screenshot),
    ):
        for flag in flags:
            if not applies and getattr(args, flag) not in (None, False):
                parser.error(f"--{flag.replace('_', '-')} needs {wanted}")
    if args.screenshot is not None and args.images is not None:
        parser.error("--images is for --dump and the terminal browser")
    if headless and args.pixels:
        parser.error("--pixels is for the terminal browser")
    if args.dump and args.fonts is not None:
        parser.error("--fonts is for --screenshot and the terminal browser")
    if headless:
        if args.url is None:
            parser.error("--dump and --screenshot need a URL")
        if args.shell is not None or args.list_shells:
            parser.error("--dump and --screenshot run without a shell")
        # Imported here: it loads the engine.
        from fastenough.ui import dump

        return dump.run(
            args.url,
            screenshot=args.screenshot,
            columns=args.columns,
            color=args.color,
            images=args.images,
            width=args.width or 1024,
            height=args.height or 768,
            full_page=args.full_page,
            fonts=args.fonts or "system",
            no_sandbox=args.no_sandbox,
            color_scheme=args.color_scheme,
            colors=args.colors or "page",
        )

    if args.list_shells:
        results = ui.probe_shells()
        width = max(len(name) for name, _ in results)
        for name, reason in results:
            print(f"{name:<{width}}  {'ok' if reason is None else reason}")
        return 0

    try:
        options = {"no_sandbox": True} if args.no_sandbox else {}
        if args.color_scheme != "light":
            options["color_scheme"] = args.color_scheme
        if args.colors == "terminal":
            options["colors"] = args.colors
        if args.fonts == "bitmap":
            options["fonts"] = args.fonts
        if args.images is not None:
            options["images"] = args.images
        if args.pixels:
            options["render"] = "pixels"
        return ui.launch(args.url, args.shell, **options)
    except ui.ShellUnavailableError as exc:
        parser.exit(2, f"{parser.prog}: error: {exc}\n")
