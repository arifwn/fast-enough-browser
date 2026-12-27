"""Print the plain text of specification sections, one per anchor id.

Spec pages are large (the HTML Standard's parsing page is about 870 KB), so
reading one whole costs a lot of context. This prints only the sections asked
for: each runs from the element with that id to the next heading.

Usage:

    python tools/spec_section.py ID [ID ...]
    python tools/spec_section.py --page URL_OR_FILE ID [ID ...]

The default page is the HTML Standard's parsing section. A downloaded page is
cached in the system temporary directory, so later calls do not fetch it
again; pass --refresh to download it anew. Pass --list to print the page's
anchor ids (optionally filtered by a substring) instead of sections.

ECMA-262 works too (``--page https://tc39.es/ecma262/ sec-touint32``): a
clause runs from its own heading to the next heading or clause.

A section with no inner headings (for example the HTML Standard's
``parsing-main-inbody``) runs to the next heading and can be very long.
"""

import argparse
import hashlib
import html
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

DEFAULT_PAGE = "https://html.spec.whatwg.org/multipage/parsing.html"
CACHE_DIR = Path(tempfile.gettempdir()) / "fastenough-spec-cache"

_ID = re.compile(r'\bid="?([^"\s>]+)')
_HEADING = re.compile(r"<h[1-6][\s>]")
# ECMA-262 wraps each clause in <emu-clause id=...><h1>...</h1>, so its own
# heading follows the anchor, and the next clause may start before any heading.
_EMU_SECTION = re.compile(r"<emu-(clause|annex)\b")
_EMU_END = re.compile(r"<h[1-6][\s>]|<emu-(?:clause|annex)\b")


def load_page(source, refresh=False):
    """Return the page text from a URL (cached) or a local file."""
    if not source.startswith(("http://", "https://")):
        return Path(source).read_text(encoding="utf-8")
    name = hashlib.sha256(source.encode()).hexdigest()[:16] + ".html"
    cached = CACHE_DIR / name
    if refresh or not cached.exists():
        with urllib.request.urlopen(source, timeout=60) as response:
            data = response.read()
        CACHE_DIR.mkdir(exist_ok=True)
        cached.write_bytes(data)
    return cached.read_text(encoding="utf-8")


def section_text(page, anchor):
    """Return the plain text of the section starting at ``anchor``, or None."""
    match = re.search(rf'\bid="?{re.escape(anchor)}"?[\s>]', page)
    if match is None:
        return None
    start = page.rfind("<", 0, match.start())
    if _EMU_SECTION.match(page, start):
        own = _HEADING.search(page, match.end())
        end = _EMU_END.search(page, own.end()) if own else None
    else:
        end = _HEADING.search(page, match.end())
    chunk = page[start : end.start() if end else len(page)]
    chunk = re.sub(r"<(script|style)\b.*?</\1>", "", chunk, flags=re.DOTALL)
    chunk = re.sub(r"</(p|li|dt|dd|tr|h\d|pre|div|table)>|<br>", "\n", chunk)
    chunk = re.sub(r"<(ol|ul)\b[^>]*>", "\n", chunk)
    chunk = re.sub(r"<sup\b[^>]*>", "^", chunk)
    chunk = re.sub(r"<(td|th)\b[^>]*>", " | ", chunk)
    text = html.unescape(re.sub(r"<[^>]+>", "", chunk))
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Print the plain text of specification sections by anchor id."
    )
    parser.add_argument("ids", nargs="*", metavar="ID", help="anchor ids to print")
    parser.add_argument(
        "--page",
        default=DEFAULT_PAGE,
        help="page URL or local file (default: %(default)s)",
    )
    parser.add_argument(
        "--refresh", action="store_true", help="download the page again"
    )
    parser.add_argument(
        "--list",
        nargs="?",
        const="",
        metavar="SUBSTRING",
        help="list the page's anchor ids containing SUBSTRING instead",
    )
    args = parser.parse_args(argv)
    page = load_page(args.page, refresh=args.refresh)

    if args.list is not None:
        for anchor in sorted(set(_ID.findall(page))):
            if args.list in anchor:
                print(anchor)
        return 0
    if not args.ids:
        parser.error("give at least one anchor id, or --list")

    missing = 0
    for anchor in args.ids:
        text = section_text(page, anchor)
        if text is None:
            print(f"== {anchor}: not found\n")
            missing += 1
        else:
            print(f"== {anchor}\n{text}\n")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
