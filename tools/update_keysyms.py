"""Generate ``src/fastenough/ui/wayland/data/keysyms.tsv.gz`` from xkbcommon.

Run with::

    .venv/bin/python tools/update_keysyms.py [/usr/include/xkbcommon/xkbcommon-keysyms.h]

Output is deterministic (``gzip`` ``mtime=0``) for identical input.
"""

from __future__ import annotations

import argparse
import gzip
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HEADER = Path("/usr/include/xkbcommon/xkbcommon-keysyms.h")
DEFAULT_OUTPUT = ROOT / "src/fastenough/ui/wayland/data/keysyms.tsv.gz"

_DEFINE_RE = re.compile(
    r"^#define\s+XKB_KEY_(\S+)\s+(0x[0-9a-fA-F]+)(?:\s*/\*(.*?)\*/)?",
    re.MULTILINE,
)
_UNICODE_RE = re.compile(r"(?:^|\s|<)U\+([0-9a-fA-F]{4,6})(?:\s|>|$)")


def build(header_text: str) -> bytes:
    """Build gzipped TSV bytes ``name\\thex_keysym\\thex_unicode``."""
    rows: list[tuple[str, int, int | None]] = []
    seen_names: set[str] = set()
    for name, hex_ks, comment in _DEFINE_RE.findall(header_text):
        if name in seen_names:
            continue
        seen_names.add(name)
        ks = int(hex_ks, 16)
        unicode_cp: int | None = None
        if comment:
            # Ignore parenthesized legacy approximations `(U+XXXX)`.
            m = _UNICODE_RE.search(comment)
            if m and f"(U+{m.group(1)}" not in comment:
                unicode_cp = int(m.group(1), 16)
        rows.append((name, ks, unicode_cp))

    if len(rows) < 2000:
        raise ValueError(f"expected at least 2000 keysyms, found {len(rows)}")

    lines = [
        "# Keysym name and Unicode mappings generated from xkbcommon-keysyms.h",
        "# MIT/X11 License (The Open Group, Digital Equipment Corporation, Oracle)",
    ]
    for name, ks, cp in rows:
        cp_col = f"{cp:04x}" if cp is not None else ""
        lines.append(f"{name}\t{ks:x}\t{cp_col}")
    return gzip.compress(("\n".join(lines) + "\n").encode("utf-8"), 9, mtime=0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "source",
        nargs="?",
        type=Path,
        default=DEFAULT_HEADER,
        help="path to xkbcommon-keysyms.h",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="output .tsv.gz path",
    )
    args = parser.parse_args(argv)
    packed = build(args.source.read_text(encoding="utf-8"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(packed)
    print(f"wrote {args.output} ({len(packed)} bytes)")


if __name__ == "__main__":
    main()
