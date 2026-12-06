"""Benchmark the CSS tokenizer and parser on deterministic inputs.

Two inputs are used: a synthetic stylesheet of about 1 MB with selectors,
declarations, comments, strings, URLs, numbers with units, nesting and
at-rules, and the shipped user-agent stylesheet repeated to about 1 MB. Each
measurement is the best of five runs, for the tokenizer alone and for
``parse_stylesheet``.

    .venv/bin/python tools/bench_css.py
"""

import sys
import time
from importlib.resources import files

from fastenough import css as fastenough_css
from fastenough.css import parser, tokenizer

TARGET = 1_000_000
RUNS = 5


def synthetic_stylesheet(target=TARGET):
    """Build a deterministic, varied stylesheet of about ``target`` chars."""
    parts = [
        "/* Synthetic benchmark stylesheet. */\n",
        '@charset "utf-8";\n',
        "@media screen and (min-width: 40em) {\n",
    ]
    length = sum(map(len, parts))
    index = 0
    while length < target:
        block = (
            f".card-{index} > a:hover, #main .item:nth-child(2n+1) {{\n"
            f"  margin: {index % 10}px auto 1.5em -0.5em;\n"
            "  color: #aabbcc; background: url(images/bg.png) no-repeat;\n"
            "  font: italic small-caps bold 16px/1.5 'Helvetica Neue', sans-serif;\n"
            f"  width: calc(100% - {index % 7}em);\n"
            f'  content: "card {index}";\n'
            "}\n"
        )
        parts.append(block)
        length += len(block)
        index += 1
    parts.append("}\n")
    return "".join(parts)


def user_agent_stylesheet(target=TARGET):
    """Repeat the shipped user-agent stylesheet until it is about ``target``."""
    path = files("fastenough") / "css" / "data" / "default_css" / "html.css"
    css = path.read_text(encoding="utf-8")
    copies = target // len(css) + 1
    return css * copies


def best_time(function, text, runs=RUNS):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        function(text)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def serialize_blocks(text, runs=RUNS):
    """Time serializing every style rule's declaration block, best of runs.

    The sheet is parsed and the blocks collected first, so only the
    serialization is measured.
    """
    from fastenough.css import serialize

    sheet = fastenough_css.parse_stylesheet(text)
    blocks = [rule.longhands for rule in sheet.style_rules()]
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        for block in blocks:
            serialize.serialize_declaration_block(block)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best, len(blocks)


def serialize_sheet(text, runs=RUNS):
    """Time serializing a whole parsed sheet back to text, best of runs.

    Selectors, declaration blocks, nested rules and at-rules included
    (roadmap step 7b). The sheet is parsed first, so only the
    serialization is measured.
    """
    from fastenough.css import serialize

    sheet = fastenough_css.parse_stylesheet(text)
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        serialize.serialize_stylesheet(sheet)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best, len(sheet.rules)


def main():
    serialize_mode = "--serialize" in sys.argv[1:]
    inputs = [
        ("synthetic", synthetic_stylesheet()),
        ("user-agent", user_agent_stylesheet()),
    ]
    print(f"best of {RUNS} runs")
    if serialize_mode:
        print(
            f"{'input':<12} {'size':>10} {'tokenize':>10} {'parse':>10}"
            f" {'blocks':>10} {'sheet':>10} {'rules':>8}"
        )
    else:
        print(f"{'input':<12} {'size':>10} {'tokenize':>10} {'parse':>10}")
    for name, text in inputs:
        tokenize_time = best_time(tokenizer.tokenize, text)
        parse_time = best_time(parser.parse_stylesheet, text)
        line = (
            f"{name:<12} {len(text):>9,} {tokenize_time * 1000:>8.1f}ms"
            f" {parse_time * 1000:>8.1f}ms"
        )
        if serialize_mode:
            blocks_time, block_count = serialize_blocks(text)
            sheet_time, _rule_count = serialize_sheet(text)
            line += (
                f" {blocks_time * 1000:>8.1f}ms {sheet_time * 1000:>8.1f}ms"
                f" {block_count:>8,}"
            )
        print(line)


if __name__ == "__main__":
    main()
