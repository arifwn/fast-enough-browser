"""Tests of the progress reports and cancellation of ``renderer`` (ADR 0020)."""

import base64
import dataclasses
import threading
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.renderer import (
    DecodedImage,
    Image,
    ImageDecodeError,
    ImageFrame,
    Page,
    RasterBackend,
    TextBackend,
    decode_image,
    encode_png,
)
from fastenough.renderer.svg import SvgImage
from fastenough.utils.progress import ProgressCancelled

RED = encode_png(2, 2, bytes([200, 0, 0, 255]) * 4)
DATA_URL = "data:image/png;base64," + base64.b64encode(RED).decode()

SEQUENCE_HTML = (
    "<style>p { margin: 0 }</style><link rel=stylesheet href=a.css>"
    "<link rel=stylesheet href=missing.css><p>text</p><img src=i.png>"
    "<img src=broken.png><div style='height:4px;background:url(bg.png)'></div>"
)
# Every layout mode, floats and positioned boxes, small enough to run often:
# the styles are attributes, so that the sheets have few tokens to cancel at.
CANCEL_HTML = (
    "<link rel=stylesheet href=a.css>"
    "<div style='float:left;width:12px'>f</div>one two"
    "<div style='display:flex'><i>a</i><i>b</i></div>"
    "<div style='display:grid'><b>c</b></div><table><tr><td>e<td>f</table>"
    "<div style='position:relative;z-index:1'>r<span style='position:absolute;"
    "top:1px;left:3px'>abs</span></div><img src=i.png><img src=broken.png>"
    f"<img src='{DATA_URL}'><p style='height:2px;background:url(bg.png)'></p>"
    "<img srcset='s.png 2x'><picture><source srcset=p.png><img></picture>"
    "<img src=v.svg alt=v><img src=w.svg>"
    "<img src=lossy.webp><img src=lossless.webp>"
    "<div style='display:-webkit-box;-webkit-box-orient:vertical;"
    "-webkit-line-clamp:1'>clamped<br>gone</div>"
    "<div style='text-wrap:balance;width:90px'>one two three four five</div>"
    "<p style='letter-spacing:2px;width:40px;overflow:hidden;"
    "text-overflow:ellipsis;white-space:nowrap'>spaced<sup>up</sup></p>"
    # Step 6c-4b: a counter page.
    "<style>.k::before{content:counters(c,'.') ' '}</style>"
    "<ol style='counter-reset:c'><li class=k style='counter-increment:c'>n"
    "<li class=k style='counter-increment:c'>m</ol>"
    # A ratio box and a stretched box.
    "<div style='width:20px;aspect-ratio:2'>r</div>"
    "<div style='display:inline-block;width:stretch;margin:0 3px'>s</div>"
    # Step 6e-2: inline SVG with <defs>, <symbol>, <use>, <g>, <path>.
    "<svg width='20' height='20' viewBox='0 0 10 10'>"
    "<defs><symbol id='csym' viewBox='0 0 10 10'>"
    "<rect width='10' height='10' fill='red'/></symbol></defs>"
    "<use href='#csym'/>"
    "<g><path d='M0 0 L10 10' stroke='blue'/></g></svg>"
)
_WEBP_DATA = Path(__file__).parent / "data" / "webp"
# Lossy with alpha, and lossless with transforms: each reports from its loops.
WEBP = {
    "lossy.webp": (_WEBP_DATA / "alph--packed-gradient.webp").read_bytes(),
    "lossless.webp": (_WEBP_DATA / "written-color-transform.webp").read_bytes(),
}
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 1"/>'


def load(url):
    name = url.rsplit("/", 1)[-1]
    if name == "a.css":
        return "@import 'b.css'; p{margin:0}"
    if name == "b.css":
        return "b{color:red}"
    if name.endswith(".svg"):
        return SVG
    if name.endswith(".png"):
        return b"not an image" if name == "broken.png" else RED
    if name in WEBP:
        return WEBP[name]
    return None


def make_page(html, progress=None, **kwargs):
    kwargs.setdefault("loader", load)
    return Page(
        dom.parse(html),
        viewport_width=100,
        viewport_height=60,
        url="https://x/",
        progress=progress,
        **kwargs,
    )


def dump_boxes(box):
    out = []
    stack = [box]
    while stack:
        current = stack.pop()
        out.append(
            (
                type(current).__name__,
                current.border_box,
                current.padding,
                current.margin,
                [
                    (line.rect, [(f.rect, f.text) for f in line.fragments])
                    for line in getattr(current, "lines", ())
                ],
            )
        )
        stack.extend(getattr(current, "children", ()))
    return out


def dump_commands(display_list):
    """The commands, with the pixels of an image in its place."""
    return [
        (
            type(command).__name__,
            [
                (value.width, value.height, value.rgba)
                if isinstance(value, Image)
                else ("svg", value.natural, value.rasterize(20, 20))
                if isinstance(value, SvgImage)
                else value
                for value in (
                    getattr(command, f.name) for f in dataclasses.fields(command)
                )
            ],
        )
        for command in display_list
    ]


def raster(page):
    target = RasterBackend(100, 60)
    page.paint(target)
    return target.to_image().rgba


def outcome(page):
    """Everything a page produces, to compare two runs."""
    produced = (
        dump_boxes(page.layout()),
        dump_commands(page.display_list()),
        raster(page),
        TextBackend(columns=30).render(page).to_string(references=True),
    )
    errors = {url: repr(error) for url, error in page.image_errors.items()}
    return (*produced, errors)


def test_works_parents_and_resources(make_events, every_report):
    events = make_events()
    page = make_page(SEQUENCE_HTML, events)
    page.display_list()
    events.finish()
    names = {e.id: e.work for e in events.events}
    starts = [
        (e.work, e.resource and e.resource.removeprefix("https://x/"), e.parent)
        for e in events.events
        if e.phase == "start"
    ]
    assert [
        (work, resource, names.get(parent)) for work, resource, parent in starts
    ] == [
        ("parse-stylesheet", None, None),
        ("fetch", "a.css", None),
        ("parse-stylesheet", "a.css", None),
        ("fetch", "b.css", "parse-stylesheet"),
        ("parse-stylesheet", "b.css", "parse-stylesheet"),
        ("fetch", "missing.css", None),
        ("style", "", None),
        ("fetch", "i.png", "style"),
        ("decode-image", "i.png", "style"),
        ("fetch", "broken.png", "style"),
        ("decode-image", "broken.png", "style"),
        ("layout", "", None),
        ("paint", "", None),
        ("fetch", "bg.png", "paint"),
        ("decode-image", "bg.png", "paint"),
    ]
    (broken,) = [e for e in events.events if e.work == "decode-image" and e.error]
    assert broken.error is page.image_errors["https://x/broken.png"]
    assert broken.error.__traceback__ is None
    count = len(events.events)
    page.display_list()
    page.layout()
    assert len(events.events) == count


def test_results_are_the_same_with_a_callback(make_events, every_report):
    events = make_events()
    assert outcome(make_page(CANCEL_HTML, events)) == outcome(make_page(CANCEL_HTML))
    events.finish()
    works = {(e.phase, e.work) for e in events.events}
    assert {("step", w) for w in ("style", "layout", "paint")} <= works


def test_steps_count_elements_boxes_and_commands(make_events, every_report):
    events = make_events()
    page = make_page("<p>a</p><p>b</p>", events)
    display_list = page.display_list()
    RasterBackend(100, 60)
    page.paint(RasterBackend(100, 60))
    events.finish()
    last = {e.id: e for e in events.events if e.phase == "step"}
    style, layout, _, drawing = (last[i] for i in sorted(last)[-4:])
    assert (style.work, style.done, style.total) == ("style", 5, None)
    # ``head`` has no box.
    assert (layout.work, layout.done) == ("layout", 4)
    assert (drawing.work, drawing.done) == ("paint", len(display_list))
    assert drawing.total == len(display_list)


class OtherTarget:
    """A raster target that knows nothing about progress."""

    width = 100

    def draw(self, display_list, offset=(0.0, 0.0)):
        self.drawn = len(display_list)


def test_a_target_with_its_own_draw_has_no_steps(make_events, every_report):
    events = make_events()
    page = make_page("<p>a</p>", events)
    page.display_list()
    count = len(events.events)
    target = OtherTarget()
    page.paint(target)
    assert target.drawn
    assert [e.phase for e in events.events[count:]] == ["start", "end"]


def test_a_target_may_hide_its_draw_behind_getattr(make_events):
    class Wrapper:
        def __init__(self, target):
            self.target = target

        def __getattr__(self, name):
            return getattr(self.target, name)

    target = OtherTarget()
    make_page("<p>a</p>", make_events()).paint(Wrapper(target))
    assert target.drawn


@pytest.mark.parametrize("style", ["white-space:nowrap", "float:left"])
@pytest.mark.parametrize("text", ["ab ", "\u6f22"])
def test_long_text_reports_before_its_first_line_ends(
    make_events, monkeypatch, style, text
):
    """Text is measured for a while before a line is finished."""
    monkeypatch.setattr("fastenough.utils.progress._INTERVAL", 0.0)
    events = make_events()
    make_page(f"<p style='{style}'>{text * 40_000}</p>", events).layout()
    steps = [e for e in events.finish() if (e.phase, e.work) == ("step", "layout")]
    # 64 ticks of 256 pieces each.
    assert len(steps) >= 2


def run_steps(page):
    """The calls of :func:`outcome`, one by one."""
    return [
        page.layout,
        page.display_list,
        lambda: raster(page),
        lambda: TextBackend(columns=30).render(page),
    ]


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(CANCEL_HTML))
    all_events = make_events()
    page = make_page(CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    total = len(all_events.events)
    cancelled_at = set()
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page = make_page(CANCEL_HTML, events)
        except error as caught:
            # The style sheets are collected here: there is no page.
            assert caught is events.raised  # noqa: PT017
            assert len(events.events) == n
            last = events.events[-1]
            cancelled_at.add((last.phase, last.work))
            events.cancel_at = None
            page = make_page(CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                assert len(events.events) == n
                last = events.events[-1]
                cancelled_at.add((last.phase, last.work))
                # Nothing of the error is kept as data.
                assert not any(
                    isinstance(e, error) and str(e) == "cancel"
                    for e in page.image_errors.values()
                )
                call()
        events.finish()
        assert outcome(page) == expected, n
    assert {("step", w) for w in ("style", "layout", "paint")} <= cancelled_at
    assert {("step", "parse-stylesheet"), ("end", "decode-image")} <= cancelled_at


def test_a_broken_loader_stays_data_but_a_cancel_does_not(make_events):
    def fail(url):
        raise OSError("down")

    events = make_events()
    page = make_page("<img src=i.png>", events, loader=fail)
    page.layout()
    errors = [e.error for e in events.finish() if e.error]
    assert errors == [page.image_errors["https://x/i.png"]]

    def cancel(url):
        raise ProgressCancelled

    events = make_events()
    page = make_page("<img src=i.png>", events, loader=cancel)
    with pytest.raises(ProgressCancelled):
        page.layout()
    assert events.events[-1].phase == "start"
    assert page.image_errors == {}


class UserDecoder:
    mime_types = ("image/x-test",)

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.progress = None

    def matches(self, header):
        return header.startswith(b"TEST")

    def decode(self, data, request):
        self.progress = request.progress
        self.behaviour(request.progress)
        return DecodedImage((ImageFrame(Image(1, 1, bytes(4))),))


def nonsense(progress):
    for args in [(5, 10), (3, 4), (50, 2), ("a", None), (6, 1000), (-1, -1)]:
        progress(*args)
    for i in range(1000):
        progress(i, i // 2)


def swallow(progress):
    for i in range(3):
        try:
            progress(i, 3)
        except:  # noqa: E722, S110 - the point of the test
            pass


def wrap(progress):
    try:
        progress(1, 2)
    except BaseException as error:
        raise RuntimeError("wrapped") from error


def decode_with(behaviour, progress):
    return decode_image(b"TEST", decoders=(UserDecoder(behaviour),), progress=progress)


def test_a_decoder_without_knowledge_of_progress(make_events):
    events = make_events()
    page = make_page(
        "<img src=t>",
        events,
        loader=lambda url: b"TEST",
        image_decoders=(UserDecoder(lambda progress: None),),
    )
    page.layout()
    assert page.image_errors == {}
    events.finish()


def test_a_decoder_that_reports_nonsense_or_calls_late(make_events, every_report):
    events = make_events()
    decoder = UserDecoder(nonsense)
    page = make_page(
        "<img src=t>", events, loader=lambda url: b"TEST", image_decoders=(decoder,)
    )
    page.layout()
    events.finish()
    count = len(events.events)
    decoder.progress(1, 2)
    assert len(events.events) == count


@pytest.mark.parametrize("behaviour", [swallow, wrap])
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_a_decoder_cannot_keep_the_callbacks_exception(
    make_events, every_report, behaviour, error
):
    all_events = make_events()
    pages = {"loader": lambda url: b"TEST"}
    decoders = (UserDecoder(behaviour),)
    make_page("<img src=t>", all_events, image_decoders=decoders, **pages).layout()
    step = next(
        n
        for n, e in enumerate(all_events.events, 1)
        if (e.phase, e.work) == ("step", "decode-image")
    )
    events = make_events(step, error)
    page = make_page("<img src=t>", events, image_decoders=decoders, **pages)
    with pytest.raises(error) as caught:
        page.layout()
    assert caught.value is events.raised
    assert len(events.events) == step
    assert page.image_errors == {}
    page.layout()
    assert page.image_errors == {}


@pytest.mark.parametrize("behaviour", [swallow, wrap])
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_decode_image_raises_what_its_progress_raised(behaviour, error):
    raised = error("no")

    def cancel(done, total):
        raise raised

    with pytest.raises(error) as caught:
        decode_with(behaviour, cancel)
    assert caught.value is raised
    assert not isinstance(caught.value, ImageDecodeError)


def test_the_request_progress_is_not_part_of_the_request():
    decoder = UserDecoder(lambda progress: None)
    decode_image(b"TEST", decoders=(decoder,))
    assert decoder.progress is None
    from fastenough.renderer import DecodeRequest

    request = DecodeRequest(progress=print)
    assert request == DecodeRequest()
    assert "progress" not in repr(request)


@pytest.mark.slow
@pytest.mark.parametrize("name", ["png", "jpeg", "gif", "bmp", "webp"])
def test_builtin_decoders_report_and_give_the_same_pixels(name, every_report):
    from pathlib import Path

    directory = Path(__file__).parent / "data" / name
    pattern = "*.jpg" if name == "jpeg" else f"*.{name}"
    files = sorted(directory.rglob(pattern)) if directory.is_dir() else []
    samples = [f.read_bytes() for f in files] or [
        encode_png(40, 40, bytes(40 * 40 * 4))
    ]
    reported = 0
    for data in samples:
        calls = []
        try:
            expected = decode_image(data)
        except ImageDecodeError:
            continue
        result = decode_image(data, progress=lambda *args: calls.append(args))  # noqa: B023
        assert [f.image.rgba for f in result.frames] == [
            f.image.rgba for f in expected.frames
        ]
        done = [d for d, _ in calls]
        assert done == sorted(done)
        assert all(total is None or d <= total for d, total in calls)
        reported += bool(calls)
    assert reported


def test_two_threads_do_not_mix(make_events, every_report):
    collected = [make_events(), make_events()]

    def render(events):
        for _ in range(3):
            make_page(CANCEL_HTML, events).display_list()

    threads = [threading.Thread(target=render, args=(e,)) for e in collected]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    first, second = (events.finish() for events in collected)
    assert not {e.id for e in first} & {e.id for e in second}
    for events in (first, second):
        ids = {e.id for e in events}
        assert all(e.parent is None or e.parent in ids for e in events)


# --- DrawPath (step 6d) ----------------------------------------------------------------
def _path_commands():
    from fastenough.renderer import (
        DisplayList,
        DrawPath,
        FillRect,
        Path,
        PathBuilder,
        Rect,
        Stroke,
        Transform,
    )

    star = (
        PathBuilder()
        .move_to(20, 2)
        .line_to(26, 36)
        .line_to(2, 14)
        .line_to(38, 14)
        .line_to(14, 36)
        .close()
        .build()
    )
    return DisplayList(
        [
            FillRect(Rect(0, 0, 40, 40), (255, 255, 255, 255)),
            DrawPath(Path.ellipse(20, 20, 15), Transform(), (200, 0, 0, 255)),
            DrawPath(star, Transform.translate(0.25, 0), (0, 0, 200, 128), "evenodd"),
            DrawPath(
                Path.ellipse(20, 20, 12),
                Transform(),
                (0, 100, 0, 255),
                stroke=Stroke(3, dashes=(5, 3)),
            ),
            DrawPath(
                star, Transform(), (0, 0, 0, 200), stroke=Stroke(2, "round", "round")
            ),
        ]
    )


class _PathPage(Page):
    """A page whose display list is ours, so that ``paint`` reports the drawing."""

    commands = None

    def display_list(self, width=None):
        return self.commands


def _path_page(events=None):
    page = _PathPage(dom.parse("<p>x</p>"), progress=events)
    page.commands = _path_commands()
    return page


def _paint_path_page(page, rasterizer):
    target = RasterBackend(40, 40, path_rasterizer=rasterizer)
    page.paint(target)
    return bytes(target.rgba)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_draw_path_cancel_at_every_report(make_events, every_report, error):
    from fastenough.renderer import BuiltinPathRasterizer, DisplayList

    expected = _paint_path_page(_path_page(), BuiltinPathRasterizer())
    # What the buffer may hold after a cancel: the result of a whole number of commands.
    commands = list(_path_commands())
    states = set()
    for k in range(len(commands) + 1):
        target = RasterBackend(40, 40)
        target.draw(DisplayList(commands[:k]))
        states.add(bytes(target.rgba))
    assert expected in states

    all_events = make_events()
    _paint_path_page(_path_page(all_events), BuiltinPathRasterizer())
    total = len(all_events.events)
    assert any(e.phase == "step" and e.work == "paint" for e in all_events.events)
    for n in range(1, total + 1):
        events = make_events(n, error)
        rasterizer = BuiltinPathRasterizer()
        page = _path_page(events)
        target = RasterBackend(40, 40, path_rasterizer=rasterizer)
        try:
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            assert bytes(target.rgba) in states, n  # only whole masks were blended in
            # the cache holds no entry of a shape that did not finish: a repeat is right
            events.cancel_at = None
            target = RasterBackend(40, 40, path_rasterizer=rasterizer)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


def test_draw_path_reports_from_inside_a_long_shape(make_events, every_report):
    from fastenough.renderer import DisplayList, DrawPath, Path

    events = make_events()
    page = _PathPage(dom.parse("<p>x</p>"), progress=events)
    page.commands = DisplayList(
        [DrawPath(Path.ellipse(50, 50, 45), renderer_transform(), (0, 0, 0, 255))]
    )
    page.paint(RasterBackend(100, 100))
    steps = [e for e in events.finish() if (e.phase, e.work) == ("step", "paint")]
    assert len(steps) > 50  # a report for about every row, from inside the one command


def renderer_transform():
    from fastenough.renderer import Transform

    return Transform()


def test_a_replacement_rasterizer_is_reported_around_not_inside(
    make_events, every_report
):
    from fastenough.renderer import DisplayList, DrawPath, Mask, Path

    class Native:
        def fill(self, path, transform, fill_rule, clip):
            return Mask.from_bytes(0, 0, 2, 2, bytes([255] * 4))

        stroke = fill

    events = make_events()
    page = _PathPage(dom.parse("<p>x</p>"), progress=events)
    page.commands = DisplayList(
        [DrawPath(Path.rect(0, 0, 2, 2), renderer_transform(), (0, 0, 0, 255))]
    )
    page.paint(RasterBackend(8, 8, path_rasterizer=Native()))
    steps = [e for e in events.finish() if (e.phase, e.work) == ("step", "paint")]
    assert len(steps) >= 2  # before and after the call, none from inside it


def test_stroke_reports_while_building_joins(monkeypatch):
    # The joins come after all the line pieces; they used to be built with no
    # report, so 20,000 wide round joins were seconds of silence. Some report
    # must come after the line pieces are done and before the joins are.
    import random

    from fastenough.renderer import PathBuilder, Stroke
    from fastenough.renderer.vector import stroke as stroke_module
    from fastenough.renderer.vector.fill import EdgeBuilder

    rng = random.Random(3)
    b = PathBuilder().move_to(50, 50)
    for _ in range(2000):
        b.line_to(rng.uniform(0, 100), rng.uniform(0, 100))
    path = b.build()

    def run(tick=None):
        eb = EdgeBuilder(100, 100)
        stroke_module.stroke_edges(
            path,
            1.0,
            0.0,
            0.0,
            1.0,
            0,
            0,
            eb,
            Stroke(40, join="round"),
            0.02,
            None,
            None if tick is None else lambda: tick(len(eb.yt)),
        )
        assert not eb.full
        return len(eb.yt)

    with monkeypatch.context() as m:
        m.setattr(stroke_module._Stroker, "join", lambda *args: None)
        pieces = run()  # the line pieces alone
    seen: list[int] = []
    total = run(seen.append)
    assert total > 2 * pieces
    assert any(pieces < n < total for n in seen)


# --- borders, radii and outlines (step 6d-2a) -------------------------------------------
def _border_page(events=None):
    page = _PathPage(dom.parse("<p>x</p>"), progress=events)
    source = Page(
        dom.parse(
            "<!DOCTYPE html><style>body{margin:0}div{width:14px;height:9px;margin:1px}"
            "</style>"
            '<div style="border:3px dotted red;border-radius:5px"></div>'
            '<div style="border:4px groove #888;outline:2px dashed blue"></div>'
            '<div style="background:red;border-radius:50%"></div>'
            '<div style="border-top:5px double green;border-left:5px solid blue"></div>'
        ),
        viewport_width=40,
    )
    page.commands = source.display_list()
    return page


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_borders_cancel_at_every_report(make_events, every_report, error):
    from fastenough.renderer import BuiltinPathRasterizer

    expected = _paint_path_page(_border_page(), BuiltinPathRasterizer())
    all_events = make_events()
    _paint_path_page(_border_page(all_events), BuiltinPathRasterizer())
    total = len(all_events.events)
    assert total > 4
    for n in range(1, total + 1):
        events = make_events(n, error)
        rasterizer = BuiltinPathRasterizer()
        page = _border_page(events)
        target = RasterBackend(40, 40, path_rasterizer=rasterizer)
        try:
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            target = RasterBackend(40, 40, path_rasterizer=rasterizer)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


_EFFECTS_HTML = (
    "<body style='margin:0'><div style='width:30px;height:12px;"
    "background:linear-gradient(30deg,red,blue),radial-gradient(red,blue),"
    "conic-gradient(red,blue);box-shadow:2px 2px 4px black,inset 0 0 3px red;"
    "border-radius:4px'></div>"
    "<p style='margin:0;text-shadow:1px 1px 30px red;text-decoration:underline'>ab</p>"
    "<div style='background:linear-gradient(red,blue);background-clip:text;"
    "color:transparent'>cd</div>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_effects_cancel_at_every_report(make_events, every_report, error):
    from fastenough.renderer.backends import _effects

    def build(events=None):
        _effects._CACHE.clear()
        page = Page(
            dom.parse(_EFFECTS_HTML),
            viewport_width=40,
            viewport_height=40,
            progress=events,
        )
        return page, RasterBackend(40, 40)

    page, target = build()
    page.paint(target)
    expected = bytes(target.rgba)

    all_events = make_events()
    page, target = build(all_events)
    page.paint(target)
    total = len(all_events.events)
    assert any(e.phase == "step" and e.work == "paint" for e in all_events.events)
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page, target = build(events)
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            assert len(events.events) == n
            # A repeat on a new target is right: nothing half made was kept.
            events.cancel_at = None
            # A repeat is right: nothing half made was kept in the caches.
            page = Page(dom.parse(_EFFECTS_HTML), viewport_width=40, viewport_height=40)
            target = RasterBackend(40, 40)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


_LAYERS_HTML = (
    "<body style='margin:0'><div style='width:30px;height:30px;overflow:hidden;"
    "border-radius:12px;background:#fcc'><div style='width:60px;height:60px;"
    "background:red'></div></div>"
    "<div style='opacity:.5;position:relative;width:30px;height:20px'>"
    "<div style='position:absolute;left:0;top:0;width:20px;height:20px;"
    "background:blue'></div><div style='position:absolute;left:10px;top:0;"
    "width:20px;height:20px;background:red'></div></div>"
    "<div style='position:absolute;left:4px;top:48px;width:20px;height:9px;"
    "background:green;border-radius:3px;overflow:hidden;opacity:.7;"
    "transform:rotate(20deg)'><div style='width:30px;height:30px;transform:"
    "scale(1.2);box-shadow:1px 1px 2px black;background:navy'>ab</div></div>"
    "<div style='width:9px;height:9px;background:red;translate:25px -5px'></div>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_layers_cancel_at_every_report(make_events, every_report, error):
    def build(events=None):
        page = Page(
            dom.parse(_LAYERS_HTML),
            viewport_width=40,
            viewport_height=60,
            progress=events,
        )
        return page, RasterBackend(40, 60)

    page, target = build()
    page.paint(target)
    expected = bytes(target.rgba)
    assert any(
        bytes(target.rgba[i : i + 3]) == bytes((255, 127, 127))
        for i in range(0, len(expected), 4)
    )

    all_events = make_events()
    page, target = build(all_events)
    page.paint(target)
    total = len(all_events.events)
    assert total > 4
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page, target = build(events)
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            target = RasterBackend(40, 60)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


_MASK_HTML = (
    "<body style='margin:0'><style>div{width:30px;height:18px;background:red;"
    "mask-image:linear-gradient(90deg,red,blue),linear-gradient(#000,transparent);"
    "mask-mode:luminance,alpha;mask-composite:exclude}</style>"
    "<div></div><div style='opacity:.5'>ab<div></div></div>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_masks_cancel_at_every_report(make_events, every_report, error):
    def build(events=None):
        page = Page(
            dom.parse(_MASK_HTML),
            viewport_width=40,
            viewport_height=60,
            progress=events,
        )
        return page, RasterBackend(40, 60)

    page, target = build()
    page.paint(target)
    expected = bytes(target.rgba)
    all_events = make_events()
    page, target = build(all_events)
    page.paint(target)
    total = len(all_events.events)
    assert total > 4
    for n in range(1, total + 1):
        events = make_events(n, error)
        target = None
        try:
            page, target = build(events)
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            # A cancelled mask layer must not leave its buffer in place.
            if target is not None:
                assert (target.width, target.height) == (40, 60)
                assert len(target.rgba) == 40 * 60 * 4
            events.cancel_at = None
            target = RasterBackend(40, 60)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


_CONTENT_IMG_HTML = (
    "<body style='margin:0'>"
    "<style>"
    "p::before{display:block;width:20px;height:10px;content:linear-gradient(red,blue)}"
    "p::after{content:url(https://ex.test/dot.png)}"
    "div{width:20px;height:15px;content:url(https://ex.test/dot.png)}"
    "li{list-style-image:url(https://ex.test/dot.png)}"
    "</style>"
    "<p>a</p><div>b</div><ul><li>c</ul>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_content_images_cancel_at_every_report(make_events, every_report, error):
    from fastenough.renderer import encode_png

    png = encode_png(4, 4, bytes((255, 0, 0, 255)) * 16)

    def build(events=None):
        page = Page(
            dom.parse(_CONTENT_IMG_HTML),
            viewport_width=40,
            viewport_height=60,
            loader=lambda _u: png,
            progress=events,
        )
        return page, RasterBackend(40, 60)

    page, target = build()
    page.paint(target)
    expected = bytes(target.rgba)

    all_events = make_events()
    page, target = build(all_events)
    page.paint(target)
    total = len(all_events.events)
    assert any(e.work == "decode-image" for e in all_events.events)
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page, target = build(events)
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            target = RasterBackend(40, 60)
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n


_CONTAINER_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<style>"
    ".c{container-type:inline-size;width:80px}"
    "@container (width >= 60px){.k{width:50cqi;background:url(i.png)}}"
    "</style>"
    "<div style='display:flex;flex-direction:column;width:80px'>"
    "<div class='c'><div class='k' style='height:10px'>a</div><img src='i.png'></div>"
    "</div>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_container_queries_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_CONTAINER_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_CONTAINER_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    assert total > 6
    cancelled_at = set()
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page = make_page(_CONTAINER_CANCEL_HTML, events)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            page = make_page(_CONTAINER_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                last = events.events[-1]
                cancelled_at.add((last.phase, last.work))
                call()
        events.finish()
        assert outcome(page) == expected, n
    assert ("step", "style") in cancelled_at
    assert ("step", "paint") in cancelled_at
    assert ("step", "layout") in cancelled_at


@pytest.mark.slow
@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_matched_fonts_cancel_at_every_report(
    tmp_path, make_events, every_report, error
):
    import importlib.util

    from fastenough.renderer import FontMatcher, SystemFontSource

    spec = importlib.util.spec_from_file_location(
        "_matched_make_progress", Path(__file__).parent / "data" / "ttf" / "make.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    (tmp_path / "font.ttf").write_bytes(mod.make_sample_font())

    def make(events):
        source = SystemFontSource([tmp_path])
        return Page(
            dom.parse("<p>AVO</p>"),
            viewport_width=120,
            fonts=FontMatcher([source, source]),
            progress=events,
        )

    baseline = make(None)
    expected = raster(baseline)
    events = make_events()
    observed = make(events)
    assert raster(observed) == expected
    assert observed.measurer.matcher.sources[0].progress is None
    reports = events.finish()
    assert any(event.work == "index-fonts" for event in reports)
    assert any(event.work == "parse-font" for event in reports)
    for n in range(1, len(reports) + 1):
        events = make_events(n, error)
        page = None
        try:
            page = make(events)
            raster(page)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            if page is None:
                page = make(events)
            assert raster(page) == expected
            assert page.measurer.matcher.sources[0].progress is None
            events.finish()
        else:
            pytest.fail(f"report {n} did not cancel")


@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_truetype_cancel_at_every_report(make_events, every_report, error):
    import importlib.util

    from fastenough.renderer import (
        BuiltinPathRasterizer,
        TrueTypeFont,
        TrueTypeMeasurer,
    )

    spec = importlib.util.spec_from_file_location(
        "_ttf_make_prog", Path(__file__).parent / "data" / "ttf" / "make.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ttf_bytes = mod.make_sample_font()

    html = (
        "<body style='margin:0'>"
        "<p style='margin:4px;font-size:20px;text-shadow:1px 1px 1px #888'>AVO g\u00c1</p>"
        "</body>"
    )

    def render(events=None):
        font = TrueTypeFont.from_bytes(ttf_bytes, progress=events)
        page = Page(
            dom.parse(html),
            viewport_width=120,
            viewport_height=50,
            measurer=TrueTypeMeasurer(font),
            progress=events,
        )
        page.layout()
        page.display_list()
        target = RasterBackend(
            120, 50, path_rasterizer=BuiltinPathRasterizer(cache_bytes=0)
        )
        page.paint(target)
        return bytes(target.rgba)

    expected = render()
    all_events = make_events()
    assert render(all_events) == expected
    events_list = all_events.finish()
    total = len(events_list)
    assert any(e.work == "parse-font" for e in events_list)
    assert any(e.work == "paint" and e.phase == "step" for e in events_list)

    cancelled_at = set()
    for n in range(1, total + 1):
        events = make_events(n, error)
        font = None
        page = None
        try:
            font = TrueTypeFont.from_bytes(ttf_bytes, progress=events)
            page = Page(
                dom.parse(html),
                viewport_width=120,
                viewport_height=50,
                measurer=TrueTypeMeasurer(font),
                progress=events,
            )
            page.layout()
            page.display_list()
            target = RasterBackend(
                120, 50, path_rasterizer=BuiltinPathRasterizer(cache_bytes=0)
            )
            page.paint(target)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            last = events.events[-1]
            cancelled_at.add((last.phase, last.work))
            events.cancel_at = None
            if font is None:
                font = TrueTypeFont.from_bytes(ttf_bytes, progress=events)
            if page is None:
                page = Page(
                    dom.parse(html),
                    viewport_width=120,
                    viewport_height=50,
                    measurer=TrueTypeMeasurer(font),
                    progress=events,
                )
            page.layout()
            page.display_list()
            target = RasterBackend(
                120, 50, path_rasterizer=BuiltinPathRasterizer(cache_bytes=0)
            )
            page.paint(target)
        events.finish()
        assert bytes(target.rgba) == expected, n

    assert ("start", "parse-font") in cancelled_at
    assert ("step", "paint") in cancelled_at


_SVG_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<svg width='80' height='60' viewBox='0 0 40 30'>"
    "<defs><symbol id='s' viewBox='0 0 10 10'>"
    "<rect width='10' height='10' fill='red'/></symbol></defs>"
    "<use href='#s' x='2' y='2' width='12' height='12'/>"
    "<g transform='rotate(15)'><circle cx='25' cy='15' r='8' fill='blue' "
    "stroke='green' stroke-width='2'/></g>"
    "<path d='M0 25 Q20 10 40 25' fill='none' stroke='black'/>"
    "</svg>"
    "</body>"
)


def test_svg_progress_reports_and_cancels(make_events, every_report):
    expected = outcome(make_page(_SVG_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    works = {(e.phase, e.work) for e in events_list}
    assert {("step", "style"), ("step", "paint")} <= works
    assert outcome(make_page(_SVG_CANCEL_HTML)) == expected

    # Cancel mid-build of a large path and resume cleanly.
    big_path = "M0 0 " + "L1 1 " * 2500
    big_html = f"<svg width='20' height='20'><path d='{big_path}'/></svg>"
    cancel_events = make_events(5, ProgressCancelled)
    big_page = make_page(big_html, cancel_events)
    with pytest.raises(ProgressCancelled):
        big_page.layout()
    cancel_events.cancel_at = None
    assert big_page.display_list()


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    assert total > 10
    cancelled_at = set()
    for n in range(1, total + 1):
        events = make_events(n, error)
        try:
            page = make_page(_SVG_CANCEL_HTML, events)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            events.cancel_at = None
            page = make_page(_SVG_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                last = events.events[-1]
                cancelled_at.add((last.phase, last.work))
                call()
        events.finish()
        assert outcome(page) == expected, n
    assert ("step", "style") in cancelled_at
    assert ("step", "paint") in cancelled_at


_RICH_SVG_FILE = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
    b"<style>rect { fill: red; stroke: blue; stroke-width: 2; }</style>"
    b"<defs><rect id='r' width='10' height='10'/></defs>"
    b"<use href='#r' x='2' y='2'/>"
    b"<circle cx='12' cy='12' r='6' fill='green'/>"
    b"</svg>"
)
_SVG_IMAGE_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<img src='rich.svg' style='display:block;width:24px;height:24px'>"
    "<div style='width:30px;height:20px;background:url(rich.svg) 0 0/10px 10px repeat'></div>"
    "</body>"
)


def _rich_svg_loader(url: str):
    if url.endswith("rich.svg"):
        return _RICH_SVG_FILE
    return load(url)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_image_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_IMAGE_CANCEL_HTML, loader=_rich_svg_loader))
    all_events = make_events()
    page = make_page(_SVG_IMAGE_CANCEL_HTML, all_events, loader=_rich_svg_loader)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    works = {(e.phase, e.work) for e in events_list}
    assert {
        ("start", "parse-svg"),
        ("start", "parse-stylesheet"),
        ("start", "svg-tree"),
        ("step", "paint"),
    } <= works

    total = len(events_list)
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_SVG_IMAGE_CANCEL_HTML, events, loader=_rich_svg_loader)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                call()
        events.finish()
        assert outcome(page) == expected, n


_FRAC_TILE_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<div style='width:60px;height:40px;background:url(bg.png) 0.5px 0.5px/13.3px 13.3px repeat'></div>"
    "<div style='width:60px;height:40px;background:url(rich.svg) 0 0/13.3px 13.3px repeat'></div>"
    "<div style='width:60px;height:40px;background:linear-gradient(45deg,red,blue) 0 0/13.3px 13.3px repeat'></div>"
    "</body>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_fractional_tiled_backgrounds_cancel_at_every_report(
    make_events, every_report, error
):
    expected = outcome(make_page(_FRAC_TILE_CANCEL_HTML, loader=_rich_svg_loader))
    all_events = make_events()
    page = make_page(_FRAC_TILE_CANCEL_HTML, all_events, loader=_rich_svg_loader)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_FRAC_TILE_CANCEL_HTML, events, loader=_rich_svg_loader)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                call()
        events.finish()
        assert outcome(page) == expected, n


_SVG_GRADIENT_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<svg width='60' height='40' viewBox='0 0 60 40'>"
    "<defs>"
    "<linearGradient id='g0'><stop offset='0' stop-color='red'/><stop offset='1' stop-color='blue'/></linearGradient>"
    "<radialGradient id='g1' href='#g0'/>"
    "</defs>"
    "<rect x='2' y='2' width='25' height='36' fill='url(#g0)' stroke='url(#g1)' stroke-width='3'/>"
    "</svg>"
    "</body>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_gradients_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_GRADIENT_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_GRADIENT_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_SVG_GRADIENT_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                call()
        events.finish()
        assert outcome(page) == expected, n


_SVG_CLIP_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<svg width='60' height='40' viewBox='0 0 60 40'>"
    "<defs>"
    "<clipPath id='cp0' clip-path='url(#cp1)'><circle cx='20' cy='20' r='16'/></clipPath>"
    "<clipPath id='cp1'><rect x='10' y='5' width='30' height='30'/></clipPath>"
    "</defs>"
    "<rect width='60' height='40' fill='red' clip-path='url(#cp0)'/>"
    "<rect x='30' y='10' width='20' height='20' fill='blue' clip-path='inset(2px round 4px)'/>"
    "</svg>"
    "</body>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_clip_path_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_CLIP_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_CLIP_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_SVG_CLIP_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                call()
        events.finish()
        assert outcome(page) == expected, n


_SVG_GROUP_OPACITY_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<svg width='60' height='40' viewBox='0 0 60 40'>"
    "<g opacity='0.5'>"
    "<rect x='5' y='5' width='30' height='30' fill='red'/>"
    "<svg x='20' y='5' width='30' height='30' opacity='0.6'>"
    "<rect width='30' height='30' fill='blue'/>"
    "</svg>"
    "</g>"
    "</svg>"
    "</body>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_group_opacity_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_GROUP_OPACITY_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_GROUP_OPACITY_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    events_list = all_events.finish()
    total = len(events_list)
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_SVG_GROUP_OPACITY_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                call()
        events.finish()
        assert outcome(page) == expected, n


_SVG_TEXT_CANCEL_HTML = (
    "<body style='margin:0'>"
    "<svg width='80' height='40' viewBox='0 0 80 40'>"
    "<defs>"
    "<linearGradient id='tg'><stop offset='0' stop-color='red'/>"
    "<stop offset='1' stop-color='blue'/></linearGradient>"
    "<clipPath id='tcp'><text x='4' y='36' font-size='24'>CLIP</text></clipPath>"
    "</defs>"
    "<text x='4 16 28' y='20' rotate='5 10' textLength='60' fill='url(#tg)' "
    "stroke='#111'>Hi <tspan dx='2' opacity='0.8' clip-path='url(#tcp)'>SVG</tspan>"
    "</text>"
    "<rect y='20' width='80' height='20' fill='green' clip-path='url(#tcp)'/>"
    "<g clip-path='url(#tcp)'><text y='30' transform='rotate(3)'>ab</text></g>"
    "</svg>"
    "<div style='width:40px;height:10px;background:red;clip-path:url(#tcp)'></div>"
    "</body>"
)


@pytest.mark.slow
@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_svg_text_cancel_at_every_report(make_events, every_report, error):
    expected = outcome(make_page(_SVG_TEXT_CANCEL_HTML))
    all_events = make_events()
    page = make_page(_SVG_TEXT_CANCEL_HTML, all_events)
    for call in run_steps(page):
        call()
    total = len(all_events.finish())
    cancelled_at = set()
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = make_page(_SVG_TEXT_CANCEL_HTML, events)
        for call in run_steps(page):
            try:
                call()
            except error as caught:
                assert caught is events.raised  # noqa: PT017
                last = events.events[-1]
                cancelled_at.add((last.phase, last.work))
                call()
        events.finish()
        assert outcome(page) == expected, n
    assert ("step", "paint") in cancelled_at


@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_text_images_cancel_at_every_report(make_events, every_report, error):
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16">'
        b'<rect width="16" height="16" fill="red"/></svg>'
    )
    html = (
        "<div style='height:32px;width:64px;"
        "background:url(v.svg),linear-gradient(red,blue)'></div>"
        "<img src=v.svg>"
    )

    def build(events=None):
        return Page(
            dom.parse(html),
            url="https://ex/",
            loader=lambda _url: svg,
            progress=events,
        )

    def render(page):
        grid = TextBackend(20).render(page)
        return grid.to_ansi("truecolor"), [p.image.rgba for p in grid.images]

    expected = render(build())
    events = make_events()
    render(build(events))
    total = len(events.events)
    painting = 0
    for n in range(1, total + 1):
        events = make_events(n, error)
        page = build(events)
        try:
            render(page)
        except error as caught:
            assert caught is events.raised  # noqa: PT017
            assert len(events.events) == n
            painting += events.events[-1].work == "paint"
            events.cancel_at = None
        events.finish()
        assert render(page) == expected, n
    assert painting > 10


@pytest.mark.parametrize("name", ["webp/anim/blend-mixed.webp", "apng/matrix.apng"])
def test_animation_decoding_cancels_at_every_report(name):
    data = (Path(__file__).parent / "data" / name).read_bytes()
    reports = []
    expected = decode_image(data, progress=lambda *args: reports.append(args))
    pixels = [f.image.rgba for f in expected.frames]
    # Every frame reports.
    assert len(reports) >= len(pixels) > 5
    for wanted in range(1, len(reports) + 1):
        seen = []

        def cancel(*args, wanted=wanted, seen=seen):
            seen.append(args)
            if len(seen) == wanted:
                raise ProgressCancelled("cancel")

        with pytest.raises(ProgressCancelled):
            decode_image(data, progress=cancel)
        assert len(seen) == wanted
    assert [f.image.rgba for f in decode_image(data).frames] == pixels


@pytest.mark.parametrize("name", ["webp/anim/rgb.webp", "apng/rgb.apng"])
def test_a_cancelled_frame_decode_leaves_the_animation_playable(name):
    data = (Path(__file__).parent / "data" / name).read_bytes()
    cancel = []

    def progress(event):
        if cancel and event.work == "decode-image":
            raise ProgressCancelled("cancel")

    page = make_page("<img src=a.img>", progress, loader=lambda url: data)
    page.display_list(100)
    (image,) = page.animations
    image.start()
    image.advance(0)
    image.advance(100)
    cancel.append(True)
    with pytest.raises(ProgressCancelled):
        page.sync_animation(image)
    assert image.failed is None
    cancel.clear()
    assert page.sync_animation(image)
    assert image.rgba[:4] == b"\x00\xff\x00\xff"
