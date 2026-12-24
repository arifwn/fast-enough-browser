"""Rebuild the public suffix list that :mod:`fastenough.net` ships (ADR 0039).

.venv/bin/python tools/update_public_suffixes.py [LIST_FILE]

Without a file the list is downloaded from publicsuffix.org. The rules of the
ICANN and private sections are kept, one a line, with their labels encoded as
``net`` encodes host names, and the output is the same for the same input.
"""

from __future__ import annotations

import argparse
import gzip
import re
import urllib.request
from pathlib import Path

URL = "https://publicsuffix.org/list/public_suffix_list.dat"
OUTPUT = (
    Path(__file__).resolve().parent.parent
    / "src/fastenough/net/data/public_suffix_list.dat.gz"
)
# Far fewer rules than the list has ever had: the download is not the list.
_MIN_RULES = 8_000


def _encode(rule: str) -> str:
    prefix = ""
    for start in ("!", "*."):
        if rule.startswith(start):
            prefix, rule = start, rule[len(start) :]
    if not rule.isascii():
        rule = rule.encode("idna").decode("ascii")
    return prefix + rule.lower()


def build(text: str) -> bytes:
    """The data file for the text of the list."""
    version = re.search(r"^// VERSION: (\S+)", text, re.MULTILINE)
    if version is None:
        raise ValueError("this is not the public suffix list: it has no VERSION")
    rules = []
    for line in text.splitlines():
        # A rule ends at the first white space.
        words = line.split()
        if words and not words[0].startswith("//"):
            rules.append(_encode(words[0]))
    if len(rules) < _MIN_RULES:
        raise ValueError(f"only {len(rules)} rules")
    lines = [
        f"// Public Suffix List {version[1]}, {URL}",
        "// This Source Code Form is subject to the terms of the Mozilla Public",
        "// License, v. 2.0. If a copy of the MPL was not distributed with this",
        "// file, You can obtain one at https://mozilla.org/MPL/2.0/.",
        *sorted(set(rules)),
    ]
    return gzip.compress(("\n".join(lines) + "\n").encode("ascii"), 9, mtime=0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", nargs="?", help="a downloaded copy of the list")
    args = parser.parse_args(argv)
    if args.source is None:
        with urllib.request.urlopen(URL, timeout=60) as response:
            data = response.read()
    else:
        data = Path(args.source).read_bytes()
    packed = build(data.decode("utf-8"))
    OUTPUT.write_bytes(packed)
    print(f"wrote {OUTPUT} ({len(packed)} bytes)")


if __name__ == "__main__":
    main()
