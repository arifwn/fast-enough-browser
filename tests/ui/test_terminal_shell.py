"""The terminal shell, run on a pseudo-terminal against local pages."""

# ruff: noqa: RUF001 - the angle quotes are the buttons

import base64
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fastenough.renderer import encode_png

pytest.importorskip("termios")

pytestmark = pytest.mark.slow

_SEQUENCE = re.compile(
    r"\x1b(?:\[([0-9;?<>=]*)[ $]?([@-~])|[_P\]].*?(?:\x1b\\|\x07))|([^\x1b]+)",
    re.DOTALL,
)
_COPIED = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x1b\\")


class Terminal:
    """A shell on a pseudo-terminal, and the screen its output draws."""

    def __init__(self, pty, *arguments, replies=b"", env_extra=None, code=None):
        self.pty = pty
        env = dict(os.environ, TERM="xterm", NO_COLOR="1", HOME="/nonexistent")
        for name in ("TMUX", "TERM_PROGRAM", "COLORTERM"):
            env.pop(name, None)
        env.pop("FASTENOUGH_COLOR_SCHEME", None)
        env["LC_ALL"] = "C.UTF-8"  # the glyphs of the bar
        env.update(env_extra or {})
        self.before = pty.attributes()
        self.child = subprocess.Popen(
            [
                sys.executable,
                *(("-m", "fastenough.browser") if code is None else ("-c", code)),
                "--shell",
                "terminal",
                *arguments,
            ],
            stdin=pty.slave,
            stdout=pty.slave,
            stderr=subprocess.PIPE,
            env=env,
        )
        pty.read_until(b"\x1b[c", timeout=30)
        # The device attributes end the answers; a test may give its own.
        end = b"" if replies.endswith(b"c") else b"\x1b[?62c"
        pty.send(replies + end)

    def lines(self):
        rows, columns = 60, 200
        screen = [[" "] * columns for _ in range(rows)]
        row = column = 0
        text = self.pty.data.decode("utf-8", "replace")
        for match in _SEQUENCE.finditer(text):
            parameters, final, plain = match.groups()
            if plain is not None:
                for char in plain:
                    if char >= " " and row < rows and column < columns:
                        screen[row][column] = char
                        column += 1
            elif final == "H":
                numbers = [int(n or 1) for n in parameters.split(";")]
                row, column = [*numbers, 1, 1][:2]
                row, column = row - 1, column - 1
            elif final == "G":
                column = int(parameters or 1) - 1
            elif final == "J":
                screen = [[" "] * columns for _ in range(rows)]
            elif final == "K":
                screen[row] = [" "] * columns
        return ["".join(line).rstrip() for line in screen]

    def text(self):
        return "\n".join(self.lines())

    def wait(self, *wanted, gone=(), timeout=20.0):
        deadline = time.monotonic() + timeout
        while True:
            self.pty.read()
            shown = self.text()
            if all(w in shown for w in wanted) and not any(g in shown for g in gone):
                return shown
            assert time.monotonic() < deadline, f"{wanted} not shown:\n{shown}"
            assert self.child.poll() is None, self.child.stderr.read().decode()

    def keys(self, *keys):
        for key in keys:
            self.pty.send(key.encode() if isinstance(key, str) else key)
            time.sleep(0.05)
            self.pty.read()

    def copied(self, key):
        """The text ``key`` copies."""
        mark = len(self.pty.data)
        self.keys(key)
        self.pty.read_until(b"\x1b]52;c;", start=mark)
        deadline = time.monotonic() + 5
        while not (found := _COPIED.search(self.pty.data, mark)):
            self.pty.read()
            assert time.monotonic() < deadline
        return base64.b64decode(found[1]).decode()

    def resize(self, rows, columns):
        self.pty.resize(rows, columns)
        self.child.send_signal(signal.SIGWINCH)

    def quit(self):
        self.keys("q")
        deadline = time.monotonic() + 20
        while self.child.poll() is None:
            self.pty.read()
            assert time.monotonic() < deadline, "did not quit"
        self.pty.read()
        assert self.child.returncode == 0, self.child.stderr.read().decode()
        assert self.pty.attributes() == self.before
        assert self.pty.data.rfind(b"\x1b[?1049l") > self.pty.data.rfind(b"\x1b[?1049h")


ENTER, TAB, ESCAPE, BACKSPACE = "\r", "\t", "\x1b", "\x7f"
CTRL_Y = "\x19"
PAGE_DOWN, END, HOME, FORWARD = "\x1b[6~", "\x1b[F", "\x1b[H", "\x1b[1;3C"
LEFT, RIGHT = "\x1b[D", "\x1b[C"


@pytest.fixture
def terminal(pty_factory):
    made = []

    def start(*arguments, rows=12, columns=60, **options):
        made.append(Terminal(pty_factory(rows, columns), *arguments, **options))
        return made[-1]

    yield start
    for one in made:
        if one.child.poll() is None:
            one.child.kill()
        one.child.wait()
        one.child.stderr.close()


@pytest.fixture
def pages(tmp_path):
    first = "".join(f"<p>line {n}</p>" for n in range(40))
    (tmp_path / "a.html").write_text(
        f"<title>First page</title><p>Go <a href=b.html>onward</a></p>{first}"
    )
    (tmp_path / "b.html").write_text("<title>Second page</title><p>Arrived at two")
    return tmp_path


def test_scroll_follow_history_find_and_resize(terminal, pages):
    shell = terminal(str(pages / "a.html"))
    shell.wait("a.html", "Go onward", "line 1", "First page")
    shell.keys(PAGE_DOWN)
    shell.wait("line 6", gone=["Go onward"])
    shell.keys(END)
    shell.wait("line 39")
    shell.keys(HOME, "j", "k")
    shell.wait("Go onward")
    shell.keys(TAB)
    shell.wait("/b.html")
    shell.keys(ENTER)
    shell.wait("Arrived at two", "Second page")
    shell.keys(BACKSPACE)
    shell.wait("Go onward", "First page", gone=["Arrived"])
    shell.keys(FORWARD)
    shell.wait("Arrived at two")
    shell.keys(BACKSPACE, "/", "line 30", ENTER)
    shell.wait("line 30", "match 1 of 1")
    shell.keys("/", "nowhere", ENTER)
    shell.wait("not found")
    shell.keys("?")
    shell.wait("Help (q to close)", "edit the address")
    shell.keys("q", HOME)
    shell.resize(30, 40)
    shell.wait("line 12")
    shell.keys("g", "\x15", str(pages / "b.html"), ENTER)
    shell.wait("Arrived at two")
    shell.keys("g", "\x15", "not a file", ENTER)
    shell.wait("no such file")
    shell.quit()


@pytest.mark.parametrize(
    ("replies", "picture"),
    [(b"\x1b_Gi=31;OK\x1b\\", b"\x1b_G"), (b"\x1b[6;16;8t\x1b[?62;4c", b"\x1bP")],
    ids=["kitty", "sixel"],
)
@pytest.mark.slow
def test_scrolling_in_pixel_mode(terminal, pages, replies, picture):
    shell = terminal("--pixels", str(pages / "a.html"), replies=replies)
    shell.wait("a.html", "First page")
    shell.pty.read_until(picture)
    time.sleep(1.0)
    shell.pty.read()
    mark = len(shell.pty.data)
    shell.keys(PAGE_DOWN)
    # The view is sent again, as another picture.
    shell.pty.read_until(picture, start=mark, timeout=30)
    shell.quit()


def test_a_click_follows_a_link(terminal, pages):
    shell = terminal(str(pages / "a.html"))
    screen = shell.wait("onward").split("\n")
    row = next(n for n, line in enumerate(screen) if "onward" in line)
    column = screen[row].index("onward") + 1
    shell.keys(f"\x1b[<0;{column + 1};{row + 1}M", f"\x1b[<0;{column + 1};{row + 1}m")
    shell.wait("Arrived at two")
    shell.quit()


def test_fill_in_a_form_and_submit_it(terminal, server):
    html = ("Content-Type", "text/html")
    server.reply(
        "/",
        b"<title>Form</title><form action=/sent method=post>"
        b"<p>Name <input name=who><p><input type=checkbox name=ok> agree"
        b"<p><select name=size><option>small<option>large</select>"
        b"<p><textarea name=note></textarea><p><button>Send it</button></form>",
        headers=[html],
    )
    server.reply("/sent", b"<title>Sent</title><p>Thank you", headers=[html])
    shell = terminal("--no-sandbox", server.url + "/", rows=20)
    shell.wait("Send it", "unsandboxed")
    shell.keys(TAB, "Ann q", BACKSPACE, BACKSPACE)
    shell.wait("Ann")
    shell.keys(TAB, " ", TAB, ENTER)
    shell.wait("large")
    shell.keys("j", ENTER, TAB, "one", ENTER, "two", TAB, ENTER)
    shell.wait("Thank you")
    method, path, _, body = server.requests[-1]
    assert (method, path) == ("POST", "/sent")
    assert body == b"who=Ann&ok=on&size=large&note=one%0D%0Atwo"
    shell.quit()


@pytest.mark.skipif(sys.platform == "linux", reason="Linux has a sandbox")
def test_web_pages_are_refused_without_the_flag(terminal, server):
    server.reply("/", b"<p>secret", headers=[("Content-Type", "text/html")])
    shell = terminal(server.url + "/", columns=80)
    shell.wait("Web pages are refused", "--no-sandbox")
    assert not server.requests
    shell.quit()


@pytest.mark.skipif(sys.platform != "linux", reason="no sandbox here")
def test_web_pages_open_in_the_sandbox(terminal, server):
    server.reply(
        "/", b"<p>secret <input value=ab>", headers=[("Content-Type", "text/html")]
    )
    shell = terminal(server.url + "/", columns=80)
    shell.wait("secret")
    shell.keys(TAB, "cd")
    shell.wait("abcd")
    assert "unsandboxed" not in shell.text()
    shell.keys(ESCAPE)
    shell.quit()


def test_stop_during_a_slow_response(terminal, server):
    server.drip("/slow", b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n", b"x ")
    shell = terminal("--no-sandbox", server.url + "/slow")
    shell.wait("loading")
    shell.keys(ESCAPE)
    shell.wait("stopped", timeout=5)
    shell.quit()


@pytest.mark.parametrize("key", [ESCAPE, "\x03"])
def test_stop_while_the_page_is_laid_out(terminal, tmp_path, key):
    big = tmp_path / "big.html"
    big.write_text("<div><p>some <b>bold</b> words</p></div>" * 20_000)
    shell = terminal(str(big))
    shell.wait("reading the page")
    started = time.monotonic()
    shell.keys(key)
    shell.wait("stopped", timeout=10)
    assert time.monotonic() - started < 3
    shell.quit()


def test_images_and_pixel_mode(terminal, tmp_path):
    from fastenough.renderer.images import encode_png

    red = bytes((255, 0, 0, 255)) * (32 * 32)
    (tmp_path / "red.png").write_bytes(encode_png(32, 32, red))
    (tmp_path / "a.html").write_text("<p>Picture<p><img src=red.png alt=red>")
    shell = terminal(str(tmp_path / "a.html"), replies=b"\x1b_Gi=31;OK\x1b\\")
    shell.wait("Picture")
    shell.pty.read_until(b"a=p,i=1,c=4,r=2")
    mark = len(shell.pty.data)
    shell.keys("p")
    # The page as pixels: a picture for each row of cells.
    shell.pty.read_until(b"a=p,i=2,c=60,r=1,", start=mark)
    shell.wait("a.html", gone=["Picture"])
    shell.keys("p")
    shell.wait("Picture")
    shell.quit()


def test_sigterm_restores_the_terminal(terminal, pages):
    shell = terminal(str(pages / "a.html"))
    shell.wait("onward")
    shell.child.send_signal(signal.SIGTERM)
    deadline = time.monotonic() + 20
    while shell.child.poll() is None:
        shell.pty.read()
        assert time.monotonic() < deadline
    assert shell.pty.attributes() == shell.before


def _paste(text):
    return f"\x1b[200~{text}\x1b[201~"


def test_paste_into_fields(terminal, tmp_path):
    (tmp_path / "f.html").write_text(
        "<title>Fields</title><p><input><p><textarea></textarea><p><a href=x>end</a>"
    )
    shell = terminal(str(tmp_path / "f.html"), rows=20)
    shell.wait("Fields")
    shell.keys(TAB, _paste("a\r\nb\tc\x1b\x07\nd\n"))
    shell.wait("a b c d")
    assert shell.copied(CTRL_Y) == "a b c d"
    shell.keys(TAB, _paste("one\r\ntwo\rthree\tfour\x1b[31m\x00"))
    shell.wait("three")
    assert shell.copied(CTRL_Y) == "one\ntwo\nthree\tfour[31m"
    shell.keys(TAB)  # to the link, where q quits again
    shell.quit()


def test_paste_with_no_field_focused(terminal, pages):
    shell = terminal(str(pages / "a.html"))
    shell.wait("onward")
    # None of it is a command: not q to quit, not g, not Enter.
    shell.keys(_paste("q\ng\n/"))
    shell.keys(TAB, _paste("q\n"))
    shell.wait("b.html", "onward", gone=["Arrived"])
    shell.keys("?", _paste("q"))
    shell.wait("Help (q to close)", "edit the address")


SCHEME_PAGE = (
    "<title>Scheme</title><style>:root{color-scheme: light dark}"
    "p::after{content: ' day'}"
    "@media (prefers-color-scheme: dark){p::after{content: ' night'}}</style>"
    "<p>It is</p>"
)
DARK_TERMINAL = b"\x1b]11;rgb:1e1e/1e1e/1e1e\x1b\\"
LIGHT_TERMINAL = b"\x1b]11;rgb:ffff/ffff/ffff\x07"


@pytest.fixture
def scheme_page(tmp_path):
    path = tmp_path / "scheme.html"
    path.write_text(SCHEME_PAGE)
    return str(path)


@pytest.mark.parametrize(
    ("arguments", "env", "replies", "shown"),
    [
        ((), {}, DARK_TERMINAL, "It is day"),
        (("--color-scheme", "dark"), {}, b"", "It is night"),
        (("--color-scheme", "terminal"), {}, DARK_TERMINAL, "It is night"),
        (("--color-scheme", "terminal"), {}, LIGHT_TERMINAL, "It is day"),
        (("--color-scheme", "terminal"), {}, b"", "It is day"),
        ((), {"FASTENOUGH_COLOR_SCHEME": "dark"}, b"", "It is night"),
        (
            ("--color-scheme", "light"),
            {"FASTENOUGH_COLOR_SCHEME": "dark"},
            b"",
            "It is day",
        ),
    ],
)
def test_color_scheme(terminal, scheme_page, arguments, env, replies, shown):
    shell = terminal(*arguments, scheme_page, env_extra=env, replies=replies)
    shell.wait(shown)
    shell.quit()


def test_the_key_switches_the_color_scheme(terminal, scheme_page, tmp_path):
    other = tmp_path / "other.html"
    other.write_text(SCHEME_PAGE.replace("It is", "Then it is"))
    shell = terminal(scheme_page, rows=40)
    shell.wait("It is day")
    shell.keys("d")
    shell.wait("It is night", "dark color scheme")
    # The following pages get it too.
    shell.keys("g", "\x15", str(other), ENTER)
    shell.wait("Then it is night")
    shell.keys("d")
    shell.wait("Then it is day", "light color scheme")
    shell.keys("?")
    shell.wait("light or dark color scheme")
    shell.keys("q")
    shell.quit()


def test_paste_into_the_address_and_find_bars(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=120)
    shell.wait("onward")
    shell.keys("/", _paste("line\r\n30\n"), ENTER)
    shell.wait("line 30", "match 1 of 1")
    path = str(pages / "b.html")
    # A wrapped address is joined again.
    shell.keys("g", "\x15", _paste(f"{path[:5]}\r\n{path[5:]}\n\x07"), ENTER)
    shell.wait("Arrived at two")
    shell.quit()


def test_copy_the_link_and_the_page(terminal, pages):
    shell = terminal(str(pages / "a.html"))
    shell.wait("onward")
    page, link = (pages / "a.html").as_uri(), (pages / "b.html").as_uri()
    assert shell.copied("y") == page
    shell.wait("copied the page's address")
    shell.keys(TAB)
    assert shell.copied("y") == link
    shell.wait("copied the link's address")
    assert shell.copied("Y") == page
    shell.keys(CTRL_Y)
    shell.wait("no text field")
    shell.keys(ESCAPE)
    screen = shell.wait("onward").split("\n")
    row = next(n for n, line in enumerate(screen) if "onward" in line)
    column = screen[row].index("onward") + 1
    shell.keys(f"\x1b[<35;{column + 1};{row + 1}M")
    shell.wait("b.html")
    assert shell.copied("y") == link
    shell.quit()


def test_copy_a_field_and_type_the_keys_in_it(terminal, tmp_path):
    (tmp_path / "f.html").write_text(
        "<title>Fields</title><p><input><p><input type=password>"
    )
    shell = terminal(str(tmp_path / "f.html"))
    shell.wait("Fields")
    shell.keys(TAB, CTRL_Y)
    shell.wait("nothing to copy")
    shell.keys("yY", "\x0c", "yY", ESCAPE)
    time.sleep(0.2)  # a lone Escape is told from a sequence by waiting
    shell.pty.read()
    assert b"\x1b]52;" not in shell.pty.data
    assert shell.copied(CTRL_Y) == "yY"
    shell.wait("copied the field's text")
    shell.keys(TAB, "secret", CTRL_Y)
    shell.wait("a password is not copied")
    shell.keys(TAB, ESCAPE)
    time.sleep(0.2)
    mark = len(shell.pty.data)
    shell.keys("/", "yY", ENTER)
    shell.wait("not found")
    assert b"\x1b]52;" not in shell.pty.data[mark:]


def test_colors_terminal_keeps_the_terminals_background(terminal, scheme_page):
    env = {"NO_COLOR": "", "COLORTERM": "truecolor"}
    white = b"48;2;255;255;255"
    shell = terminal(scheme_page, env_extra=env)
    shell.wait("It is day")
    assert white in shell.pty.data
    shell.quit()
    shell = terminal(
        "--colors", "terminal", scheme_page, env_extra=env, replies=DARK_TERMINAL
    )
    shell.wait("It is day")
    assert white not in shell.pty.data
    shell.keys("d")
    shell.wait("It is night")
    assert b"48;2;18;18;18" not in shell.pty.data
    shell.quit()


def test_a_coloured_box_at_the_bottom_is_not_the_canvas(terminal, tmp_path):
    path = tmp_path / "long.html"
    path.write_text(
        "<body style='margin:0'><p>top</p>"
        "<div style='background:#c00000;height:800px'>red</div>"
    )
    shell = terminal(
        "--colors",
        "terminal",
        str(path),
        env_extra={"NO_COLOR": "", "COLORTERM": "truecolor"},
        replies=DARK_TERMINAL,
    )
    shell.wait("top", "red")
    assert b"48;2;192;0;0" in shell.pty.data
    # Now the box covers the whole view, the last row included.
    shell.keys(PAGE_DOWN)
    shell.wait(gone=["top"])
    mark = len(shell.pty.data)
    shell.resize(14, 60)  # draws every line again
    deadline = time.monotonic() + 20
    while b"48;2;192;0;0" not in shell.pty.data[mark:]:
        shell.pty.read()
        assert time.monotonic() < deadline, "the box lost its colour"
    shell.quit()


def test_the_key_during_a_load_reaches_the_new_page(terminal):
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow.css":
                release.wait(30)
                body, kind = b"p { margin: 0 }", "text/css"
            else:
                body = b"<link rel=stylesheet href=slow.css>" + SCHEME_PAGE.encode()
                kind = "text/html"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        shell = terminal(f"http://127.0.0.1:{server.server_port}/")
        shell.wait("loading")
        shell.keys("d")
        shell.wait("dark color scheme")
        release.set()
        shell.wait("It is night")
        shell.quit()
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()


def _states(shell, seconds):
    """The different screens shown over ``seconds``."""
    seen = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        shell.pty.read()
        shown = shell.text()
        if shown not in seen:
            seen.append(shown)
        time.sleep(0.02)
    return seen


def _animated_page(tmp_path, make_gif, **options):
    # Red, then nothing: they differ in every way of drawing cells.
    (tmp_path / "anim.gif").write_bytes(make_gif(32, 32, [0, 3], delays=30, **options))
    (tmp_path / "a.html").write_text("<p>Moving<p><img src=anim.gif alt=gif>")
    return str(tmp_path / "a.html")


def test_an_animated_gif_plays_and_pauses(terminal, tmp_path, make_gif):
    shell = terminal(_animated_page(tmp_path, make_gif), rows=12)
    shell.wait("Moving")
    mark = len(shell.pty.data)
    assert len(_states(shell, 1.5)) >= 2
    # Steps write the image's rows, not the page again.
    written = shell.pty.data[mark:]
    assert written
    assert b"Moving" not in written
    assert b"\x1b[2J" not in written
    shell.keys("a")
    shell.wait("animations paused")
    time.sleep(0.5)
    shell.pty.read()
    mark = len(shell.pty.data)
    time.sleep(1.0)
    shell.pty.read()
    assert len(shell.pty.data) == mark
    shell.keys("a")
    shell.wait("animations resumed")
    assert len(_states(shell, 1.5)) >= 2
    shell.quit()


def test_an_animation_that_is_over_stops_writing(terminal, tmp_path, make_gif):
    shell = terminal(_animated_page(tmp_path, make_gif, loops=None), rows=12)
    shell.wait("Moving")
    time.sleep(1.5)
    shell.pty.read()
    mark = len(shell.pty.data)
    time.sleep(1.0)
    shell.pty.read()
    assert len(shell.pty.data) == mark
    shell.quit()


def test_animation_frames_replace_each_other_in_kitty(terminal, tmp_path, make_gif):
    shell = terminal(_animated_page(tmp_path, make_gif), replies=b"\x1b_Gi=31;OK\x1b\\")
    shell.wait("Moving")
    shell.pty.read_until(b"a=p,i=1,c=4,r=2")
    # Cell mode: the next frame is placed, then the old one deleted.
    shell.pty.read_until(b"a=p,i=2,c=4,r=2")
    shell.pty.read_until(b"a=d,d=I,i=1,")
    mark = len(shell.pty.data)
    shell.keys("p")
    shell.pty.read_until(b"c=60,r=1,", start=mark)
    time.sleep(1.5)
    shell.pty.read()
    mark = len(shell.pty.data)
    time.sleep(1.5)
    shell.pty.read()
    written = shell.pty.data[mark:]
    # Only the cells of the image are sent again: never the page's picture,
    # and nothing is cleared.
    assert re.search(rb"a=p,i=\d+,c=[1-6],r=[1-4]", written), written[:500]
    assert b"c=60,r=1," not in written
    assert b"\x1b[2J" not in written
    assert b"a=d,d=a," not in written
    assert len(written) < 20_000
    shell.quit()


def test_a_key_does_not_wait_for_a_long_decode(terminal, tmp_path, make_gif):
    # About two seconds of pure Python decoding.
    frames = [n % 2 for n in range(24)]
    (tmp_path / "big.gif").write_bytes(make_gif(300, 300, frames, delays=10))
    lines = "".join(f"<p>line {n}</p>" for n in range(40))
    (tmp_path / "a.html").write_text(
        f"<p>Top</p><img src=big.gif width=64 height=32>{lines}"
    )
    shell = terminal(str(tmp_path / "a.html"), rows=12)
    shell.wait("Top")
    shell.wait("decoding")
    started = time.monotonic()
    shell.keys("j", "j", "j")
    shell.wait(gone=["Top"], timeout=5)
    assert time.monotonic() - started < 1.0
    shell.quit()


# Tabs

CTRL_T, CTRL_W = "\x14", "\x17"
NEXT, PREVIOUS = "\x1b[6;5~", "\x1b[5;5~"
CTRL_ENTER = "\x1b[13;5u"


def _alt(digit):
    return f"\x1b{digit}"


def _engines(pid):
    """The living engine processes under ``pid``."""
    found = []
    for task in os.listdir(f"/proc/{pid}/task"):
        with open(f"/proc/{pid}/task/{task}/children") as file:
            for child in map(int, file.read().split()):
                if _alive(child):
                    found.append(child)
    return found


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as file:
            return file.read().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


def _wait_for(shell, condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        shell.pty.read()
        assert time.monotonic() < deadline, shell.text()


def _click(shell, text, *, row=None, button=0, offset=0):
    """Press and release on the first ``text`` shown."""
    lines = shell.text().split("\n")
    if row is None:
        row = next(n for n, line in enumerate(lines) if text in line)
    column = lines[row].index(text) + offset
    at = f"{button};{column + 1};{row + 1}"
    shell.keys(f"\x1b[<{at}M", f"\x1b[<{at}m")


def test_two_pages_in_two_tabs(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=80)
    shell.wait("Go onward")
    assert "1 First page" not in shell.text()  # one tab takes no row
    shell.keys(CTRL_T)
    shell.wait("2 New tab")
    shell.keys(str(pages / "b.html"), ENTER)
    screen = shell.wait("Arrived at two", "2 Second page")
    assert "1 First page" in screen.split("\n")[1]
    for key, wanted in (
        (_alt(1), "Go onward"),
        (_alt(9), "Arrived"),
        ("[", "Go onward"),
        ("]", "Arrived"),
        (PREVIOUS, "Go onward"),
        (NEXT, "Arrived"),
    ):
        shell.keys(key)
        shell.wait(wanted)
    # Scrolled where it was left.
    shell.keys(_alt(1), PAGE_DOWN)
    shell.wait("line 3", gone=["Go onward"])
    shell.keys(_alt(2), _alt(1))
    shell.wait("line 3", gone=["Go onward", "Arrived"])
    _click(shell, "2 Second", row=1)
    shell.wait("Arrived at two")
    _click(shell, "✕", row=1)  # the first tab's
    shell.wait("Arrived at two", gone=["1 First page", "2 Second"])
    shell.keys(CTRL_T)
    shell.wait("2 New tab")
    _click(shell, "+", row=1)
    shell.wait("3 New tab")
    shell.keys(CTRL_W)  # nothing is typed yet: the tab closes
    shell.wait("2 New tab", gone=["3 New tab"])
    _click(shell, "2 New", row=1, button=1)
    shell.wait("Arrived at two", gone=["2 New tab"])
    shell.keys(CTRL_W)  # the last tab: quits
    _wait_for(shell, lambda: shell.child.poll() is not None)
    assert shell.child.returncode == 0
    assert shell.pty.attributes() == shell.before


def test_links_that_open_tabs(terminal, tmp_path):
    (tmp_path / "a.html").write_text(
        "<title>Links</title><p><a href=b.html target=_blank>blank</a>"
        "<p><a href=c.html>plain</a>"
    )
    (tmp_path / "b.html").write_text("<title>Bee</title><p>the bee page")
    (tmp_path / "c.html").write_text("<title>Sea</title><p>the sea page")
    shell = terminal(str(tmp_path / "a.html"), columns=80)
    shell.wait("blank", "plain")
    _click(shell, "blank", offset=1)
    shell.wait("the bee page", "1 Links", "2 Bee")
    shell.keys(_alt(1))
    shell.wait("plain")
    _click(shell, "plain", button=1, offset=1)  # in the background
    shell.wait("opened in a new tab", "3 Sea", "plain")
    shell.keys(TAB, CTRL_ENTER)
    shell.wait("4 Sea", "plain")
    shell.keys(_alt(3))
    shell.wait("the sea page")
    shell.quit()


@pytest.mark.skipif(sys.platform != "linux", reason="no sandbox here")
def test_closing_tabs_leaves_no_engine(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=80)
    shell.wait("Go onward")
    first = _engines(shell.child.pid)
    assert len(first) == 1
    shell.keys(CTRL_T, str(pages / "b.html"), ENTER)
    shell.wait("Arrived at two")
    two = _engines(shell.child.pid)
    assert len(two) == 2
    shell.keys(CTRL_W)
    shell.wait("Go onward", gone=["2 Second"])
    _wait_for(shell, lambda: len(_engines(shell.child.pid)) == 1)
    shell.keys(CTRL_T, str(pages / "b.html"), ENTER)
    shell.wait("Arrived at two")
    last = _engines(shell.child.pid)
    shell.quit()
    _wait_for(shell, lambda: not any(map(_alive, [*two, *last])))


def test_a_background_tab_finishes_loading(terminal, server, pages):
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"<title>Fine</title><p>it came at last"
            if self.path == "/":
                body = b"<title>Start</title><p><a href=slow>slow one</a>"
            else:
                release.wait(30)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=web.serve_forever)
    thread.start()
    try:
        url = f"http://127.0.0.1:{web.server_port}/"
        shell = terminal("--no-sandbox", url, columns=80)
        shell.wait("slow one")
        shell.keys(TAB, CTRL_ENTER)
        shell.wait("2 ↻ slow", "slow one")
        release.set()
        shell.wait("2 Fine", "slow one")  # still the first tab's page
        assert "it came at last" not in shell.text()
        shell.keys("]")
        shell.wait("it came at last")
        shell.quit()
    finally:
        release.set()
        web.shutdown()
        web.server_close()
        thread.join()


def test_there_are_at_most_32_tabs(terminal):
    shell = terminal(columns=80)
    shell.wait("Press g")
    shell.keys(*[CTRL_T] * 31)
    shell.wait("32 Ne")
    shell.keys(CTRL_T)
    shell.wait("no more than 32 tabs")
    assert "33" not in shell.text()
    if sys.platform == "linux":  # empty tabs have no engine but the spare
        assert len(_engines(shell.child.pid)) <= 1
    shell.keys(ESCAPE)
    time.sleep(0.2)
    shell.pty.read()
    shell.quit()


# The navigation bar and the menu

F10 = "\x1b[21~"


def _bar(shell):
    return shell.text().split("\n")[0]


def test_the_bar_by_keys_and_clicks(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=80)
    shell.wait("Go onward")
    assert _bar(shell).startswith(" ‹ › ↻  file://")
    assert _bar(shell).endswith("⋮")
    shell.keys(TAB, ENTER)
    shell.wait("Arrived at two")
    _click(shell, "‹", row=0)
    shell.wait("Go onward", gone=["Arrived"])
    _click(shell, "›", row=0)
    shell.wait("Arrived at two")
    shell.keys(BACKSPACE)
    shell.wait("Go onward")
    (pages / "a.html").write_text("<p>Changed once")
    _click(shell, "↻", row=0)
    shell.wait("Changed once")
    (pages / "a.html").write_text("<p>Changed twice")
    shell.keys("r")
    shell.wait("Changed twice")
    shell.quit()


@pytest.mark.parametrize("where", ["head", "tail"])
def test_a_click_in_the_address_puts_the_caret_there(terminal, pages, where):
    shell = terminal(str(pages / "a.html"), columns=40)
    shell.wait("Go onward")
    shown = _bar(shell)
    assert "…" in shown
    column = shown.index("file") if where == "head" else shown.index("a.html")
    at = f"0;{column + 1};1"
    shell.keys(f"\x1b[<{at}M", f"\x1b[<{at}m")
    shell.keys("Z")
    wanted = "Zfile://" if where == "head" else "Za.html"
    shell.wait(wanted)
    shell.keys(ESCAPE)
    time.sleep(0.2)
    shell.pty.read()
    shell.quit()


def test_the_menu_by_keys_and_mouse(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=80, rows=24)
    shell.wait("Go onward")
    shell.keys("m")
    shell.wait("New tab", "Ctrl+T", "Close tab", "Find in page", "Quit")
    assert "pixels" not in shell.text()  # this terminal has no images
    shell.keys(ESCAPE)
    shell.wait(gone=["New tab"])
    shell.keys(F10, ENTER)  # the first item
    shell.wait("2 New tab")
    shell.keys(ESCAPE)
    time.sleep(0.2)
    shell.keys(CTRL_W)
    shell.wait("Go onward", gone=["2 New tab"])
    _click(shell, "⋮", row=0)
    shell.wait("Find in page")
    _click(shell, "Find in page")
    shell.wait(gone=["Find in page"])
    shell.keys("line 30", ENTER)
    shell.wait("match 1 of 1")
    _click(shell, "⋮", row=0)
    shell.wait("Help")
    _click(shell, "⋮", row=0)  # a second click closes it
    shell.wait(gone=["Find in page"])
    shell.keys("m", "j", "j", "j", "j", ENTER)  # copy the address
    shell.wait("copied the page's address")
    shell.keys("m")
    shell.wait("Quit")
    _click(shell, "Quit")
    _wait_for(shell, lambda: shell.child.poll() is not None)
    assert shell.child.returncode == 0


def test_the_menus_settings_by_keys_and_clicks(terminal, pages):
    shell = terminal(str(pages / "a.html"), columns=80, rows=24)
    shell.wait("Go onward")
    shell.keys("m", END, RIGHT)
    shell.wait("✓ Play", "Pause")
    shell.keys(LEFT)
    shell.wait("Animations", gone=["✓ Play"])
    shell.keys("k", "k", "k", ENTER)  # the color scheme
    shell.wait("✓ Light", "Follow terminal")
    shell.keys("j", ENTER)
    shell.wait("dark color scheme", gone=["Follow terminal"])
    _click(shell, "⋮", row=0)
    _click(shell, "Images")
    shell.wait("needs image support", "✓ ASCII")  # NO_COLOR
    _click(shell, "‹ Images")
    shell.wait("Color depth")
    _click(shell, "Images")
    _click(shell, "Braille")
    shell.wait("images: braille", gone=["Half blocks"])
    shell.keys("m", ESCAPE)
    shell.wait(gone=["Color depth"])
    shell.quit()


def test_a_locale_without_utf8_has_ascii_buttons(terminal, pages):
    shell = terminal(
        str(pages / "a.html"), columns=80, env_extra={"LC_ALL": "", "LANG": "C"}
    )
    shell.wait("Go onward")
    assert _bar(shell).startswith(" < > R  file://")
    assert _bar(shell).endswith("=")
    shell.quit()


def test_a_click_on_stop_while_the_page_is_laid_out(terminal, tmp_path):
    big = tmp_path / "big.html"
    big.write_text("<div><p>some <b>bold</b> words</p></div>" * 20_000)
    shell = terminal(str(big))
    shell.wait("reading the page", "✕")
    _click(shell, "✕", row=0)
    shell.wait("stopped", timeout=10)
    shell.quit()


def test_a_web_page_opens_no_local_file_in_a_new_tab(terminal, server, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("the secret")
    server.reply(
        "/",
        f"<p><a href='{secret.as_uri()}' target=_blank>steal</a>".encode(),
        headers=[("Content-Type", "text/html")],
    )
    shell = terminal("--no-sandbox", server.url + "/", columns=80)
    shell.wait("steal")
    shell.keys(TAB, CTRL_ENTER)
    shell.wait("2 ")
    shell.keys("]")
    shell.wait("only a local file may open this")
    shell.keys("[", ENTER)
    shell.wait("3 ", "only a local file may open this")
    assert "the secret" not in shell.text()
    shell.quit()


def test_reload_does_not_stop_a_background_tabs_load(terminal, tmp_path):
    (tmp_path / "big.html").write_text(
        "<title>Big</title>" + "<div><p>some <b>bold</b> words</p></div>" * 20_000
    )
    first = tmp_path / "a.html"
    first.write_text("<p><a href=big.html>large</a><p>before")
    shell = terminal(str(first), columns=80)
    shell.wait("before")
    first.write_text("<p><a href=big.html>large</a><p>after")
    shell.keys(TAB, CTRL_ENTER)
    shell.wait("tab 2: reading the page")
    _click(shell, "↻", row=0)
    shell.wait("after", "2 Big", timeout=60)
    assert "stopped" not in shell.text()
    shell.quit()


def test_closing_a_tab_that_is_loading(terminal, pages):
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"<title>Start</title><p><a href=slow>slow one</a><p>more"
            if self.path != "/":
                release.wait(30)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass

    web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=web.serve_forever)
    thread.start()
    try:
        url = f"http://127.0.0.1:{web.server_port}/"
        shell = terminal("--no-sandbox", url, columns=80)
        shell.wait("slow one")
        shell.keys(TAB, CTRL_ENTER)
        shell.wait("2 ↻ slow")
        started = time.monotonic()
        _click(shell, "2 ↻ slow", row=1, button=1)
        shell.wait("slow one", gone=["2 ↻"])
        shell.keys("?")
        shell.wait("Help (q to close)")
        assert time.monotonic() - started < 2.0
        shell.keys("q")
        shell.quit()
    finally:
        release.set()
        web.shutdown()
        web.server_close()
        thread.join()


def test_a_short_address_in_the_address_bar(terminal, server, pages):
    server.reply(
        "/", b"<p>Reached without a scheme", headers=[("Content-Type", "text/html")]
    )
    shell = terminal(str(pages / "a.html"))
    shell.wait("onward")
    shell.keys("g", "\x15", server.url.removeprefix("http://"), ENTER)
    shell.wait("Reached without a scheme")
    shell.quit()


def test_downloads(terminal, server, tmp_path):
    folder = tmp_path / "Downloads"
    html = ("Content-Type", "text/html")
    server.reply(
        "/",
        b"<title>Files</title><p><a href=notes.html download=notes.txt>Take notes</a>"
        b"<p><a href=/slow.zip>Slow one</a><p><a href=/next>Elsewhere</a>",
        headers=[html],
    )
    server.reply("/notes.html", b"some notes", headers=[html])
    server.reply("/next", b"<p>Still browsing", headers=[html])
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\n"
    server.raw(
        "/slow.zip", head + b"Content-Length: 4096\r\n\r\n" + b"x" * 1024, hang=True
    )
    shell = terminal(
        "--no-sandbox",
        server.url + "/",
        rows=16,
        columns=100,
        env_extra={"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)},
    )
    shell.wait("Take notes")
    shell.keys(TAB, ENTER)
    shell.wait("downloaded notes.txt")
    assert (folder / "notes.txt").read_bytes() == b"some notes"
    shell.keys(TAB, ENTER)
    shell.wait("downloading slow.zip: 25% of 4.0 KiB")
    shell.keys(TAB, ENTER)  # the tab goes on while the file comes
    shell.wait("Still browsing", "downloading slow.zip")
    shell.keys("D")
    shell.wait("Downloads", "> slow.zip", "25% of 4.0 KiB", "notes.txt  done, 10 B")
    shell.keys("x")
    shell.wait("cancel it first")
    shell.keys("p")
    shell.wait("paused at 25% of 4.0 KiB, will start over", "paused slow.zip")
    shell.keys("p")
    shell.wait("25% of 4.0 KiB", gone=["paused at"])
    shell.keys("c")
    shell.wait("cancelled")
    assert not (folder / "slow.zip.part").exists()
    shell.keys("r")
    shell.wait("25% of 4.0 KiB")
    shell.keys("j")
    assert shell.copied("y") == str(folder / "notes.txt")
    shell.keys("x")
    shell.wait("Downloads", gone=["notes.txt  done"])
    assert (folder / "notes.txt").exists()
    shell.keys(ESCAPE)
    shell.wait("Still browsing")
    shell.keys("q")
    shell.wait("a download is running: quit again")
    assert shell.child.poll() is None
    shell.quit()
    assert sorted(p.name for p in folder.iterdir()) == ["notes.txt"]


def test_a_download_link_opened_in_a_new_tab_downloads(terminal, server, tmp_path):
    folder = tmp_path / "Downloads"
    html = ("Content-Type", "text/html")
    other = server.url.replace("localhost", "127.0.0.1")
    server.reply(
        "/",
        b"<title>Files</title><p><a href=a.html download=one.txt>Middle</a>"
        b"<p><a href=a.html download=two.txt>Enter</a>"
        b"<p><a href=%s/a.html download=no.txt>Elsewhere</a>" % other.encode(),
        headers=[html],
    )
    server.reply("/a.html", b"<title>Notes</title>some notes", headers=[html])
    shell = terminal(
        "--no-sandbox",
        server.url + "/",
        rows=16,
        columns=100,
        env_extra={"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)},
    )
    shell.wait("Elsewhere")
    _click(shell, "Middle", button=1)
    shell.wait("downloaded one.txt")
    assert (folder / "one.txt").read_bytes() == b"<title>Notes</title>some notes"
    shell.keys(TAB, TAB, "\x1b[13;5u")  # Ctrl+Enter on the second link
    shell.wait("downloaded two.txt")
    assert "Notes" not in shell.text()  # no tab of its own, and none was left
    _click(shell, "Elsewhere", button=1)  # of another origin: a tab, as before
    shell.wait("opened in a new tab", "Notes")
    assert sorted(path.name for path in folder.iterdir()) == ["one.txt", "two.txt"]
    shell.quit()


@pytest.mark.slow
def test_a_page_shows_before_its_images(terminal, server, held):
    server.reply(
        "/a",
        b"<p>before<p><img src=i.png alt=picture><p>after",
        headers=[("Content-Type", "text/html")],
    )
    red = encode_png(16, 16, bytes((200, 0, 0, 255)) * 256)
    image = held("/i.png", red, "image/png")
    shell = terminal("--no-sandbox", server.url + "/a")
    shell.wait("before", "picture", "after", "loading")
    image.set()
    shell.wait("before", "after", gone=("picture", "loading"))
    shell.quit()


@pytest.mark.slow
def test_stop_while_an_image_loads(terminal, server, held):
    server.reply(
        "/a",
        b"<p>text<img src=i.png alt=picture>",
        headers=[("Content-Type", "text/html")],
    )
    held("/i.png", b"", "image/png")
    shell = terminal("--no-sandbox", server.url + "/a")
    shell.wait("text", "picture", "loading")
    shell.keys(ESCAPE)
    shell.wait("text", "picture", "stopped", gone=("loading",), timeout=5)


def _mouse(button, column, row, end="M"):
    return f"\x1b[<{button};{column + 1};{row + 1}{end}"


def _find(shell, text):
    """The column and row where ``text`` shows."""
    lines = shell.wait(text).split("\n")
    row = next(n for n, line in enumerate(lines) if text in line)
    return lines[row].index(text), row


def test_select_and_copy_with_the_mouse_and_keys(terminal, tmp_path):
    (tmp_path / "s.html").write_text(
        "<meta charset=utf-8><title>Select</title><p>alpha beta\xa0gamma</p>"
        "<p>second line</p><p><input value='one two three'></p><a href=x>away</a>"
    )
    shell = terminal(str(tmp_path / "s.html"))
    column, row = _find(shell, "alpha")
    mark = len(shell.pty.data)
    shell.keys(
        _mouse(0, column, row),
        _mouse(32, column + 4, row),
        _mouse(0, column + 9, row, "m"),
    )
    assert shell.copied("y") == "alpha beta"
    # It is shown too, in reverse video.
    assert re.search(rb"\x1b\[(?:\d+;)*7(?:;\d+)*malph", shell.pty.data[mark:])
    shell.wait("copied the selection")
    assert shell.copied("Y").endswith("s.html")  # the address, as before
    # Double click takes a word, triple the paragraph.
    time.sleep(0.5)
    click = (_mouse(0, column, row), _mouse(0, column, row, "m"))
    shell.keys(*click, *click)
    assert shell.copied("y") == "alpha"
    time.sleep(0.5)
    shell.keys(*click, *click, *click)
    assert shell.copied("y").rstrip("\n") == "alpha beta gamma"
    # Let go on the bar: the drag ends there, and the bar is not pressed.
    shell.keys(
        _mouse(0, column + 6, row + 2),
        _mouse(32, column, row),
        _mouse(0, column, 0, "m"),
    )
    assert "second" in shell.copied("y")
    shell.keys("\x01")  # Ctrl+A: the page
    copied = shell.copied("y")
    assert copied.startswith("alpha beta gamma")
    assert "away" in copied
    # In a field.
    column, row = _find(shell, "one two")
    click = (_mouse(0, column, row), _mouse(0, column, row, "m"))
    time.sleep(0.5)
    shell.keys(*click, *click)
    assert shell.copied(CTRL_Y) == "one"
    shell.wait("copied the selection")
    shell.keys("\x1b[F", "\x1b[1;6D")  # End, Ctrl+Shift+Left
    assert shell.copied(CTRL_Y) == "three"
    shell.keys("\x01")
    assert shell.copied(CTRL_Y) == "one two three"
    shell.keys("y", ESCAPE)
    time.sleep(0.2)
    shell.pty.read()
    shell.quit()


# The context menu


@pytest.fixture
def context_server(server, tmp_path):
    png = encode_png(4, 4, bytes((255, 0, 0, 255)) * 16)
    secret = tmp_path / "secret.html"
    secret.write_text("<title>Secret</title>")
    html = [("Content-Type", "text/html")]
    body = (
        "<title>Menu</title><p><a href=next.html>a link</a>"
        "<p><a href=data:image/png;base64,iVBOR>data link</a>"
        "<p><img src=pic.png alt=picture>"
        f"<p><a href='{secret.as_uri()}'>local link</a>"
        "<p><input value=hello><p>words here"
    ).encode()
    server.reply("/", body, headers=html)
    server.reply("/next.html", b"<title>Next</title><p>next page", headers=html)
    server.reply("/pic.png", png, headers=[("Content-Type", "image/png")])
    return server.url


def _mouse_at(shell, word, button):
    """Press and release ``button`` on ``word``."""
    lines = shell.lines()
    row, line = next((i, x) for i, x in enumerate(lines) if word in x)
    column = line.index(word)
    at = f"{button};{column + 1};{row + 1}"
    shell.keys(f"\x1b[<{at}M", f"\x1b[<{at}m")


def _right_click(shell, word):
    _mouse_at(shell, word, 2)


def _menu_item(shell, label):
    _mouse_at(shell, label, 0)


def _menu_terminal(terminal, url, folder):
    config = folder.parent / "config"
    config.mkdir(exist_ok=True)
    (config / "user-dirs.dirs").write_text(f'XDG_DOWNLOAD_DIR="{folder}"\n')
    shell = terminal(
        "--images",
        "alt",
        url + "/",
        rows=24,
        columns=70,
        env_extra={
            "XDG_CONFIG_HOME": str(config),
            "XDG_STATE_HOME": str(folder.parent / "state"),
        },
    )
    shell.wait("a link", "picture", "words here")
    return shell


def test_the_context_menu_copies_saves_and_opens(terminal, context_server, tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    shell = _menu_terminal(terminal, context_server, folder)

    _right_click(shell, "a link")
    shell.wait("Open link in new tab", "Save link as", "Copy link text")
    mark = len(shell.pty.data)
    _menu_item(shell, "Copy link address")
    shell.pty.read_until(b"\x1b]52;c;", start=mark)
    shell.wait("copied the address")
    assert base64.b64decode(_COPIED.search(shell.pty.data, mark)[1]).decode() == (
        context_server + "/next.html"
    )

    _right_click(shell, "picture")
    shell.wait("Open image in new tab", "Copy image address")
    _menu_item(shell, "Save image as")
    shell.wait("downloaded pic.png")
    assert (folder / "pic.png").read_bytes().startswith(b"\x89PNG")

    _right_click(shell, "a link")
    shell.wait("Open link in new tab")
    _menu_item(shell, "Open link in new tab")
    shell.wait("opened in a new tab", "Next")

    _right_click(shell, "words here")
    shell.wait(
        "Back", "Reload", "Save page as", "Select all", gone=("Copy link address",)
    )
    _menu_item(shell, "Save page as")
    shell.wait("HTML only", "Complete")
    shell.keys(ESCAPE)
    shell.quit()


def test_the_context_menu_refuses_local_files_from_the_web(
    terminal, context_server, tmp_path
):
    folder = tmp_path / "saved"
    folder.mkdir()
    shell = _menu_terminal(terminal, context_server, folder)
    _right_click(shell, "local link")
    shell.wait("Save link as")
    # Greyed out: choosing them does nothing.
    for label in ("Open link in new tab", "Save link as", "Copy link address"):
        _menu_item(shell, label)
    shell.keys(ESCAPE)
    shell.wait("a link", gone=("Save link as",))
    assert list(folder.iterdir()) == []
    assert not (tmp_path / "state" / "fastenough" / "downloads.json").exists()
    assert b"\x1b]52;c;" not in shell.pty.data
    assert "Secret" not in shell.text()
    shell.quit()


def test_the_context_menu_by_key_in_a_field(terminal, context_server, tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    shell = _menu_terminal(terminal, context_server, folder)
    shell.keys(TAB, "c")
    shell.wait("Open link in new tab")
    shell.keys(ESCAPE)
    shell.wait("a link", gone=("Open link in new tab",))
    _right_click(shell, "hello")
    shell.wait("Cut", "Select all", gone=("Paste",))
    _menu_item(shell, "Select all")
    shell.keys("\x1b[21;2~")  # Shift+F10, from the field
    shell.wait("Cut", "Select all")
    mark = len(shell.pty.data)
    _menu_item(shell, "Cut")
    shell.pty.read_until(b"\x1b]52;c;", start=mark)
    shell.wait("copied the selection", gone=("hello",))
    assert base64.b64decode(_COPIED.search(shell.pty.data, mark)[1]) == b"hello"
    shell.keys(TAB)
    shell.quit()


def test_the_context_key_opens_the_menu_under_the_mouse(
    terminal, context_server, tmp_path
):
    folder = tmp_path / "saved"
    folder.mkdir()
    shell = _menu_terminal(terminal, context_server, folder)
    lines = shell.lines()
    row, line = next((i, x) for i, x in enumerate(lines) if "picture" in x)
    # A move with no button held (35), as a terminal reports it under 1003.
    shell.keys(f"\x1b[<35;{line.index('picture') + 1};{row + 1}M")
    shell.keys("c")
    shell.wait("Open image in new tab", "Copy image address")
    shell.keys(ESCAPE)
    shell.wait(gone=("Open image in new tab",))
    # After Tab the key follows the focus again: the first link.
    shell.keys(TAB, "c")
    shell.wait("Open link in new tab", gone=("Open image in new tab",))
    shell.keys(ESCAPE)
    shell.quit()


def test_saves_the_page(terminal, server, tmp_path):
    folder = tmp_path / "Downloads"
    html = ("Content-Type", "text/html")
    body = b"<title>Keep me</title><link rel=stylesheet href=a.css><p>Saved page"
    server.reply("/", body, headers=[html])
    server.reply("/a.css", b"p{}", headers=[("Content-Type", "text/css")])
    shell = terminal(
        "--no-sandbox",
        server.url + "/",
        rows=24,
        columns=100,
        env_extra={"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)},
    )
    shell.wait("Saved page")
    shell.keys("s")
    shell.wait("HTML only", "Complete")
    shell.keys(ESCAPE)
    shell.wait(gone=["HTML only"])
    shell.keys("s")
    shell.wait("HTML only")
    shell.keys("k", ENTER)  # from "Complete", the default
    shell.wait("Saved Keep me.html to")
    assert (folder / "Keep me.html").read_bytes() == body
    assert not (folder / "Keep me_files").exists()

    # The menu, with the last answer chosen; this time with its files.
    shell.keys("m")
    shell.wait("Save page as")
    _click(shell, "Save page as")
    shell.wait("HTML only")
    shell.keys("j", ENTER)
    shell.wait("Saved Keep me (1).html to")
    assert (
        folder / "Keep me (1)_files" / "a.css"
    ).read_bytes() == b'@charset "UTF-8";p{}'
    shell.keys("D")
    shell.wait("Downloads", "Keep me (1).html")
    shell.keys("p")
    shell.wait("a saved page is not paused or saved again")
    shell.keys(ESCAPE)
    shell.quit()


# A scroll is shown before the engine draws it (scroll 3, ADR 0051)

# The engine takes this long for every frame.
_SLOW_FRAMES = """
import sys, time
from fastenough.sandbox import _pages
call = _pages.SandboxPage._call
def slow(self, name, arguments):
    if name in ("frame_cells", "frame_pixels"):
        time.sleep(2.0)
    return call(self, name, arguments)
_pages.SandboxPage._call = slow
from fastenough.browser import main
sys.exit(main(sys.argv[1:]))
"""


@pytest.fixture
def rows(tmp_path):
    body = "".join(f"<div><a href=b.html>row {n:03d}</a></div>" for n in range(200))
    (tmp_path / "rows.html").write_text(
        f"<title>Rows</title><body style=margin:0>{body}"
    )
    (tmp_path / "b.html").write_text("<title>Second page</title><p>Arrived at two")
    return str(tmp_path / "rows.html")


def test_a_scroll_is_shown_before_its_frame(terminal, rows):
    shell = terminal(rows, code=_SLOW_FRAMES)
    shell.wait("row 000", "row 008")
    started = time.monotonic()
    shell.keys("j", "j", "j")
    shell.wait("row 008", gone=["row 000"], timeout=1.5)
    assert time.monotonic() - started < 1.5
    # What is not drawn yet is blank, until the frame is here.
    assert "row 011" not in shell.text()
    shell.wait("row 011", "row 003")
    assert "row 002" not in shell.text()
    shell.quit()


@pytest.mark.parametrize(
    "replies",
    [b"\x1b_Gi=31;OK\x1b\\", b"\x1b[6;16;8t\x1b[?62;4c"],
    ids=["kitty", "sixel"],
)
def test_a_scroll_moves_the_pixels_before_their_frame(terminal, rows, replies):
    shell = terminal(
        "--pixels", "--fonts", "bitmap", rows, code=_SLOW_FRAMES, replies=replies
    )
    shell.wait("rows.html", "Rows")
    time.sleep(3.0)
    shell.pty.read()
    mark = len(shell.pty.data)
    shell.keys("j")
    started = time.monotonic()
    while len(shell.pty.data) == mark:
        shell.pty.read()
        assert time.monotonic() - started < 1.5
    shell.quit()
    assert shell.child.wait(timeout=10) == 0


def test_stop_and_quit_while_a_scroll_is_drawn(terminal, rows):
    shell = terminal(rows, code=_SLOW_FRAMES)
    shell.wait("row 000")
    shell.keys("j", "\x1b")
    shell.wait("stopped")
    shell.keys("j")
    started = time.monotonic()
    shell.quit()
    assert shell.child.wait(timeout=10) == 0
    assert time.monotonic() - started < 3.0


def test_a_click_during_a_scroll_hits_what_is_shown(terminal, rows):
    shell = terminal(rows, code=_SLOW_FRAMES)
    shell.wait("row 000")
    shell.keys("j", "j")
    shell.wait("row 004", gone=["row 001"], timeout=1.5)
    _click(shell, "row 004")
    shell.wait("Arrived at two")
    shell.quit()


def test_resize_and_tabs_while_a_scroll_is_drawn(terminal, rows):
    shell = terminal(rows, code=_SLOW_FRAMES, columns=80)
    shell.wait("row 000")
    shell.keys("j", "j")
    shell.resize(20, 70)
    shell.wait("row 017", "row 002")
    shell.keys("j", CTRL_T)
    shell.wait("2 New tab")
    shell.keys("\x1b", _alt(1))
    shell.wait("row 003", "row 018")
    shell.keys("j", CTRL_W)
    shell.wait("New tab")
    shell.quit()


def test_a_drag_of_the_scroll_bar_moves_at_once(terminal, rows):
    shell = terminal(rows, code=_SLOW_FRAMES)
    shell.wait("row 000")
    # A press on the bar, two rows down.
    shell.keys("\x1b[<0;60;4M")
    shell.wait(gone=["row 000"], timeout=1.5)
    shell.keys("\x1b[<0;60;4m")
    shell.quit()


# The second frame, a scroll's, is stopped.
_STOPPED_FRAMES = """
import sys, time
from fastenough.sandbox import _pages
from fastenough.utils.progress import ProgressCancelled
call = _pages.SandboxPage._call
made = []
def slow(self, name, arguments):
    if name in ("frame_cells", "frame_pixels"):
        time.sleep(2.0)
        made.append(name)
        if len(made) == 2:
            raise ProgressCancelled
    return call(self, name, arguments)
_pages.SandboxPage._call = slow
from fastenough.browser import main
sys.exit(main(sys.argv[1:]))
"""


def test_a_page_goes_on_loading_after_a_stopped_scroll(terminal, server):
    """A resource that arrives while a scroll is drawn waits for it, also
    when that scroll is stopped."""
    lines = "".join(f"<div>row {n:03d}</div>" for n in range(100))
    server.reply(
        "/",
        f"<title>Late</title>{lines}<img src=late.png>".encode(),
        headers=[("Content-Type", "text/html")],
    )
    png = encode_png(8, 8, bytes(8 * 8 * 4))

    def late(handler):
        server.stop.wait(3.0)  # while the scroll's frame is made
        handler.send_response(200)
        handler.send_header("Content-Type", "image/png")
        handler.send_header("Content-Length", str(len(png)))
        handler.end_headers()
        handler.wfile.write(png)

    server.routes["/late.png"] = late
    shell = terminal(server.url + "/", code=_STOPPED_FRAMES)
    shell.wait("row 000", "loading")
    shell.keys("j", "j", "j")  # past the body's margin
    shell.wait("row 002", gone=["row 000"])  # moved: its frame is being made
    # The image arrives meanwhile. The stopped frame gives the view back, and
    # the page is done with loading.
    shell.wait("row 000", gone=["loading", "\u2715"])
    shell.quit()
