"""A scrolled frame is the last one moved and painted where it must be.

The oracle is a full paint by the same page at the same position, so that the
focus, the caret, the found words and the animation frames are the same
(scroll 1, ADR 0045).
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

from fastenough.driver.page import PageSession
from fastenough.renderer import SystemFontSource
from fastenough.sandbox import SandboxPages
from fastenough.utils.frames import apply_moved, move_pixels
from fastenough.utils.progress import ProgressCancelled

WIDTH, HEIGHT = 240, 160
GIF = base64.b64encode(
    (Path(__file__).parent.parent / "renderer/data/gif/anim.gif").read_bytes()
).decode()

WORDS = "scrolling keeps every pixel of the page exactly where a paint puts it "


def _rows(count: int, make) -> str:
    return "".join(make(i) for i in range(count))


PAGES = {
    "text": _rows(
        20,
        lambda i: (
            f"<h3>Part {i}</h3><p>{WORDS * 2}<a href=#>link</a> <u>under</u>"
            "<i>lean</i> <b>bold</b> <span style='letter-spacing:1.3px'>"
            "spaced</span> 中文</p>"
        ),
    ),
    "boxes": "<style>div{margin:7px;padding:5px;width:170px}"
    ".a{border:3px dashed #a00;border-radius:12px;box-shadow:4px 4px 6px #0008}"
    ".b{background:linear-gradient(30deg,red,yellow,blue);text-shadow:2px 2px 3px #000}"
    ".c{opacity:.5;background:radial-gradient(circle,#fff,#060)}"
    ".d{overflow:hidden;border-radius:30px;height:50px;background:#ccf}"
    ".e{background:conic-gradient(red,blue);height:40px;border:2px dotted}"
    "</style>"
    + _rows(6, lambda i: "".join(f"<div class={c}>{WORDS}</div>" for c in "abcde")),
    "transforms": "<style>div{margin:20px;width:120px;border:1px solid;background:#fe9}"
    "</style>"
    + _rows(
        12,
        lambda i: (
            f"<div style='transform:rotate({7 * i}deg)'>turned {i}</div>"
            f"<div style='transform:scale(1.3) translate(1.5px,0)'>bigger</div>"
            f"<div style='clip-path:circle(40%);opacity:.7'>{WORDS}</div>"
        ),
    ),
    "positions": "<style>body{margin:0;background:#eef url(data:image/gif;base64,"
    + GIF
    + ") repeat}"
    "header{position:sticky;top:0;background:#333;color:#fff}"
    "aside{position:fixed;right:4px;top:40px;background:#f80}"
    "section{overflow:auto;height:60px;border:1px solid}"
    "b{position:relative;top:4px;left:9px} em{position:absolute;left:100px}</style>"
    "<header>a header</header><aside>fixed</aside>"
    + _rows(
        10,
        lambda i: (
            f"<p>{WORDS}<b>moved</b><em>out</em></p><section><p>{WORDS * 3}</p>"
            "</section>"
        ),
    ),
    "images": _rows(
        15,
        lambda i: (
            f"<p>{WORDS}<img src='data:image/gif;base64,{GIF}' width={17 + i} "
            f"height={23 + i}></p>"
        ),
    )
    + "<svg width=200 height=100><circle cx=50 cy=50 r=40 fill=red />"
    "<text x=10 y=50 font-size=20>in a picture</text></svg>",
    "masks": "<style>i{display:inline-block;width:23px;height:19px;background:#06c;"
    "margin:3px 4.3px;mask-image:radial-gradient(circle,#000 40%,transparent 70%)}"
    "div{width:200px;height:45px;background:#c33;border:3px solid;"
    "mask-image:linear-gradient(90deg,#000,transparent),linear-gradient(#000,#000);"
    "mask-size:80px 30px,13px 13px;mask-composite:exclude;"
    "mask-repeat:space,round}</style>"
    + _rows(14, lambda i: f"<p><i></i><i></i> {WORDS}<i></i></p><div>{WORDS}</div>"),
    "wide": "<style>body{width:700px}td{border:1px solid;padding:3px}</style><table>"
    + _rows(
        40,
        lambda i: "<tr>" + _rows(8, lambda j: f"<td>cell {i}.{j}</td>") + "</tr>",
    )
    + "</table>",
}

#: Pages with what stays in the view (scroll 2, ADR 0050).
STAYS = {
    "header": "<style>body{margin:0;width:420px}header{position:fixed;top:0;left:0;"
    "right:0;height:22px;background:#334;color:#fff;box-shadow:0 2px 5px #0008}"
    "aside{position:fixed;bottom:5px;right:5px;border:2px solid;border-radius:8px;"
    "background:#fd8;opacity:.8}</style><header>a fixed header</header>"
    "<aside>aside <input value=typed></aside>"
    + _rows(12, lambda i: f"<p>{i} {WORDS * 2}<a href=#>link</a></p>"),
    "sticky": "<style>body{margin:4px}h3{position:sticky;top:0;background:#cde;"
    "margin:3px 0}footer{position:sticky;bottom:0;background:#333;color:#eee}"
    "</style>"
    + _rows(5, lambda i: f"<section><h3>Title {i}</h3><p>{WORDS * 4}</p></section>")
    + "<footer>stuck to the bottom</footer><p>after</p>",
    "table": "<style>th,td{border:1px solid #777;padding:2px;background:#fff}"
    "thead th{position:sticky;top:0;background:#abc}"
    "tbody th{position:sticky;left:0;background:#cba}table{width:520px}</style>"
    "<p>above</p><table><thead><tr><th>one<th>two<th>three</thead><tbody>"
    + _rows(40, lambda i: f"<tr><th>row {i}<td>{i * 3}<td>{WORDS[:20]}")
    + "</tbody></table>"
    + f"<p>{WORDS * 9}</p>",
    "row_group": "<style>thead{position:sticky;top:5px;background:#9c9}"
    "table{border-collapse:collapse;width:200px}td,th{border:2px solid}</style>"
    "<table><thead><tr><th>head<th>more</thead>"
    + _rows(30, lambda i: f"<tr><td>{i}<td>cell")
    + "</table>",
    "backgrounds": "<style>body{margin:8px}div{height:90px;margin:12px 0;"
    "border-radius:14px;border:2px solid}"
    f".a{{background:url(data:image/gif;base64,{GIF}) fixed}}"
    ".b{background:linear-gradient(45deg,#f00,#00f) fixed}"
    ".c{background:radial-gradient(circle,#ff0,#060) center/80px 60px no-repeat "
    "fixed}</style>"
    + _rows(
        5, lambda i: "<div class=a></div><div class=b>text</div><div class=c>more</div>"
    ),
    "masked": "<style>header{position:fixed;top:0;left:0;width:300px;height:40px;"
    "background:#334;mask-image:linear-gradient(90deg,#000,transparent)}"
    "h3{position:sticky;top:0;background:#cde;margin:3px 0;"
    "mask-image:linear-gradient(#000 50%,transparent)}</style><header></header>"
    + _rows(5, lambda i: f"<section><h3>Title {i}</h3><p>{WORDS * 4}</p></section>"),
    "canvas": "<body style='background:linear-gradient(#fff,#88f) fixed'>"
    + _rows(9, lambda i: f"<p>{WORDS * 2}</p>"),
    "transformed": "<style>aside{position:fixed;top:30px;left:60px;width:90px;"
    "background:#9f9;transform:rotate(12deg)}"
    "div{transform:translate(3px,0);border:1px solid}"
    "div b{position:fixed;top:4px}</style><aside>turned<br>box</aside>"
    "<div><b>moves with it</b>"
    + WORDS
    + "</div>"
    + _rows(9, lambda i: f"<p>{WORDS * 2}</p>"),
    "nested": "<style>.s{position:sticky;top:0;background:#eea;height:120px;"
    "overflow:visible}.t{position:sticky;top:18px;background:#aee;height:20px}"
    "nav{position:fixed;top:60px;right:0;height:60px;width:80px;overflow:hidden;"
    "background:#f9c}nav p{position:sticky;top:0;margin:0}"
    ".u{position:sticky;top:30px;opacity:.6;background:#c9f}</style><nav><p>in a "
    "nav</p>text</nav><article style='height:400px'><div class=s>outer"
    "<div style='height:90px'><div class=t>inner</div></div></div></article>"
    + _rows(
        4, lambda i: f"<div><div class=u>see-through {i}</div><p>{WORDS * 4}</p></div>"
    ),
    "clipped": "<style>article{overflow:clip;border:3px solid;height:300px}"
    "h4{position:sticky;top:0;background:#fcc;margin:0}"
    "main{opacity:.7}main i{position:fixed;top:2px;right:2px;background:#ff0}"
    "</style><main><i>fixed in a group</i>"
    + _rows(4, lambda i: f"<article><h4>held {i}</h4><p>{WORDS * 9}</p></article>")
    + "</main>",
}
MOVES = [(0, 40), (0, 40), (0, 3), (0, -17), (0, 131), (25, 0), (-9, 13), (0, 0.4)]
SCALES = [0.5, 0.67, 0.9, 1.0, 1.25, 1.5, 2.0]


def session(body: str, **options) -> PageSession:
    html = f"<!doctype html><title>t</title>{body}".encode()
    return PageSession(
        "about:t",
        200,
        [("Content-Type", "text/html; charset=utf-8")],
        [html],
        **options,
    )


class Shell:
    """Holds a frame's pixels as a window does."""

    def __init__(
        self, page: PageSession, scale: float, size: tuple[int, int] = (WIDTH, HEIGHT)
    ) -> None:
        self.page, self.scale, self.size = page, scale, size
        self.pixels = bytearray()
        self.id = None
        self.moved = 0

    def frame(self, **scroll):
        frame = self.page.frame_pixels(
            *self.size, scale=self.scale, base=self.id, **scroll
        )
        if "moved" in frame:
            apply_moved(self.pixels, frame)
            self.moved += 1
        else:
            self.pixels = bytearray(frame["rgba"])
        self.id = frame["id"]
        return frame

    def check(self, note: str = "") -> None:
        """What is held is what a full paint gives."""
        self.page._drawn = None
        full = self.frame()
        fresh = full["rgba"]
        assert "moved" not in full
        self.page._drawn = None
        assert bytes(self.pixels) == fresh, note

    def scroll(self, dx: float, dy: float, note: str = "") -> None:
        self.page.scroll_by(dx, dy)
        self.frame()
        held, drawn = bytes(self.pixels), self.page._drawn
        self.page._drawn = None
        fresh = self.page.frame_pixels(*self.size, scale=self.scale)
        self.id = fresh["id"]
        where = _first_difference(held, fresh["rgba"], fresh["width"])
        assert where is None, f"{note} {(dx, dy)} at {where}"
        assert drawn is not None


def _first_difference(a: bytes, b: bytes, width: int):
    if a == b:
        return None
    at = next(i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y)
    return at // 4 % width, at // 4 // width


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", list(PAGES))
def test_a_moved_frame_is_a_full_paint(name, scale):
    page = session(PAGES[name])
    shell = Shell(page, scale)
    shell.frame()
    for number, (dx, dy) in enumerate(MOVES * 2):
        shell.scroll(dx, dy, f"step {number}")
    assert shell.moved >= len(MOVES)


@pytest.mark.slow
@pytest.mark.parametrize("scale", [0.5, 0.67, 1.0, 1.5, 2.0])
def test_a_moved_frame_with_system_fonts(scale):
    shell = Shell(session(PAGES["text"], fonts=SystemFontSource()), scale)
    shell.frame()
    for number, (dx, dy) in enumerate(MOVES * 2):
        shell.scroll(dx, dy, f"step {number}")


@pytest.mark.parametrize("scale", [0.5, 0.67, 1.0, 1.5, 2.0])
def test_focus_caret_and_found_words_move_along(scale):
    body = "<p>needle</p><input value=typed>" + PAGES["text"] + "<p>needle</p>"
    page = session(body)
    shell = Shell(page, scale)
    shell.frame()
    page.focus_next()
    page.key("x")
    page.find("Part")
    shell.frame()
    for dy in (40, 40, -30, 5):
        shell.scroll(0, dy)
    page.find("Part")
    shell.frame()
    shell.check("the next match")
    shell.scroll(0, -25)


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_a_selection_moves_along(scale):
    # The highlight is cut to the view, but the frame is still moved.
    page = session(PAGES["text"] + "<textarea>one two three</textarea>")
    shell = Shell(page, scale)
    shell.frame()
    page.select_all()
    shell.frame()
    shell.moved = 0
    for number, dy in enumerate((40, 40, -30, 5, 60)):
        shell.scroll(0, dy, f"step {number}")
    assert shell.moved == 5
    shell.check("the page selection")
    page.clear_selection()
    shell.frame()
    shell.check("no selection")


@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_animated_images_move_and_change(scale):
    page = session(PAGES["images"])
    shell = Shell(page, scale)
    shell.frame()
    for number in range(8):
        result = page.advance_animations(130)
        stride = round(WIDTH * scale) * 4
        for patch in result["patches"]:
            row = patch["width"] * 4
            for line in range(patch["height"]):
                at = (patch["y"] + line) * stride + patch["x"] * 4
                shell.pixels[at : at + row] = patch["rgba"][line * row :][:row]
        if "id" in result:
            shell.id = result["id"]
        if number % 2:
            page.advance_animations(130)  # one the shell never gets
        shell.scroll(0, 23, f"after step {number}")


@pytest.mark.skipif(sys.platform != "linux", reason="no sandbox on this system")
def test_an_engine_process_sends_moved_frames():
    pages = SandboxPages()
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        html = f"<!doctype html><title>t</title>{PAGES['text']}".encode()
        headers = [("Content-Type", "text/html; charset=utf-8")]
        page = pages("about:t", 200, headers, [html], lambda _url: None)
        shell = Shell(page, 2.0)
        shell.frame()
        page.scroll_by(0, 31)
        assert "moved" in shell.frame()
        here = session(PAGES["text"])
        here.scroll_by(0, 31)
        assert (
            bytes(shell.pixels) == here.frame_pixels(WIDTH, HEIGHT, scale=2.0)["rgba"]
        )
        page.close()
    finally:
        pages.close()


def test_only_the_strip_is_sent():
    page = session(PAGES["text"])
    first = page.frame_pixels(WIDTH, HEIGHT)
    page.scroll_by(0, 10)
    frame = page.frame_pixels(WIDTH, HEIGHT, base=first["id"])
    assert frame["moved"] == [0, 10]
    assert frame["rects"] == [[0, 150, WIDTH, 10]]
    assert len(frame["rgba"]) == WIDTH * 10 * 4
    assert frame["damage"] is None
    # Nothing changed: nothing is sent.
    same = page.frame_pixels(WIDTH, HEIGHT, base=frame["id"])
    assert (same["moved"], same["rects"], same["rgba"]) == ([0, 0], [], b"")
    assert same["damage"] == []


@pytest.mark.parametrize(
    "how", ["no base", "stale base", "a jump", "another size", "another scale"]
)
def test_the_whole_frame_is_sent(how):
    page = session(PAGES["text"])
    first = page.frame_pixels(WIDTH, HEIGHT)
    second = page.frame_pixels(WIDTH, HEIGHT, base=first["id"])
    page.scroll_by(0, 900 if how == "a jump" else 10)
    base = {"no base": None, "stale base": first["id"]}.get(how, second["id"])
    width = WIDTH + 8 if how == "another size" else WIDTH
    scale = 2.0 if how == "another scale" else 1.0
    frame = page.frame_pixels(width, HEIGHT, scale=scale, base=base)
    assert "moved" not in frame
    assert len(frame["rgba"]) == frame["width"] * frame["height"] * 4


@pytest.mark.parametrize("dx", [-3, -1, 0, 2, 5])
@pytest.mark.parametrize("dy", [-4, -1, 0, 1, 3])
def test_move_pixels(dx, dy):
    width, height = 7, 6
    old = bytes((i // 4 * 3 + i % 4) % 251 for i in range(width * height * 4))
    pixels = bytearray(old)
    move_pixels(pixels, width, height, dx, dy)
    for y in range(height):
        for x in range(width):
            inside = 0 <= x + dx < width and 0 <= y + dy < height
            at = ((y + dy) * width + x + dx) if inside else y * width + x
            assert pixels[(y * width + x) * 4 :][:4] == old[at * 4 :][:4]
    assert len(pixels) == len(old)


#: A view large enough that what stays is less than half of it.
LARGE = 400, 320
#: These have so much that stays that all is painted.
WHOLE = {"canvas", "backgrounds"}


@pytest.mark.slow
@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", list(STAYS))
def test_scrolling_past_what_stays(name, scale):
    """Forth and back over the page."""
    shell = Shell(session(STAYS[name]), scale, LARGE)
    shell.frame()
    for step, dy in enumerate([1, 11, 23, 3, 37, 61, 89, 144, -55, -7, 200, -301]):
        shell.scroll(0, dy, f"{name} step {step}")
    for step, dx in enumerate([7, 30, -12]):
        shell.scroll(dx, 5, f"{name} across {step}")
    assert shell.moved or name in WHOLE


@pytest.mark.parametrize("name", [name for name in STAYS if name not in WHOLE])
def test_only_parts_are_sent_past_what_stays(name):
    shell = Shell(session(STAYS[name]), 1.0, LARGE)
    shell.frame(scroll_y=40)
    shell.page.scroll_by(0, 6)
    frame = shell.frame()
    assert "moved" in frame
    assert len(frame["rgba"]) <= len(shell.pixels) // 2
    shell.check(name)


def test_an_engine_process_scrolls_past_what_stays():
    pages = SandboxPages()
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        html = f"<!doctype html><title>t</title>{STAYS['table']}".encode()
        headers = [("Content-Type", "text/html; charset=utf-8")]
        page = pages("about:t", 200, headers, [html], lambda _url: None)
        shell = Shell(page, 2.0)
        shell.frame()
        page.scroll_by(0, 31)
        assert "moved" in shell.frame()
        here = session(STAYS["table"])
        here.scroll_by(0, 31)
        assert (
            bytes(shell.pixels) == here.frame_pixels(WIDTH, HEIGHT, scale=2.0)["rgba"]
        )
        page.close()
    finally:
        pages.close()


# Frames that reach past the view (scroll 3, ADR 0051)

MARGINS = (60.0, 100.0, 0.0)


class Wide(Shell):
    """A shell that holds frames with margins, and checks them."""

    def __init__(self, page: PageSession, scale: float, margins=MARGINS) -> None:
        super().__init__(page, scale)
        self.margins = margins
        self.size_held = (0, 0)
        self.grew = 0

    def frame(self, **options):
        options.setdefault("margins", self.margins)
        frame = self.page.frame_pixels(
            *self.size, scale=self.scale, base=self.id, **options
        )
        if "moved" in frame:
            old = tuple(frame.get("from", (frame["width"], frame["height"])))
            assert old == self.size_held
            self.grew += "from" in frame
            self.pixels = apply_moved(self.pixels, frame)
            self.moved += 1
        else:
            self.pixels = bytearray(frame["rgba"])
        self.id, self.size_held = frame["id"], (frame["width"], frame["height"])
        assert len(self.pixels) == frame["width"] * frame["height"] * 4
        return frame

    def check(self, frame: dict, note: str) -> None:
        """What is held is what a full paint of the same frame gives."""
        held, drawn = bytes(self.pixels), self.page._drawn
        self.page._drawn = None
        fresh = self.frame(extend="view" in frame)
        assert (fresh["width"], fresh["height"]) == (frame["width"], frame["height"]), (
            note
        )
        assert fresh.get("view") == frame.get("view"), note
        where = _first_difference(held, fresh["rgba"], fresh["width"])
        assert where is None, f"{note} at {where}"
        assert drawn is not None
        self.id = fresh["id"]


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("name", ["text", "positions", "boxes"])
def test_a_wider_frame_is_a_full_paint(name, scale):
    shell = Wide(session(PAGES[name]), scale)
    first = shell.frame()
    # Painted whole, a frame is only the view until there is time.
    assert "view" not in first
    grown = shell.frame(extend=True)
    assert grown["height"] > first["height"]
    assert grown["view"][3] == first["height"]
    assert "from" in grown
    shell.check(grown, "grown")
    for dx, dy in [(0, 13), (0, 40), (0, -7), (0, 90), (0, -500), (0, 10**6), (0, -30)]:
        shell.page.scroll_by(dx, dy)
        frame = shell.frame()
        shell.check(frame, f"{dy}")
        if "view" not in frame:  # a jump past the frame: drawn again when idle
            shell.check(shell.frame(extend=True), f"{dy} grown")
    assert shell.moved >= 4


def test_a_selection_moves_along_a_wider_frame():
    page = session(PAGES["text"])
    shell = Wide(page, 1.0)
    shell.frame()
    page.select_all()
    shell.frame()
    shell.frame(extend=True)
    page.scroll_by(0, 40)
    frame = shell.frame()
    assert "moved" in frame
    shell.check(frame, "selected")


def test_growing_a_frame_paints_only_the_new_parts():
    shell = Wide(session(PAGES["text"]), 1.0)
    shell.frame()
    grown = shell.frame(extend=True)
    assert (
        sum(w * h for _, _, w, h in grown["rects"])
        < grown["width"] * grown["height"] * 0.6
    )
    assert len(grown["rgba"]) < grown["width"] * grown["height"] * 4 * 0.6


@pytest.mark.skipif(sys.platform != "linux", reason="needs the sandbox")
def test_an_engine_process_sends_wider_frames():
    pages = SandboxPages()
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        html = f"<!doctype html><title>t</title>{PAGES['text']}".encode()
        headers = [("Content-Type", "text/html; charset=utf-8")]
        page = pages("about:t", 200, headers, [html], lambda _url: None)
        shell = Wide(page, 2.0)
        shell.frame()
        assert "from" in shell.frame(extend=True)
        page.scroll_by(0, 30)
        frame = shell.frame()
        assert "moved" in frame
        assert "view" in frame
        page.close()
    finally:
        pages.close()


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_a_cut_extension_leaves_the_frame_to_be_moved(scale):
    cut = []

    def progress(event):
        if cut and event.work == "paint":
            cut.append(event)
            raise ProgressCancelled

    page = session(PAGES["text"], progress=progress)
    shell = Wide(page, scale)
    shell.frame()
    cut.append(True)
    with pytest.raises(ProgressCancelled):
        shell.frame(extend=True)
    assert len(cut) == 2  # it was painting
    cut.clear()
    page.scroll_by(0, 30)
    frame = shell.frame()
    assert "moved" in frame  # from the frame held before the extension
    shell.check(frame, "after a cut extension")
    shell.check(shell.frame(extend=True), "grown after all")
