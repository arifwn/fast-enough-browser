"""The terminal shell, run on a pseudo-terminal against local pages."""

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

pytest.importorskip("termios")

pytestmark = pytest.mark.slow

_SEQUENCE = re.compile(
    r"\x1b(?:\[([0-9;?<>=]*)[ $]?([@-~])|[_P\]].*?(?:\x1b\\|\x07))|([^\x1b]+)",
    re.DOTALL,
)
_COPIED = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x1b\\")


class Terminal:
    """A shell on a pseudo-terminal, and the screen its output draws."""

    def __init__(self, pty, *arguments, replies=b"", env_extra=None):
        self.pty = pty
        env = dict(os.environ, TERM="xterm", NO_COLOR="1", HOME="/nonexistent")
        for name in ("TMUX", "TERM_PROGRAM", "COLORTERM"):
            env.pop(name, None)
        env.pop("FASTENOUGH_COLOR_SCHEME", None)
        env.update(env_extra or {})
        self.before = pty.attributes()
        self.child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "fastenough.browser",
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
        pty.send(replies + b"\x1b[?62c")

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
    shell.pty.read_until(b"a=p,i=2,c=60,r=10", start=mark)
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
    shell.pty.read_until(b"c=60,r=10", start=mark)
    time.sleep(1.5)
    shell.pty.read()
    mark = len(shell.pty.data)
    time.sleep(1.5)
    shell.pty.read()
    written = shell.pty.data[mark:]
    # Only the cells of the image are sent again: never the page's picture,
    # and nothing is cleared.
    assert re.search(rb"a=p,i=\d+,c=[1-6],r=[1-4]", written), written[:500]
    assert b"c=60,r=10" not in written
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
