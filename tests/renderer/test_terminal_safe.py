"""A page cannot send control characters to the terminal it is printed on."""

from __future__ import annotations

import logging
import re

import pytest

from fastenough import dom, renderer
from fastenough.renderer import terminal
from fastenough.renderer._terminal_safe import safe_text, safe_url

# Writes the clipboard, sets the title, and colours with the one-character CSI.
PAYLOADS = ["\x1b]52;c;aGk=\x07", "\x1b]0;title\x1b\\", "\x9b31m", "\x08\x7f\x00\x0e"]
OURS = re.compile(r"\x1b\[[0-9;]*[mC]")
UNSAFE = re.compile(
    "[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _page(body: str, **kwargs) -> renderer.Page:
    return renderer.Page(dom.parse("<!DOCTYPE html>" + body), **kwargs)


def _outputs(page: renderer.Page, **kwargs) -> dict[str, str]:
    grid = renderer.TextBackend(columns=60, **kwargs).render(page)
    return {
        "text": grid.to_string(),
        "references": grid.to_string(references=True),
        "ansi": OURS.sub("", grid.to_ansi()),
        "ansi-none": OURS.sub("", grid.to_ansi("none")),
        "terminal": OURS.sub("", terminal.grid_to_terminal(grid).decode()),
    }


@pytest.mark.parametrize("payload", PAYLOADS)
@pytest.mark.parametrize(
    "body",
    [
        "<p>a{}b</p>",
        "<pre>a{}b</pre>",
        "<a href='https://x/{}'>link</a>",
        "<img src=missing alt='a{}b'>",
        "<input value='a{}b'>",
        "<input placeholder='a{}b'>",
        "<textarea>a{}b</textarea>",
        "<select><option>a{}b</select>",
        "<button>a{}b</button>",
        "<style>p::before {{ content: 'a{}b' }}</style><p>x",
        "<style>li {{ list-style-type: 'a{}b' }}</style><ul><li>x</ul>",
        "<p title='a{}b' class=t>x</p><style>.t::after{{content:attr(title)}}</style>",
        "<table><tr><td>a{}b</table>",
    ],
)
@pytest.mark.parametrize("ascii_only", [False, True])
def test_no_control_characters_get_out(
    body: str, payload: str, ascii_only: bool
) -> None:
    # The parser takes these characters raw, except for NUL.
    for name, text in _outputs(_page(body.format(payload)), ascii=ascii_only).items():
        assert not UNSAFE.search(text), name


def test_character_references_reach_no_terminal() -> None:
    out = _outputs(_page("<p>a&#27;]52;c;aGk=&#7;b&#x1b;[2J</p>"))
    assert out["text"].strip() == "a\ufffd]52;c;aGk=\ufffdb\ufffd[2J"


def test_the_grid_keeps_its_shape() -> None:
    plain = _outputs(_page("<pre>a.b|c</pre>"))["text"]
    unsafe = _outputs(_page("<pre>a\x1bb|c</pre>"))["text"]
    assert unsafe.index("|") == plain.index("|")


def test_reordering_characters_are_dropped() -> None:
    out = _outputs(_page("<a href='https://x/\u202emoc.knab'>b\u202emoc\u2066</a>"))
    assert out["text"].strip() == "bmoc"
    assert out["references"].endswith("1. https://x/%E2%80%AEmoc.knab")


def test_ordinary_text_is_unchanged() -> None:
    for text in (
        "plain",
        "caf\u00e9 \u65e5\u672c",
        "e\u0301",
        "\U0001f468\u200d\U0001f469",
        "\u05d0\u200f",
        "a\u00a0b",
    ):
        assert safe_text(text) == text
    assert safe_url("https://x/caf\u00e9?q=a%20b") == "https://x/caf\u00e9?q=a%20b"
    assert safe_url("https://x/\x1b\u200b") == "https://x/%1B%E2%80%8B"


def test_terminal_graphics_hold_no_page_controls() -> None:
    png = renderer.encode_png(8, 16, bytes((1, 2, 3, 255)) * 128)
    page = _page(
        "<p>a\x1b]52;c;aGk=\x07</p><img src=i>",
        url="https://x/",
        loader=lambda url: png,
    )
    grid = renderer.TextBackend(columns=40, images="halfblocks").render(page)
    for protocol in ("kitty", "iterm2", "sixel"):
        assert b"]52;" in terminal.grid_to_terminal(grid, protocol=protocol)
        assert b"\x1b]52;" not in terminal.grid_to_terminal(grid, protocol=protocol)


def test_the_log_is_safe_to_print(caplog: pytest.LogCaptureFixture) -> None:
    def loader(url: str) -> bytes:
        raise OSError("server said \x1b]52;c;aGk=\x07")

    page = _page("<img src='a\x1b]0;t\x07.png'>", url="https://x/", loader=loader)
    with caplog.at_level(logging.WARNING):
        page.layout()
    assert "server said" in caplog.text
    assert not UNSAFE.search(caplog.text.replace("\n", ""))
