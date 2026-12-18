"""Seeded property tests for inline line breaking, overflow modes, and text output."""

from __future__ import annotations

import html
import random

import pytest

from fastenough import dom, renderer
from fastenough.renderer.fonts.metrics import text_cell_width

_ASCII_LETTERS = "abcdefghijkmnpqrstuvwxyz"
_CJK_CHARS = "一二三四五六七八九十漢語日本語あいうえおカキクケコ"
_CJK_PUNCT = ("。", "、", "」", "「", "ー", "っ")


def _build_nested_html(
    tokens: list[tuple[str, str | None]],
    rng: random.Random,
) -> tuple[str, str]:
    """Wrap ``tokens`` in random nested inline elements; return ``(html, plain_text)``."""
    parts: list[str] = []
    plain: list[str] = []
    tags = ("b", "i", "span", "a")
    link_idx = 0

    for text, ws in tokens:
        plain.append(text)
        escaped = html.escape(text)
        depth = rng.randint(0, 3)
        wrapped = escaped
        for d in range(depth):
            tag = rng.choice(tags)
            attrs = ""
            if tag == "a":
                link_idx += 1
                attrs = f" href='#{link_idx}'"
            if d == 0 and ws is not None:
                attrs += f" style='white-space:{ws}'"
            wrapped = f"<{tag}{attrs}>{wrapped}</{tag}>"
        if depth == 0 and ws is not None:
            wrapped = f"<span style='white-space:{ws}'>{wrapped}</span>"
        parts.append(wrapped)

    body = "".join(parts)
    return f"<style>body{{margin:0}}p{{margin:0}}</style><p>{body}</p>", "".join(plain)


def _check_preserving_scan(input_text: str, out_lines: list[str]) -> None:
    """Verify non-whitespace output characters match ``input_text`` in order.

    Accounts for U+200B (always invisible) and U+00AD (invisible unless it
    breaks at the end of a non-final line, where it emits ``'-'``).
    """
    in_chars = [ch for ch in input_text if not ch.isspace()]
    idx = 0
    n_in = len(in_chars)

    for line_no, line in enumerate(out_lines):
        is_last_line = line_no == len(out_lines) - 1
        line_non_ws = [ch for ch in line if not ch.isspace()]
        for pos, out_ch in enumerate(line_non_ws):
            at_line_end = pos == len(line_non_ws) - 1
            while idx < n_in and in_chars[idx] == "\u200b":
                idx += 1
            if (
                not is_last_line
                and at_line_end
                and out_ch == "-"
                and idx < n_in
                and in_chars[idx] == "\u00ad"
            ):
                idx += 1
                continue
            while idx < n_in and in_chars[idx] == "\u00ad":
                idx += 1
            assert idx < n_in, f"Extra output char {out_ch!r} in {out_lines!r}"
            assert out_ch == in_chars[idx], (
                f"Mismatch at in[{idx}]={in_chars[idx]!r} vs out={out_ch!r}"
            )
            idx += 1

    while idx < n_in and in_chars[idx] in ("\u00ad", "\u200b"):
        idx += 1
    assert idx == n_in, f"Dropped input chars from {idx}: {in_chars[idx:]!r}"


@pytest.mark.slow
def test_property_nothing_lost_or_duplicated_and_wrap_width() -> None:
    rng = random.Random(20261209)
    ws_choices = (None, None, None, "nowrap", "pre-wrap")

    for case_idx in range(250):
        cols = rng.randint(10, 60)
        n_words = rng.randint(3, 18)
        tokens: list[tuple[str, str | None]] = []

        for w_idx in range(n_words):
            if w_idx > 0:
                tokens.append((" ", rng.choice((None, None, "nowrap"))))
            kind = rng.random()
            if kind < 0.65:
                word_len = rng.randint(1, 10)
                chars = [rng.choice(_ASCII_LETTERS) for _ in range(word_len)]
                if word_len >= 4 and rng.random() < 0.35:
                    pos = rng.randint(1, word_len - 2)
                    chars.insert(pos, rng.choice(("-", "\u00ad", "\u200b")))
                word = "".join(chars)
            else:
                cjk_len = rng.randint(2, 8)
                chars = [rng.choice(_CJK_CHARS) for _ in range(cjk_len)]
                if rng.random() < 0.4:
                    chars.insert(rng.randint(0, len(chars)), rng.choice(_CJK_PUNCT))
                word = "".join(chars)

            # Sometimes split one word across two inline tokens without space
            if len(word) >= 3 and rng.random() < 0.4:
                cut = rng.randint(1, len(word) - 1)
                tokens.append((word[:cut], rng.choice(ws_choices)))
                tokens.append((word[cut:], rng.choice(ws_choices)))
            else:
                tokens.append((word, rng.choice(ws_choices)))

        html_doc, plain_text = _build_nested_html(tokens, rng)
        page = renderer.Page(dom.parse(html_doc))

        mode = "grow" if case_idx % 2 == 0 else "wrap"
        grid = renderer.TextBackend(columns=cols, overflow=mode).render(page)
        out = grid.to_string()
        out_lines = out.split("\n") if out else []

        _check_preserving_scan(plain_text, out_lines)

        if mode == "wrap":
            assert grid.width == cols
            for line in out_lines:
                assert text_cell_width(line) <= cols


@pytest.mark.slow
def test_property_grow_mode_words_stay_whole_across_elements() -> None:
    rng = random.Random(987654)

    for _ in range(150):
        cols = rng.randint(10, 50)
        n_words = rng.randint(3, 15)
        words: list[str] = []
        tokens: list[tuple[str, str | None]] = []

        for w_idx in range(n_words):
            if w_idx > 0:
                tokens.append((" ", None))
            word = "".join(
                rng.choice(_ASCII_LETTERS) for _ in range(rng.randint(2, 12))
            )
            words.append(word)
            if len(word) >= 3 and rng.random() < 0.5:
                cut = rng.randint(1, len(word) - 1)
                tokens.append((word[:cut], None))
                tokens.append((word[cut:], None))
            else:
                tokens.append((word, None))

        html_doc, _ = _build_nested_html(tokens, rng)
        grid = renderer.TextBackend(columns=cols, overflow="grow").render(
            renderer.Page(dom.parse(html_doc))
        )
        out_lines = grid.to_string().split("\n")
        for word in words:
            assert any(word in line for line in out_lines), (
                f"Word {word!r} split across lines in {out_lines!r}"
            )
