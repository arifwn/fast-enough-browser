"""Form controls (roadmap step 6c-2)."""

from __future__ import annotations

import base64
import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.boxes import BlockBox, ControlBox, InlineBox, ReplacedBox
from fastenough.renderer.display_list import DrawImage, DrawText, FillRect
from fastenough.renderer.fonts.bitmap import load_spleen_font

# The default control font is 13.333px: Spleen 6x12.
CHAR = 6.0
LINE = 12.0
# A text input: content plus 2px padding and 2px border on each side.
INPUT_W = 20 * CHAR + 8
INPUT_H = LINE + 6
BASE = "<!DOCTYPE html><style>body{margin:0;width:600px}</style><body>"
PNG = "data:image/png;base64," + base64.b64encode(
    renderer.encode_png(1, 1, b"\xff\x00\x00\xff")
).decode("ascii")


def page_of(html: str) -> renderer.Page:
    return renderer.Page(dom.parse(BASE + html))


def boxes(root):
    stack = [root]
    while stack:
        box = stack.pop()
        yield box
        stack.extend(reversed(box.children))
        for line in getattr(box, "lines", ()):
            for frag in line.fragments:
                if isinstance(frag.box, ReplacedBox):
                    yield frag.box


def layout(html: str):
    return page_of(html).layout(width=800.0)


def find(root, element_id: str):
    for box in boxes(root):
        element = box.element
        if (
            isinstance(box, (BlockBox, ReplacedBox))
            and not getattr(box, "is_anonymous", False)
            and hasattr(element, "get_attribute")
            and element.get_attribute("id") == element_id
        ):
            return box
    raise AssertionError(f"no box for #{element_id}")


def size_of(html: str, element_id: str = "c") -> tuple[float, float]:
    rect = find(layout(html), element_id).border_box
    return rect.width, rect.height


def rect_of(html: str, element_id: str = "c"):
    rect = find(layout(html), element_id).border_box
    return rect.x, rect.y, rect.width, rect.height


def texts(html: str) -> list[str]:
    return [
        command.text
        for command in page_of(html).display_list(width=800.0)
        if isinstance(command, DrawText)
    ]


def commands(html: str, kind: type):
    return [c for c in page_of(html).display_list(width=800.0) if isinstance(c, kind)]


def grid(html: str, columns: int = 60, **options) -> list[str]:
    page = renderer.Page(dom.parse("<!DOCTYPE html><body>" + html))
    text = TextBackend(columns=columns, **options).render(page).to_string()
    return [line.strip() for line in text.split("\n") if line.strip()]


# Every control, with and without a value


@pytest.mark.parametrize(
    "kind",
    [
        "",
        "text",
        "search",
        "email",
        "url",
        "tel",
        "number",
        "date",
        "month",
        "week",
        "time",
        "datetime-local",
        "TEXT",
        "nonsense",
    ],
)
def test_text_like_inputs(kind):
    attribute = f"type='{kind}'" if kind else ""
    assert size_of(f"<input id=c {attribute}>") == (INPUT_W, INPUT_H)
    assert texts(f"<input {attribute} value=ab12>") == ["ab12"]
    assert texts(f"<input {attribute}>") == []


def test_input_value_loses_line_breaks():
    assert texts("<input value='a&#10;b&#13;c'>") == ["abc"]


@pytest.mark.parametrize(
    ("html", "label"),
    [
        ("<input type=submit>", "Submit"),
        ("<input type=reset>", "Reset"),
        ("<input type=button>", None),
        ("<input type=submit value=Go>", "Go"),
        ("<input type=submit value=''>", None),
        ("<input type=reset value=''>", None),
        ("<input type=button value=Press>", "Press"),
        ("<button>Send</button>", "Send"),
        ("<button></button>", None),
    ],
)
def test_button_labels(html, label):
    assert texts(html) == ([] if label is None else [label])


def test_button_sizes():
    # Border box: 6px padding and 2px border a side.
    assert size_of("<input id=c type=submit>") == (6 * CHAR + 16, INPUT_H)
    assert size_of("<input id=c type=submit value=''>") == (16.0, INPUT_H)
    assert size_of("<button id=c>Go</button>") == (2 * CHAR + 16, INPUT_H)
    # An empty <button> has no line; an empty input button keeps one.
    assert size_of("<button id=c></button>") == (16.0, 6.0)


@pytest.mark.parametrize("kind", ["checkbox", "radio"])
def test_toggles(kind):
    assert size_of(f"<input id=c type={kind}>") == (13.0, 13.0)
    for attributes in ("", "checked", "disabled", "checked disabled"):
        images = commands(f"<input type={kind} {attributes}>", DrawImage)
        assert len(images) == 1
    plain = commands(f"<input type={kind}>", DrawImage)[0].image
    checked = commands(f"<input type={kind} checked>", DrawImage)[0].image
    assert plain.rgba != checked.rgba


def test_radio_is_round_and_checkbox_square():
    radio = commands("<input type=radio>", DrawImage)[0].image
    box = commands("<input type=checkbox>", DrawImage)[0].image
    assert radio.rgba[3] == 0  # transparent corner
    assert box.rgba[3] == 255


def test_accent_color():
    image = commands(
        "<input type=checkbox checked style='accent-color:#ff0000'>", DrawImage
    )[0].image
    assert bytes((255, 0, 0, 255)) in image.rgba
    assert bytes((0, 120, 215, 255)) not in image.rgba


MODERN_RED = [
    "color(srgb 1 0 0)",
    "color-mix(in srgb, red, red)",
    "lab(54.29% 80.8 69.89)",
    "oklch(62.8% 0.2577 29.23)",
]


@pytest.mark.parametrize("color", MODERN_RED)
@pytest.mark.parametrize("kind", ["checkbox", "radio"])
def test_accent_color_in_modern_formats(kind, color):
    html = f"<input type={kind} checked style='accent-color:{color}'>"
    image = commands(html, DrawImage)[0].image
    pixels = {image.rgba[i : i + 4] for i in range(0, len(image.rgba), 4)}
    assert any(r >= 254 and g <= 1 and b <= 1 and a == 255 for r, g, b, a in pixels)


@pytest.mark.parametrize("color", MODERN_RED)
def test_select_arrow_color_in_modern_formats(color):
    html = f"<select style='color:{color}'><option>a</select>"
    image = commands(html, DrawImage)[0].image
    inked = [image.rgba[i : i + 4] for i in range(0, len(image.rgba), 4)]
    inked = [p for p in inked if p[3]]
    assert inked
    assert all(r >= 254 and g <= 1 and b <= 1 for r, g, b, _ in inked)


def test_transparent_select_has_no_arrow():
    html = "<select style='color:transparent'><option>a</select>"
    assert commands(html, DrawImage) == []


def test_textarea():
    assert size_of("<textarea id=c></textarea>") == (20 * CHAR + 6, 2 * LINE + 6)
    assert texts("<textarea>\none\ntwo</textarea>") == ["one", "two"]
    assert texts("<textarea></textarea>") == []


def test_textarea_wraps_and_clips():
    html = "<textarea id=c cols=5 rows=2>aaa bbb ccc ddd</textarea>"
    box = find(layout(html), "c")
    assert box.border_box.height == 2 * LINE + 6
    assert box.overflow_clip
    assert len(box.lines) == 4


def test_input_type_image_is_an_image():
    assert texts("<input type=image alt=Go>") == ["[Go]"]
    html = f"<input id=c type=image src='{PNG}' width=30 height=20>"
    assert size_of(html) == (30.0, 20.0)
    assert commands(html, DrawImage)


@pytest.mark.parametrize("kind", ["file", "range", "color", "hidden"])
def test_types_left_for_later_draw_nothing(kind):
    html = f"<input type={kind} value=x>"
    assert texts(html) == []
    assert not any(isinstance(box, ControlBox) for box in boxes(layout(html)))


# Placeholders, disabled and checked state


def test_placeholder():
    assert texts("<input placeholder=Find>") == ["Find"]
    assert texts("<input value=x placeholder=Find>") == ["x"]
    assert texts("<textarea placeholder=Find></textarea>") == ["Find"]
    assert texts("<textarea placeholder=Find>y</textarea>") == ["y"]
    assert texts("<input type=date placeholder=Find>") == []


def test_placeholder_uses_the_pseudo_element_style():
    default = commands("<input placeholder=Find>", DrawText)[0]
    assert default.color == (118, 118, 118, 255)
    styled = commands(
        "<style>input::placeholder{color:#ff0000}</style><input placeholder=Find>",
        DrawText,
    )[0]
    assert styled.color == (255, 0, 0, 255)


def test_disabled_text_is_gray():
    for html in (
        "<input disabled value=x>",
        "<button disabled>x</button>",
        "<select disabled><option>x</select>",
        "<textarea disabled>x</textarea>",
        "<fieldset disabled><input value=x></fieldset>",
    ):
        assert commands(html, DrawText)[0].color == (118, 118, 118, 255)


def hook(monkeypatch, states: dict[str, str]) -> None:
    """Give elements a ``pseudo_class_state`` hook, keyed by their ``id``."""

    def state(element, name):
        return True if states.get(element.get_attribute("id")) == name else None

    monkeypatch.setattr(dom.Element, "pseudo_class_state", state, raising=False)


@pytest.mark.parametrize(("kind", "mark"), [("checkbox", "[x]"), ("radio", "(*)")])
def test_checked_follows_the_state_hook(monkeypatch, kind, mark):
    hook(monkeypatch, {"c": "checked"})
    assert grid(f"<input id=c type={kind}>") == [mark]


def test_disabled_and_selected_follow_the_state_hook(monkeypatch):
    hook(monkeypatch, {"c": "disabled", "b": "checked"})
    drawn = commands(
        "<input id=c value=x><select><option>a<option id=b>b</select>", DrawText
    )
    assert [c.text for c in drawn if c.text.strip()] == ["x", "b"]
    assert drawn[0].color == (118, 118, 118, 255)


# Sizes


@pytest.mark.parametrize(
    ("attribute", "chars"),
    [
        ("size=5", 5),
        ("size=0", 20),
        ("size=abc", 20),
        ("size=-3", 20),
        ("size=''", 20),
        ("size=' 7px'", 7),
    ],
)
def test_size_attribute(attribute, chars):
    assert size_of(f"<input id=c {attribute}>")[0] == chars * CHAR + 8


def test_size_applies_only_to_text_types():
    assert size_of("<input id=c type=number size=3>")[0] == INPUT_W


@pytest.mark.parametrize(
    ("attributes", "width", "height"),
    [
        ("cols=5 rows=4", 5 * CHAR + 6, 4 * LINE + 6),
        ("cols=0 rows=x", 20 * CHAR + 6, 2 * LINE + 6),
    ],
)
def test_cols_and_rows(attributes, width, height):
    assert size_of(f"<textarea id=c {attributes}></textarea>") == (width, height)


@pytest.mark.parametrize(
    "html",
    [
        "<input id=c size=99999999999999999999>",
        "<textarea id=c cols=999999999 rows=999999999>a</textarea>",
        "<select id=c size=999999999><option>a</select>",
    ],
)
def test_huge_attributes_are_bounded(html):
    width, height = size_of(html)
    assert width <= 1000 * CHAR + 10
    assert height <= 1000 * (LINE + 1) + 10
    assert grid(html, columns=40)


@pytest.mark.parametrize(
    "html",
    [
        "<input style='width:1e9px;height:1e9px'>",
        "<textarea style='width:1e9px;height:1e9px'>a</textarea>",
        "<button style='width:1e9px;height:1e9px'>a</button>",
        "<input type=checkbox checked style='width:1e9px;height:1e9px'>",
    ],
)
def test_huge_css_sizes_are_bounded(html):
    page = renderer.Page(dom.parse("<body>" + html))
    TextBackend(columns=40).render(page)
    page.paint(renderer.RasterBackend(64, 64))


@pytest.mark.parametrize(
    ("style", "size"),
    [
        ("width:300px", (308, INPUT_H)),
        ("height:40px", (INPUT_W, 46)),
        ("width:50%", (308, INPUT_H)),
        ("width:300px;box-sizing:border-box", (300, INPUT_H)),
        ("height:40px;box-sizing:border-box", (INPUT_W, 40)),
        ("min-width:300px", (308, INPUT_H)),
        ("max-width:50px", (58, INPUT_H)),
        ("padding:10px", (20 * CHAR + 24, LINE + 24)),
    ],
)
def test_css_sizes(style, size):
    assert size_of(f"<input id=c style='{style}'>") == size


def test_checkbox_takes_css_size():
    html = "<input id=c type=checkbox style='width:40px;height:20px'>"
    assert size_of(html) == (40.0, 20.0)
    (image,) = commands(html, DrawImage)
    assert (image.rect.width, image.rect.height) == (20.0, 20.0)


def test_percentage_width_shrinks_min_content_only():
    # max-content keeps the intrinsic size, min-content drops to nothing.
    shrink = "<span style='display:inline-block' id=s><input style='width:50%'></span>"
    assert size_of(shrink, "s")[0] == INPUT_W
    narrow = "<div id=s style='width:min-content'><input style='width:50%'>aa</div>"
    assert size_of(narrow, "s")[0] == 16.0


# Layout modes


@pytest.mark.parametrize(
    "html",
    [
        "<input id=c style='display:block'>",
        "<input id=c style='float:left'>",
        "<div style='display:flex'><input id=c></div>",
        "<table><tr><td><input id=c></table>",
        "<div style='position:relative'><input id=c style='position:absolute'></div>",
        "<input id=c style='position:fixed'>",
        "<input id=c style='display:table-cell'>",
        "<input id=c style='display:flex'>",
        "<div style='display:flex;width:50px'><input id=c></div>",
    ],
)
def test_auto_width_is_the_controls_own(html):
    assert size_of(html) == (INPUT_W, INPUT_H)


@pytest.mark.parametrize(
    "control",
    [
        "<button id=c>ab</button>",
        "<select id=c><option>ab</select>",
        "<textarea id=c></textarea>",
    ],
)
def test_block_controls_do_not_stretch(control):
    html = control.replace("id=c", "id=c style='display:block'")
    assert size_of(html)[0] < 140


def test_auto_margins_centre_a_block_control():
    x = rect_of("<input id=c style='display:block;margin:0 auto'>")[0]
    assert x == (600 - INPUT_W) / 2


@pytest.mark.parametrize(
    "wrapper",
    [
        "<div style='display:flex;flex-direction:column;width:400px'>{}</div>",
        "<div style='display:grid;grid-template-columns:400px'>{}</div>",
        "<div style='position:relative;width:420px'>{}</div>",
    ],
)
def test_stretching_contexts(wrapper):
    style = "position:absolute;left:10px;right:10px" if "relative" in wrapper else ""
    html = wrapper.format(f"<input id=c style='{style}'>")
    assert size_of(html)[0] == 400


def test_flex_row_stretches_height_and_centres_the_text():
    html = "<div style='display:flex;height:60px'><input id=c value=Hg></div>"
    assert size_of(html) == (INPUT_W, 60.0)
    (text,) = commands(html, DrawText)
    assert text.origin.y == pytest.approx(
        commands("<input value=Hg>", DrawText)[0].origin.y + 21
    )


@pytest.mark.parametrize(
    "html",
    [
        "<input value=Hg style='height:40px;box-sizing:content-box'>",
        "<input type=submit value=Hg style='height:46px'>",
        "<button style='height:46px'>Hg</button>",
        "<button style='height:46px'><div>Hg</div></button>",
        "<select style='height:46px'><option>Hg</select>",
    ],
)
def test_a_tall_control_centres_its_text(html):
    normal = html.split(" style=")[0] + ">" + html.split("'>")[1]

    def inside(source: str) -> tuple[float, float]:
        source = source.replace(">", " id=c>", 1)
        box = rect_of(source)
        return commands(source, DrawText)[0].origin.y - box[1], box[3]

    tall_y, tall_height = inside(html)
    low_y, low_height = inside(normal)
    assert tall_y - low_y == pytest.approx((tall_height - low_height) / 2)


def test_textarea_text_stays_at_the_top():
    low = commands("<textarea>a</textarea>", DrawText)[0].origin.y
    tall = commands("<textarea style='height:80px'>a</textarea>", DrawText)[0].origin.y
    assert low == tall


def test_text_align():
    left = commands("<input value=ab>", DrawText)[0].origin.x
    right = commands("<input value=ab style='text-align:right'>", DrawText)[0].origin.x
    centre = commands("<input value=ab style='text-align:center'>", DrawText)[
        0
    ].origin.x
    assert right - left == 18 * CHAR
    assert centre - left == 9 * CHAR
    button = commands("<input type=submit value=ab style='width:100px'>", DrawText)[0]
    assert button.origin.x == 50 - CHAR


def test_long_value_is_clipped_on_one_line():
    html = f"<input id=c value='{'word ' * 40}'>"
    box = find(layout(html), "c")
    assert box.border_box.height == INPUT_H
    assert len(box.lines) == 1
    assert box.overflow_clip
    target = renderer.RasterBackend(400, 30)
    page_of(f"<input value='{'W' * 200}'>").paint(target)
    image = target.to_image()
    right_of_box = image.rgba[(8 * 400 + 140) * 4 : (8 * 400 + 400) * 4]
    assert set(right_of_box) == {255}


def test_text_after_a_control_is_on_its_baseline():
    html = "<input value=Hg> <span>Hg</span>"
    first, second = commands(html, DrawText)[0], commands(html, DrawText)[-1]
    assert second.origin.x >= INPUT_W
    empty = "<input id=c><span>Hg</span>"
    filled = "<input id=c value=Hg><span>Hg</span>"
    assert (
        commands(empty, DrawText)[-1].origin.y
        == commands(filled, DrawText)[-1].origin.y
    )
    assert first.origin.y > 0


def test_checkbox_sits_on_the_baseline_with_its_border_box():
    html = "<input id=c type=checkbox style='margin:10px 0 20px'>Hg"
    root = layout(html)
    box = find(root, "c")
    line = next(b for b in boxes(root) if getattr(b, "lines", None)).lines[0]
    assert box.border_box.bottom == line.baseline


def test_textarea_sits_in_a_line_with_its_margin_box():
    root = layout("<textarea id=c style='margin-bottom:20px'></textarea>Hg")
    box = find(root, "c")
    line = next(
        b for b in boxes(root) if getattr(b, "lines", None) and b is not box
    ).lines[0]
    assert box.border_box.bottom + 20 == line.baseline


# <button>


def test_button_with_mixed_content():
    html = (
        f"<button id=c><img src='{PNG}' width=20 height=40> <b>bold</b><br>two</button>"
    )
    assert [t for t in texts(html) if t.strip()] == ["bold", "two"]
    assert len(commands(html, DrawImage)) == 1
    width, height = size_of(html)
    assert width == 20 + 5 * 8 + 16 or width > 40
    assert height > 40 + LINE


def test_flex_button():
    html = (
        "<button id=c style='display:flex;width:200px'>"
        "<span id=a>a</span><span id=b>b</span></button>"
    )
    assert size_of(html) == (200.0, INPUT_H)
    a = find(layout(html), "a").border_box
    b = find(layout(html), "b").border_box
    assert (a.x, b.x) == (8.0, 14.0)


def test_pseudo_elements_on_button():
    assert texts("<style>button::before{content:'+'}</style><button>a</button>") == [
        "+a"
    ]


# <select>


@pytest.mark.parametrize(
    ("options", "shown"),
    [
        ("<option>a<option>b", "a"),
        ("<option>a<option selected>b<option>c", "b"),
        ("<option selected>a<option selected>b<option>c", "b"),
        ("<option disabled>a<option>b", "b"),
        ("<option disabled selected>a<option>b", "a"),
        ("<optgroup label=g><option>x</optgroup><option>y", "x"),
        ("<optgroup disabled label=g><option>x</optgroup><option>y", "y"),
        ("<option label=Label>text", "Label"),
        ("<option label=''>text", "text"),
        ("<option>  two \n  words  ", "two words"),
    ],
)
def test_selected_option(options, shown):
    assert texts(f"<select>{options}</select>") == [shown]


def test_select_is_as_wide_as_its_widest_option():
    html = "<select id=c><option selected>a<option>abcdefghij</select>"
    # 10 characters, 4px before the label, 16px for the arrow, 1px borders.
    assert size_of(html) == (10 * CHAR + 22, LINE + 4)
    assert len(commands(html, DrawImage)) == 1


@pytest.mark.parametrize("html", ["<select id=c></select>", "<select id=c> </select>"])
def test_select_without_options(html):
    assert size_of(html) == (22.0, LINE + 4)
    assert texts(html) == []


def test_select_without_appearance_has_no_arrow():
    html = "<select id=c style='appearance:none'><option>ab</select>"
    assert size_of(html) == (2 * CHAR + 2, LINE + 2)
    assert not commands(html, DrawImage)


def test_narrow_select_cuts_the_label():
    assert texts("<select style='width:40px'><option>abcdefgh</select>") == ["abc"]


def test_options_make_no_boxes_of_their_own():
    root = layout("<select><option>a<option>b</select>")
    assert not any(isinstance(box, InlineBox) for box in boxes(root))


@pytest.mark.parametrize(
    ("attributes", "rows"),
    [
        ("multiple", 4),
        ("size=3", 3),
        ("multiple size=6", 6),
        ("multiple size=1", 1),
        ("multiple size=0", 4),
    ],
)
def test_list_box_rows(attributes, rows):
    html = f"<select id=c {attributes}><option>a<option>b</select>"
    assert size_of(html)[1] == rows * (LINE + 1) + 2


def test_size_one_is_a_dropdown():
    assert size_of("<select id=c size=1><option>a</select>")[1] == LINE + 4


def test_list_box_shows_groups_selection_and_disabled():
    html = (
        "<select multiple><option selected>a<option disabled>b"
        "<optgroup label=Group><option>c</optgroup></select>"
    )
    drawn = commands(html, DrawText)
    assert [c.text for c in drawn] == ["a", "b", "Group", "c"]
    assert drawn[1].color == (118, 118, 118, 255)
    assert drawn[3].origin.x > drawn[2].origin.x
    highlight = (206, 206, 206, 255)
    assert any(c.color == highlight for c in commands(html, FillRect))


def test_list_box_scrolls_to_the_selection():
    options = "".join(f"<option>o{i}" for i in range(9))
    options = options.replace("<option>o5", "<option selected>o5")
    drawn = texts(f"<select size=3>{options}</select>")
    assert drawn[:3] == ["o3", "o4", "o5"]


@pytest.mark.parametrize("attributes", ["", "multiple", "size=5"])
def test_many_options_take_linear_time(attributes):
    def seconds(count: int) -> float:
        html = f"<select {attributes}>" + "<option>x y" * count + "</select>"
        best = float("inf")
        for _ in range(2):
            page = page_of(html)
            start = time.perf_counter()
            page.display_list(width=800.0)
            best = min(best, time.perf_counter() - start)
        return best

    small = seconds(2000)
    assert seconds(10_000) < max(0.05, small) * 15


# Passwords


@pytest.mark.parametrize(
    "html",
    [
        "<input type=password value=s3cr3t>",
        "<input type=PASSWORD value=s3cr3t placeholder=p>",
        "<a href=x><input type=password value=s3cr3t></a>",
        "<input type=password value=s3cr3t style='width:10px'>",
    ],
)
def test_password_value_appears_nowhere(html):
    page = page_of(html)
    assert "s3cr3t" not in repr(list(page.display_list(width=800.0)))
    text_grid = TextBackend(columns=40).render(page)
    for output in (text_grid.to_string(references=True), text_grid.to_ansi()):
        assert "s3" not in output


def test_password_shows_one_mark_per_character():
    assert texts("<input type=password value=abc>") == ["•" * 3]
    assert grid("<input type=password value=abc size=5>") == ["[***__]"]


# Author CSS


def test_author_css_gives_a_plain_box():
    html = "<input id=c value=x style='border:0;background:none;appearance:none;padding:0'>"
    assert size_of(html) == (20 * CHAR, LINE)
    assert texts(html) == ["x"]
    assert not commands(html, FillRect)
    assert not commands(html, DrawImage)


@pytest.mark.parametrize("kind", ["checkbox", "radio"])
def test_appearance_none_toggle_is_plain_css(kind):
    html = f"<input id=c type={kind} checked style='appearance:none'>"
    assert size_of(html) == (0.0, 0.0)
    assert not commands(html, DrawImage)
    sized = html.replace("appearance:none", "appearance:none;width:9px;height:9px")
    assert size_of(sized) == (9.0, 9.0)


# Text mode


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<input value=ab size=6>", "[ab____]"),
        ("<input size=4>", "[____]"),
        ("<input size=8 placeholder=find>", "[find____]"),
        ("<input size=6 value='a b'>", "[a b___]"),
        ("<input size=6 value=ab style='text-align:right'>", "[____ab]"),
        ("<input size=4 value=abcdefgh>", "[abcd]"),
        ("<input type=submit value=Go>", "[ Go ]"),
        ("<button>Go</button>", "[ Go ]"),
        ("<input type=submit value=''>", "[  ]"),
        ("<input type=checkbox>", "[ ]"),
        ("<input type=checkbox checked>", "[x]"),
        ("<input type=radio>", "( )"),
        ("<input type=radio checked>", "(*)"),
        ("<select><option>one<option>three</select>", "[one   v]"),
        ("<button style='display:flex'>Go</button>", "[ Go ]"),
        ("<button style='display:block'><div>Go</div></button>", "[ Go ]"),
        ("<input size=4 style='appearance:none;border:0;padding:0'>", "[____]"),
        ("<input type=checkbox checked style='appearance:none'>", "[x]"),
        ("<input type=checkbox style='appearance:none'>", "[ ]"),
        ("<input size=4 style='padding:40px 90px;border:9px solid'>", "[____]"),
        ("<input size=4 style='height:2px'>", "[____]"),
    ],
)
def test_text_mode(html, expected):
    assert grid(html) == [expected]


def test_text_mode_is_ascii():
    html = (
        "<input type=password value=ab><input type=checkbox checked>"
        "<input type=radio checked><select><option>a</select><button>b</button>"
        "<textarea>c</textarea><select multiple><option selected>d</select>"
    )
    for ascii_only in (False, True):
        assert all(line.isascii() for line in grid(html, ascii=ascii_only))


def test_text_mode_controls_never_overlap_neighbours():
    html = "a<input size=2>b<button>c</button>d<input type=checkbox>e"
    assert grid(html) == ["a[__]b[ c ]d[ ]e"]


def test_text_mode_textarea_and_list_box():
    assert grid("<textarea cols=6 rows=3>ab\ncd</textarea>") == [
        "[ab    ]",
        "[cd    ]",
        "[      ]",
    ]
    html = "<select multiple size=4><option>ab<optgroup label=G><option>c</select>"
    assert grid(html) == ["[ab ]", "[G  ]", "[  c]", "[   ]"]


@pytest.mark.parametrize("layout_name", ["auto", "fixed"])
def test_text_mode_control_in_a_narrow_cell(layout_name):
    html = (
        f"<table style='width:16px;table-layout:{layout_name}'><tr>"
        "<td><input value=abc><td><select><option>abcdef</select>"
        "<td><textarea>abc</textarea></table>"
    )
    lines = grid(html)
    if layout_name == "auto":
        joined = "".join(lines)
        assert "[abc_" in joined
        assert "[abcdef v]" in joined


def test_text_mode_tall_input_draws_one_bracketed_row():
    assert grid("<input size=3 style='height:64px'>") == ["[___]"]


def test_control_in_a_link():
    lines = grid("<a href=/x><button>Go</button></a>")
    assert lines == ["[ Go ]"]


# Glyphs


@pytest.mark.parametrize("height", [12, 16, 24, 32, 64])
def test_marker_glyphs_exist_at_every_size(height):
    font = load_spleen_font(height)
    for codepoint in (0x2022, 0x25E6, 0x25AA):
        glyph = font.glyph(codepoint)
        assert glyph is not font.replacement_glyph
        assert any(glyph.rows)
    assert font.glyph(0x25E6).rows != font.glyph(0x2022).rows


@pytest.mark.parametrize("size", [12, 16, 24])
def test_nested_list_has_no_replacement_boxes(size):
    html = f"<ul style='font-size:{size}px'><li>a<ul><li>b<ul><li>c</ul></ul></ul>"
    markers = [t.strip() for t in texts(html)]
    assert [t for t in markers if len(t) == 1 and t in "•◦▪"] == [
        "•",
        "◦",
        "▪",
    ]
    font = load_spleen_font(size)
    for marker in "•◦▪":
        assert ord(marker) in font.glyphs


# A search page in the style of google.com


SEARCH_PAGE = """<style>body{text-align:center}
span.w{display:inline-block;border:1px solid #f8f9fa}</style>
<form action=/search><input id=q name=q size=57 title=Search><br>
<span class=w><input id=a type=submit value="Seeker Search"></span>
<span class=w><input id=b type=submit value="I'm Feeling Lucky"></span></form>"""


def test_search_page():
    root = layout(SEARCH_PAGE)
    query = find(root, "q").border_box
    assert query.width == 57 * CHAR + 8
    assert query.x == (600 - query.width) / 2
    a = find(root, "a").border_box
    b = find(root, "b").border_box
    assert a.y == b.y > query.bottom - 1
    assert a.right < b.x
    assert (a.x - 1) + (b.right + 1) == pytest.approx(600, abs=1)
    drawn = [t for t in texts(SEARCH_PAGE) if t.strip()]
    assert drawn == ["Seeker Search", "I'm Feeling Lucky"]
    lines = grid(SEARCH_PAGE, columns=80)
    assert lines == [
        "[" + "_" * 57 + "]",
        "[ Seeker Search ] [ I'm Feeling Lucky ]",
    ]
