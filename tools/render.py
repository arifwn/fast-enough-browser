"""Developer CLI to render an HTML file or stdin to PNG or text.

.venv/bin/python tools/render.py page.html --png out.png
echo "<p>Hello</p>" | .venv/bin/python tools/render.py - --text
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

from fastenough import dom, renderer

_MAX_FULL_PAGE_HEIGHT = 16_384


def _local_file_loader(url: str) -> bytes | None:
    parsed = urlparse(url)
    if parsed.scheme != "file":
        return None
    path = Path(url2pathname(parsed.path))
    if path.is_file():
        return path.read_bytes()
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render HTML to PNG or text.")
    parser.add_argument(
        "source", metavar="FILE_OR_DASH", help="HTML file or '-' for stdin"
    )
    parser.add_argument("--width", type=int, default=1024, help="Viewport width in px")
    parser.add_argument("--height", type=int, default=768, help="Viewport height in px")
    parser.add_argument("--png", metavar="OUT", help="Output PNG file path")
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="Size PNG height to full laid-out content (capped at 16384 px)",
    )
    parser.add_argument("--text", action="store_true", help="Render as plain text")
    parser.add_argument("--columns", type=int, default=80, help="Text mode columns")
    parser.add_argument(
        "--ansi",
        choices=("truecolor", "256", "16", "none"),
        default=None,
        help="Render as ANSI text at the given color depth",
    )
    parser.add_argument(
        "--overflow",
        choices=("grow", "wrap"),
        default="grow",
        help="Text mode overflow mode",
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
        default=None,
        help="Text mode image rendering method",
    )
    parser.add_argument(
        "--encoding",
        metavar="LABEL",
        help=(
            "Character encoding of the input, as an HTTP charset would give it "
            "(for example utf-8). Without it the HTML sniffing rules apply: a BOM "
            "or <meta charset>, else windows-1252."
        ),
    )
    args = parser.parse_args(argv)

    if args.source == "-":
        raw = sys.stdin.buffer.read()
        page_url = None
    else:
        src_path = Path(args.source).resolve()
        raw = src_path.read_bytes()
        page_url = src_path.as_uri()

    doc = dom.parse_bytes(raw, transport_encoding=args.encoding)
    page = renderer.Page(
        doc, viewport_width=float(args.width), url=page_url, loader=_local_file_loader
    )

    if args.text or args.ansi is not None:
        grid = renderer.TextBackend(
            columns=args.columns, overflow=args.overflow, images=args.images
        ).render(page)
        if args.ansi is not None:
            print(grid.to_ansi(depth=args.ansi))
        else:
            print(grid.to_string(references=True))

    if args.png is not None or (not args.text and args.ansi is None):
        out_path = args.png or "out.png"
        buf_w = max(1, args.width)
        buf_h = max(1, args.height)
        if args.full_page:
            content = page.content_size(width=float(buf_w))
            wanted_h = max(1, math.ceil(content.height))
            if wanted_h > _MAX_FULL_PAGE_HEIGHT:
                print(
                    f"warning: full-page height {wanted_h}px exceeds {_MAX_FULL_PAGE_HEIGHT}px cap; truncating",
                    file=sys.stderr,
                )
                buf_h = _MAX_FULL_PAGE_HEIGHT
            else:
                buf_h = wanted_h
        buf = renderer.RasterBackend(buf_w, buf_h)
        page.paint(buf)
        renderer.write_png(buf, out_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
