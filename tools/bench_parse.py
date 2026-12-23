"""Benchmark ``dom.parse`` and the tokenizer on deterministic inputs.

Three inputs are used: a synthetic, tag-heavy page of about 1 MB, a
content-heavy page of about 1 MB full of character references, comments and
inline scripts (all built without randomness), and every ``#data`` section of
the vendored html5lib tree-construction suite concatenated. Each measurement is
the best of five runs.

    .venv/bin/python tools/bench_parse.py
    .venv/bin/python tools/bench_parse.py --tokenizer
    .venv/bin/python tools/bench_parse.py --chunks

``--chunks`` also feeds each input to ``dom.Parser`` in chunks of 1 byte, 1 KB
and 64 KB.
"""

import argparse
import importlib.util
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUITE_PATH = ROOT / "tests" / "dom" / "conformance" / "suite.py"

RUNS = 5


def load_suite():
    spec = importlib.util.spec_from_file_location(
        "_fastenough_html5lib_suite", SUITE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic_page(target=1_000_000):
    """Build a deterministic, tag-heavy page of about ``target`` characters."""
    parts = [
        "<!DOCTYPE html><html><head><title>Benchmark</title>",
        (
            "<style>body{margin:0;font:16px/1.5 sans-serif}"
            ".card{padding:1rem;border:1px solid #ccc}</style>"
        ),
        "<script>window.bench = function (a, b) { return a < b && b > 0; };</script>",
        "</head><body>",
    ]
    length = sum(len(part) for part in parts)
    index = 0
    while length < target:
        block = (
            f'<section id="section-{index}" class="section block-{index % 7}">'
            f"<!-- block {index} -->"
            f'<div class="card card-{index % 5}" id="card-{index}" '
            f'data-index="{index}">'
            f'<div class="card-header"><h2>Heading {index}</h2></div>'
            f'<div class="card-body">'
            f'<p class="lede">Text <b>bold</b>, <i>italic</i> and '
            f'<span class="highlight">inline</span> content number {index}.</p>'
            f'<p><a href="/search?q=item+{index}&amp;page={index % 10}'
            f'&amp;sort=asc">link {index}</a></p>'
            f'<ul class="list"><li>one</li><li>two</li><li>three</li></ul>'
            f'<table class="data"><tr><th>Key</th><th>Value</th></tr>'
            f"<tr><td>k{index}</td><td>v{index}</td></tr></table>"
            f"</div></div></section>"
        )
        parts.append(block)
        length += len(block)
        index += 1
    parts.append("</body></html>")
    return "".join(parts)


def content_page(target=1_000_000):
    """Build a deterministic, content-heavy page of about ``target`` characters.

    It stresses the paths that used to grow quadratically: long comments, named
    references in text and attribute values, text with a lone ``<``, and inline
    script blocks full of ``<`` and ``&&``.
    """
    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">',
        "<title>Content benchmark</title></head><body>",
        "<!-- " + ("A generated page for the parser benchmark. " * 20) + "-->",
    ]
    script_body = "".join(
        f"if (item{line} < limit && limit > 0) {{ values.push('a<b'); }}\n"
        for line in range(12)
    )
    length = sum(len(part) for part in parts)
    index = 0
    while length < target:
        block = (
            f'<article class="entry entry-{index % 11}" id="entry-{index}">'
            f"<!-- entry {index}: " + ("metadata " * 30) + "-->"
            f"<h2>Entry {index}</h2>"
            f"<p>Copyright &copy; 2026 Example &nbsp; all rights reserved. "
            f"Values 1 < 2 &amp;&amp; 3 &gt; 2 stay in text.</p>"
            f'<p><a href="/search?q=item+{index}&amp;page={index % 10}'
            f'&amp;sort=asc&amp;lang=en">result {index}</a></p>'
            f'<div class="panel" data-config="'
            + ("key=value&amp;" * 12)
            + f'id={index}&amp;mode=full">'
            f"<script>{script_body}</script>"
            f"</div></article>"
        )
        parts.append(block)
        length += len(block)
        index += 1
    parts.append("</body></html>")
    return "".join(parts)


def suite_input():
    cases = load_suite().discover_cases()
    return "\n".join(case.data for case in cases)


def best_of(func, runs=RUNS):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        func()
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def report(name, text, seconds):
    megabytes = len(text.encode("utf-8")) / 1_000_000
    print(
        f"{name:<32} {len(text):>9,} chars  {megabytes:>7.2f} MB  "
        f"{seconds:>8.3f} s  {megabytes / seconds:>7.2f} MB/s"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tokenizer",
        action="store_true",
        help="also time the tokenizer on its own",
    )
    parser.add_argument(
        "--chunks",
        action="store_true",
        help="also time dom.Parser over chunks of 1, 1024 and 65536 bytes",
    )
    args = parser.parse_args()

    from fastenough import dom
    from fastenough.dom.html import Tokenizer

    inputs = {
        "synthetic page": synthetic_page(),
        "content page": content_page(),
        "tree-construction #data": suite_input(),
    }

    for name, text in inputs.items():
        seconds = best_of(lambda text=text: dom.parse(text))
        report(f"dom.parse: {name}", text, seconds)

    if args.chunks:
        for size in (1, 1024, 65536):
            for name, text in inputs.items():
                data = text.encode("utf-8")
                chunks = [data[i : i + size] for i in range(0, len(data), size)]

                def run(chunks=chunks):
                    parser = dom.Parser(transport_encoding="utf-8")
                    for chunk in chunks:
                        parser.feed_bytes(chunk)
                    parser.close()

                seconds = best_of(run, runs=1 if size == 1 else RUNS)
                report(f"{size} B chunks: {name}", text, seconds)

    if args.tokenizer:
        for name, text in inputs.items():
            seconds = best_of(lambda text=text: sum(1 for _ in Tokenizer(text)))
            report(f"tokenizer: {name}", text, seconds)


if __name__ == "__main__":
    main()
