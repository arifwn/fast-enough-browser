"""``driver.page``: the page session, headless."""

import base64
import json
import sys

import pytest

from fastenough import dom
from fastenough.driver.page import PageSession
from fastenough.renderer import TextGrid, decode_png, encode_png
from fastenough.sandbox import SandboxPages
from fastenough.sandbox._api import METHODS

URL = "http://h/dir/page"


# The engine processes, when the pages are sandboxed.
_SANDBOX: list[SandboxPages] = []


@pytest.fixture(
    autouse=True,
    params=[
        "in-process",
        pytest.param(
            "sandbox",
            marks=[
                pytest.mark.slow,
                pytest.mark.skipif(
                    sys.platform != "linux", reason="no sandbox on this system"
                ),
            ],
        ),
    ],
)
def factory(request):
    """Every test runs on a page here and on one in an engine process."""
    if request.param == "in-process":
        yield request.param
        return
    pages = SandboxPages()
    _SANDBOX.append(pages)
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        yield request.param
    finally:
        _SANDBOX.remove(pages)
        pages.close()


def session(html, url=URL, content_type="text/html; charset=utf-8", loader=None):
    headers = [("Content-Type", content_type)]
    body = [html.encode()] if isinstance(html, str) else [html]
    if _SANDBOX:
        return _SANDBOX[0](url, 200, headers, body, loader or (lambda url: None))
    return PageSession(url, 200, headers, body, loader=loader)


def plain(value):
    """``value`` with bytes replaced, as a message would carry it."""
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def checked(value):
    encoded = plain(value)
    assert json.loads(json.dumps(encoded)) == encoded
    return value


def text_of(page, columns=40, rows=None, **kwargs):
    frame = checked(page.frame_cells(columns, rows, **kwargs))
    return TextGrid.from_data(frame).to_string(references=True)


def cell_of(page, word, columns=40, rows=None):
    grid = TextGrid.from_data(page.frame_cells(columns, rows))
    for row, line in enumerate(grid.to_string().split("\n")):
        if word in line:
            return line.index(word), row
    raise AssertionError(word)


def click(page, word, columns=40, rows=None):
    column, row = cell_of(page, word, columns, rows)
    checked(page.pointer_down(column, row, cells=True))
    return checked(page.pointer_up(column, row, cells=True))


def test_info_and_frames():
    page = session(
        "<title> A\n title </title><p style='color:red'>Hi <a href=x>there</a>"
        "<noscript>no script</noscript>"
    )
    assert checked(page.info()) == {
        "url": URL,
        "title": "A title",
        "status": 200,
        "content_type": "text/html",
        "left": None,
    }
    out = text_of(page)
    assert "Hi there[1]" in out
    assert "no script" in out
    assert "1. http://h/dir/x" in out
    frame = checked(page.frame_pixels(200, 100, scale=2.0))
    assert (frame["width"], frame["height"]) == (400, 200)
    assert len(frame["rgba"]) == 400 * 200 * 4


def test_scroll_is_clamped_and_cells_slice_rows():
    page = session("".join(f"<div>line {i}</div>" for i in range(50)))
    frame = page.frame_cells(20, 10, 100)
    assert frame["scroll_row"] == frame["total_rows"] - 10
    assert len(frame["rows"]) == 10
    assert page.scroll_to(0, -5)["scroll_row"] == 0
    assert page.scroll_by(0, 32)["scroll_row"] == 2
    assert "line 2" in TextGrid.from_data(page.frame_cells(20, 10)).to_string()
    pixels = page.frame_pixels(100, 100, 0, 1e9)
    assert pixels["scroll_y"] == pixels["content_height"] - 100
    assert page.frame_pixels(100, 100, full_page=True)["height"] >= 800


def test_link_click_and_fragment():
    page = session(
        "<p><a href='other?x=1#f'>go</a> <a href='#far'>jump</a></p>"
        + "<p>filler</p>" * 40
        + "<p id=far>far away</p>"
    )
    reaction = click(page, "go")
    assert reaction["navigate"] == {
        "method": "GET",
        "url": "http://h/dir/other?x=1#f",
        "body": None,
        "content_type": None,
        "referrer": URL,
        "target": None,
    }
    reaction = click(page, "jump", rows=10)
    assert reaction["navigate"] is None
    assert reaction["scroll_y"] > 100
    assert page.info()["url"].endswith("#far")
    if isinstance(page, PageSession):
        assert dom.target_element(page.document).get_attribute("id") == "far"
    assert "far away" in text_of(page, 40, 10)


def test_fragment_of_the_url_scrolls_on_first_frame():
    page = session("<p>x</p>" * 40 + "<a name=end>end</a>", url=URL + "#end")
    assert page.frame_cells(20, 5)["scroll_row"] > 10


def test_tab_order_focus_ring_and_enter():
    page = session(
        "<a href=a>one</a> <button tabindex=1 type=button>two</button> "
        "<a href=c tabindex=-1>skip</a> <span style=display:none><a href=d>no</a>"
        "</span> <a href=e>three</a>"
    )
    page.frame_cells(40)
    seen = []
    for _ in range(4):
        reaction = checked(page.key("Tab"))
        seen.append((reaction["focus"]["tag"], reaction["focus"]["link"]))
    assert seen == [
        ("button", None),
        ("a", "http://h/dir/a"),
        ("a", "http://h/dir/e"),
        ("button", None),
    ]
    assert page.focus_previous()["focus"]["link"] == "http://h/dir/e"
    frame = page.frame_cells(40)
    assert any(cell[3] & 16 for row in frame["rows"] for cell in row)
    assert page.key("Enter")["navigate"]["url"] == "http://h/dir/e"
    assert page.key("Escape")["focus"] is None
    assert not page.key("ArrowDown")["handled"]


def test_typing_and_implicit_submission():
    page = session(
        "<form action=/s><input name=q maxlength=6><input type=hidden name=h value=1>"
        "</form>"
    )
    page.frame_cells(40)
    page.key("Tab")
    page.text("helloXXX")
    page.key("Backspace")
    page.key("Home")
    page.key("Delete")
    page.key("ArrowRight")
    reaction = checked(page.text("a"))
    assert reaction["focus"]["value"] == "eallo"
    assert "eallo" in text_of(page)
    navigate = page.key("Enter")["navigate"]
    assert navigate["url"] == "http://h/s?q=eallo&h=1"


def test_textarea_keys():
    page = session("<textarea>ab\ncd</textarea>")
    page.frame_cells(40)
    page.key("Tab")
    page.key("ArrowUp")
    page.key("Home")
    page.text("X")
    page.key("End")
    page.key("Enter")
    page.key("ArrowDown")
    assert page.text("Y")["focus"]["value"] == "Xab\n\nYcd"


def test_checkboxes_radios_labels_reset_and_post():
    page = session(
        "<form method=post action=/p>"
        "<p><label>agree <input type=checkbox name=c></label></p>"
        "<p><input type=radio name=r value=1 checked><input type=radio name=r value=2>"
        "</p><p><button name=b value=go>Send</button> <input type=reset value=Undo>"
        "</p></form>"
    )
    click(page, "agree")
    assert click(page, "Send")["navigate"]["body"] == b"c=on&r=1&b=go"
    page.key("Escape")
    page.focus_next()  # the checkbox
    page.key(" ")
    page.focus_next()
    reaction = page.key("ArrowRight")
    assert reaction["focus"]["type"] == "radio"
    navigate = click(page, "Send")["navigate"]
    assert navigate["method"] == "POST"
    assert navigate["body"] == b"r=2&b=go"
    assert navigate["content_type"] == "application/x-www-form-urlencoded"
    click(page, "Undo")
    assert click(page, "Send")["navigate"]["body"] == b"r=1&b=go"


def test_required_field_blocks_submission():
    page = session(
        "<form action=/s><input name=q required><button>Go</button>"
        "<button formnovalidate>Skip</button></form>"
    )
    reaction = click(page, "Go")
    assert reaction["navigate"] is None
    assert reaction["message"]
    assert reaction["focus"]["tag"] == "input"
    assert click(page, "Skip")["navigate"]["url"] == "http://h/s?q="


def test_select_keys_and_choose():
    page = session(
        "<form action=/s><select name=s><optgroup label=G><option>a<option disabled>b"
        "<option>c</optgroup></select></form>"
    )
    page.frame_cells(40)
    page.focus_next()
    reaction = checked(page.key(" "))
    assert [o["label"] for o in reaction["options"]] == ["a", "b", "c"]
    assert reaction["options"][0]["group"] == "G"
    assert page.key("ArrowDown")["changed"]
    assert "c" in text_of(page)
    assert not page.choose(1)["changed"]
    page.choose(0)
    assert page.key("End")["changed"]


def test_details_summary():
    page = session("<details><summary>more</summary><p>inside</p></details>")
    assert "▸ more" in text_of(page)
    click(page, "more")
    assert "▾ more" in text_of(page)


def test_disabled_controls_do_nothing():
    page = session(
        "<form action=/s><input name=q readonly value=v><input type=checkbox disabled>"
        "<button disabled>No</button></form>"
    )
    assert click(page, "No")["navigate"] is None
    page.focus_next()
    assert not page.text("x")["changed"]
    assert not page.key("Backspace")["changed"]


def test_find_scrolls_and_highlights():
    page = session("<p>x</p>" * 30 + "<p>Needle</p>" + "<p>y</p>" * 30 + "needle")
    page.frame_cells(40, 10)
    reaction = checked(page.find("needle"))
    assert (reaction["matches"], reaction["match"]) == (2, 0)
    first = reaction["scroll_row"]
    frame = page.frame_cells(40, 10)
    assert any(cell[3] & 16 for row in frame["rows"] for cell in row)
    assert page.find_next()["scroll_row"] > first
    assert page.find_next()["match"] == 0
    assert page.find_next(backwards=True)["match"] == 1
    assert page.find("")["matches"] == 0
    assert page.find("zzz")["match"] == -1


def test_subresources():
    page = session(
        "<base href=/base/><link rel=stylesheet href=a.css><link rel=icon href=i.png>"
        "<link rel=stylesheet href=b.css disabled><img src=x.png>"
        "<img src=y.png srcset='y2.png 2x'><picture><source srcset=p.webp type=image/webp>"
        "<img src=q.png></picture><img src='data:,x'><input type=image src=btn.png>"
        "<video poster=v.png></video>"
    )
    assert checked(page.subresources()) == [
        {"url": "http://h/base/a.css", "kind": "style"},
        {"url": "http://h/base/i.png", "kind": "icon"},
        {"url": "http://h/base/btn.png", "kind": "image"},
        {"url": "http://h/base/v.png", "kind": "image"},
        {"url": "http://h/base/x.png", "kind": "image"},
        {"url": "http://h/base/y.png", "kind": "image"},
        {"url": "http://h/base/p.webp", "kind": "image"},
    ]


def test_loader_is_asked_once_and_failures_are_remembered():
    calls = []

    def loader(url):
        calls.append(url)
        if url.endswith("bad.css"):
            raise OSError("no")
        return b"p { color: red }"

    page = session(
        "<link rel=stylesheet href=a.css><link rel=stylesheet href=bad.css>"
        "<input type=checkbox><p>x</p>",
        loader=loader,
    )
    page.frame_cells(20)
    page.focus_next()
    page.key(" ")
    page.frame_cells(20)
    assert sorted(calls) == ["http://h/dir/a.css", "http://h/dir/bad.css"]


@pytest.mark.parametrize(
    ("content", "delay", "url"),
    [
        ("5", 5.0, URL),
        ("0; url=next", 0.0, "http://h/dir/next"),
        ("2;URL='n x'", 2.0, "http://h/dir/n x"),
        ("1.5, /z", 1.0, "http://h/z"),
    ],
)
def test_meta_refresh(content, delay, url):
    page = session(f'<meta http-equiv=refresh content="{content}">')
    found = checked(page.refresh())
    assert (found["delay"], found["request"]["url"]) == (delay, url)


@pytest.mark.parametrize("content", ["", "x", "1x", "0;url=javascript:alert(1)"])
def test_meta_refresh_ignored(content):
    assert session(f'<meta http-equiv=refresh content="{content}">').refresh() is None


def test_plain_text_and_images():
    page = session("<b>not bold</b>\n  x", content_type="text/plain")
    assert "<b>not bold</b>" in text_of(page)
    png = encode_png(16, 32, bytes((0, 0, 0, 255)) * 512)
    page = session(png, url="http://h/i.png", content_type="image/png")
    frame = checked(page.frame_pixels(20, 20))
    image = decode_png(encode_png(20, 20, frame["rgba"]))
    assert image.rgba[:4] == bytes((0, 0, 0, 255))
    cells = checked(page.frame_cells(10, graphics=True))
    assert cells["placements"][0]["image"] == 0
    assert cells["images"][0]["width"] == 16
    assert page.info()["title"] == "i.png"


def test_every_public_result_is_plain_data():
    """Step 3 sends these as messages."""
    page = session(
        "<meta http-equiv=refresh content='9'><title>t</title><link rel=stylesheet "
        "href=a.css><a href=x>link</a> <select><option>o</select> <input>"
    )
    calls = {
        "info": (),
        "subresources": (),
        "blocking_resources": (),
        "resources_arrived": (["http://h/dir/a.css"],),
        "refresh": (),
        "frame_pixels": (40, 40),
        "frame_cells": (20, 5),
        "scroll_to": (0, 0),
        "scroll_by": (0, 1),
        "pointer_down": (1, 1),
        "pointer_up": (1, 1),
        "pointer_move": (1, 1),
        "focus_next": (),
        "focus_previous": (),
        "key": ("Tab",),
        "text": ("a",),
        "activate": (),
        "choose": (0,),
        "find": ("link",),
        "find_next": (),
        "scroll_position": (),
        "restore_scroll": (0, 0),
        "go_to": (URL + "#a",),
        "set_color_scheme": ("dark",),
        "update_elements": ([["a", "#text", "x"]],),
        "clear_field": (),
        "delete_selection": (),
        "select_all": (),
        "selected_text": (),
        "clear_selection": (),
        "advance_animations": (100,),
        "context_at": (1, 1),
        "context_url": ("link",),
        "describe_for_saving": (),
    }
    public = {
        name
        for name, value in vars(PageSession).items()
        if not name.startswith("_") and callable(value)
    }
    assert public == set(calls) == set(METHODS)
    for name, arguments in calls.items():
        checked(getattr(page, name)(*arguments))


DARK_PAGE = (
    "<style>:root{color-scheme: light dark}"
    "@media (prefers-color-scheme: dark) {p::after {content: ' night'}}</style>"
    "<p>day</p><input value=a>"
)


def _corner(page):
    return page.frame_pixels(40, 200)["rgba"][-4:-1]


def test_color_scheme_and_its_change():
    page = session(DARK_PAGE)
    assert _corner(page) == b"\xff\xff\xff"
    assert "night" not in text_of(page)
    page.focus_next()
    page.text("bc")
    assert page.set_color_scheme("light")["changed"] is False
    reaction = checked(page.set_color_scheme("dark"))
    assert reaction["changed"] is True
    assert reaction["focus"]["value"] == "abc"
    assert _corner(page) == b"\x12\x12\x12"
    assert "day night" in text_of(page)
    page.set_color_scheme("light")
    assert _corner(page) == b"\xff\xff\xff"


def test_color_scheme_is_checked():
    with pytest.raises(ValueError, match="color_scheme"):
        PageSession(URL, color_scheme="terminal")
    with pytest.raises(ValueError, match=r"color_scheme|allowed"):
        session("x").set_color_scheme("terminal")
    with pytest.raises(ValueError, match="color_scheme"):
        SandboxPages(color_scheme="blue")


@pytest.mark.parametrize(
    ("head", "attribute", "target"),
    [
        ("", "", None),
        ("", "target=_blank", "_blank"),
        ("", "target=_BLANK", "_BLANK"),
        ("", "target=other", "other"),
        ("", "target=''", None),
        ("", "target=_self", None),
        ("", "target=_Top", None),
        ("", "target=_parent", None),
        ("<base target=_blank>", "", "_blank"),
        ("<base target=_blank>", "target=_self", None),
        ("", f"target={'t' * 5000}", "t" * 256),
    ],
)
def test_the_request_names_the_target(head, attribute, target):
    page = session(f"{head}<p><a href='#here' {attribute}>go</a><p id=here>x")
    navigate = checked(click(page, "go"))["navigate"]
    # A fragment of this document opens in the other context too.
    if target is None:
        assert navigate is None
    else:
        assert (navigate["target"], navigate["url"]) == (target, URL + "#here")


def test_a_form_with_a_target_submits_here():
    page = session("<form action=/s target=_blank><button>Send</button></form>")
    assert click(page, "Send")["navigate"]["target"] is None


def test_update_elements_sets_text_values_attributes_and_focus():
    page = PageSession(
        URL,
        body=b"<!doctype html><p id=p>old</p><input id=i><a id=a href=x>a</a><b id=h hidden>",
        headers=[("Content-Type", "text/html")],
    )
    reaction = page.update_elements(
        [
            ["p", "#text", "<b>not markup</b>"],
            ["i", "#value", "typed"],
            ["i", "#focus", None],
            ["a", "href", None],
            ["h", "hidden", None],
            ["nothing", "#text", "skipped"],
        ]
    )
    assert reaction["changed"]
    assert reaction["focus"]["value"] == "typed"
    assert reaction["focus"]["caret"] == 5
    assert "<b>not markup</b>" in text_of(page)
    assert page.document.query_selector("#p").children == []
    assert not page.document.query_selector("#a").has_attribute("href")
    assert not page.document.query_selector("#h").has_attribute("hidden")
    assert page.update_elements([["i", "#blur", None]])["focus"] is None
    assert not page.update_elements([])["changed"]


def test_clear_field_empties_only_a_field_that_takes_input():
    page = session(
        "<input id=a value=old><input id=r value=old readonly><a id=l href=x>x</a>"
    )
    page.update_elements([["a", "#focus", None]])
    reaction = page.clear_field()
    assert reaction["changed"]
    assert reaction["focus"]["value"] == ""
    assert page.text("new")["focus"]["value"] == "new"
    page.update_elements([["r", "#focus", None]])
    reaction = page.clear_field()
    assert not reaction["changed"]
    assert reaction["focus"]["value"] == "old"
    page.update_elements([["l", "#focus", None]])
    assert not page.clear_field()["handled"]


@pytest.mark.parametrize(
    ("anchor", "download"),
    [
        ("<a href=f.zip download>go</a>", ""),
        ("<a href=f.zip download='a.zip' target=_blank>go</a>", "a.zip"),
        ("<a href=#here download>go</a>", ""),
        ("<a href=HTTP://H:80/f download=x>go</a>", "x"),
        ("<a href='data:,x' download>go</a>", ""),
        ("<a href=https://h/f download>go</a>", None),  # another scheme,
        ("<a href=http://h:8080/f download>go</a>", None),  # port
        ("<a href=//other/f download>go</a>", None),  # and host
        ("<a href=f.zip>go</a>", None),
    ],
)
def test_the_download_attribute(factory, anchor, download):
    page = session(anchor)
    page.frame_cells(40, 5)
    hover = checked(page.pointer_move(*cell_of(page, "go", 40, None), cells=True))
    assert hover.get("hover_download") == download
    focus = checked(page.focus_next())["focus"]
    assert focus.get("download") == download
    request = click(page, "go")["navigate"]
    assert request.get("download") == download
    if download is not None:
        assert request["target"] is None
        assert page.info()["url"] == URL


def _at(page, word, **kwargs):
    column, row = cell_of(page, word)
    return checked(page.context_at(column, row, cells=True, **kwargs))


CONTEXT_PAGE = (
    "<p><a href=sub/x>the link</a> <a href=d.bin download='n.bin'>save me</a></p>"
    "<p><a href='file:///etc/passwd'>local</a></p>"
    "<p>plain words here</p>"
    "<p><img src=pic.png alt=cat></p>"
    "<p><input value=hello> <input type=password value=secret></p>"
    "<p><input value=frozen readonly></p>"
)


def test_context_of_links_images_and_the_page():
    page = session(CONTEXT_PAGE)
    found = _at(page, "the link")
    assert found["url"] == found["frame_url"] == URL
    assert found["link"] == {
        "url": "http://h/dir/sub/x",
        "scheme": "http",
        "text": "the link",
        "download": None,
    }
    assert found["image"] is None
    assert found["field"] is None
    assert page.context_url("link") == "http://h/dir/sub/x"
    assert _at(page, "save me")["link"]["download"] == "n.bin"
    local = _at(page, "local")["link"]
    assert (local["url"], local["scheme"]) == ("file:///etc/passwd", "file")
    image = _at(page, "cat")
    assert image["image"] == {
        "url": "http://h/dir/pic.png",
        "scheme": "http",
        "alt": "cat",
    }
    assert image["link"] is None
    assert page.context_url("image") == "http://h/dir/pic.png"
    assert page.context_url("link") is None
    plain_page = _at(page, "plain")
    assert plain_page["link"] is plain_page["image"] is plain_page["field"] is None


def test_context_of_a_picture_and_a_data_url_that_is_cut():
    data = "data:image/png;base64," + "A" * 70_000
    page = session(
        "<picture><source srcset=big.png 1x><img src=small.png alt=pic></picture>"
        f"<p><img src='{data}' alt=huge></p>"
    )
    assert _at(page, "pic")["image"]["url"] == "http://h/dir/big.png"
    image = _at(page, "huge")["image"]
    assert image["url"] is None
    assert image["scheme"] == "data"
    assert page.context_url("image") == data


def test_context_of_a_selection():
    page = session("<p>plain words here</p><p>other</p>")
    column, row = cell_of(page, "words")
    page.pointer_down(column, row, cells=True, count=2)
    page.pointer_up(column, row, cells=True)
    found = _at(page, "words")
    assert found["on_selection"] is True
    assert found["selected"] == 5
    other = _at(page, "other")
    assert other["on_selection"] is False
    assert page.selected_text() == "words"  # the menu takes nothing away


def test_context_of_fields():
    page = session(CONTEXT_PAGE)
    found = _at(page, "hello")
    assert found["field"] == {
        "cut": False,
        "copy": False,
        "paste": True,
        "select_all": True,
    }
    assert found["reaction"]["focus"]["value"] == "hello"
    page.select_all()
    again = _at(page, "hello")
    assert again["field"]["cut"]
    assert again["field"]["copy"]
    assert again["on_selection"]
    assert again["selected"] == 5
    assert page.selected_text() == "hello"
    readonly = _at(page, "frozen")
    assert readonly["field"] == {
        "cut": False,
        "copy": False,
        "paste": False,
        "select_all": True,
    }


def test_context_of_a_password_gives_nothing_of_it():
    page = session("<input type=password value=secret>")
    found = checked(page.context_at(1, 0, cells=True))
    assert found["field"] is not None
    page.select_all()
    found = checked(page.context_at(1, 0, cells=True))
    assert found["field"] == {
        "cut": False,
        "copy": False,
        "paste": True,
        "select_all": True,
    }
    assert found["selected"] == 0
    assert "secret" not in json.dumps(plain(found))


def test_context_of_the_focused_element():
    page = session(CONTEXT_PAGE)
    nothing = checked(page.context_at())
    assert nothing["link"] is None
    assert (nothing["x"], nothing["y"]) == (0, 0)
    page.focus_next()
    found = checked(page.context_at(cells=True))
    assert found["link"]["text"] == "the link"
    assert found["y"] > 0


def test_the_context_menu_finds_a_fixed_header_after_a_scroll():
    page = session(
        "<body style='margin:0'><div style='position:fixed;top:0;left:0;"
        "width:200px;height:40px'><a href=top style='display:block;"
        "height:40px'>top</a></div><div style='height:5000px'></div>"
    )
    page.frame_pixels(400, 300)
    assert checked(page.context_at(20, 20))["link"]["url"] == "http://h/dir/top"
    page.scroll_to(0, 1000)
    page.frame_pixels(400, 300)
    # The header stays at the top of the view: the page point under it is 1020.
    found = checked(page.context_at(20, 1020))
    assert found["link"]["url"] == "http://h/dir/top"
    assert checked(page.context_at(20, 20))["link"] is None
