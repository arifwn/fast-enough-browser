"""Animated images: timing, the frame budget and drawing only what changed."""

import base64
import itertools

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    AnimatedImage,
    Animations,
    Page,
    RasterBackend,
    TextBackend,
    decode_gif,
    frame_duration,
)
from fastenough.renderer import page as page_module
from fastenough.renderer.backends.text import refresh_animated_cells
from fastenough.renderer.geometry import Rect

RED, GREEN, BLUE, CLEAR = range(4)


def data_url(data):
    return "data:image/gif;base64," + base64.b64encode(data).decode()


def animation(data, animations=None):
    """The animated image of a page that shows ``data``."""
    page = Page(
        dom.parse(f'<img src="{data_url(data)}">'),
        animations=animations,
    )
    page.layout()
    (image,) = list(page.animations)
    return page, image


def step(page, milliseconds):
    page.animations.advance(milliseconds)
    for image in page.animations:
        page.sync_animation(image)


@pytest.mark.parametrize(
    ("delay", "shown"), [(0, 100), (10, 100), (20, 20), (70, 70), (500, 500)]
)
def test_very_short_delays_play_as_a_tenth_of_a_second(delay, shown):
    assert frame_duration(delay) == shown


def test_time_passes_from_the_moment_the_image_is_shown(make_gif):
    page, image = animation(make_gif(2, 2, [RED, GREEN, BLUE], delays=[5, 0, 1]))
    assert isinstance(image, AnimatedImage)
    step(page, 10_000)  # not shown yet
    assert image.index == 0
    assert image.next_ms() is None
    image.start()
    step(page, 10_000)  # it began before the image was shown
    assert (image.index, image.next_ms()) == (0, 50)
    step(page, 49)
    assert (image.index, image.next_ms()) == (0, 1)
    step(page, 1)
    assert (image.index, image.next_ms()) == (1, 100)  # a delay of 0
    step(page, 100)
    assert (image.index, image.next_ms()) == (2, 100)  # and of 1 centisecond
    step(page, 100)
    assert image.index == 0


def played(make_gif, loops):
    page, image = animation(make_gif(1, 1, [RED, GREEN], loops=loops))
    image.start()
    step(page, 0)
    seen = []
    for _ in range(9):
        step(page, 100)
        seen.append(image.index)
    return image, seen


def test_without_the_loop_extension_an_animation_plays_once(make_gif):
    image, seen = played(make_gif, None)
    assert seen == [1] * 9
    assert image.finished
    assert image.next_ms() is None


def test_a_loop_count_of_zero_is_forever(make_gif):
    image, seen = played(make_gif, 0)
    assert seen == [1, 0] * 4 + [1]
    assert not image.finished


def test_the_last_frame_stays_after_the_last_loop(make_gif):
    # Two repeats: three plays.
    image, seen = played(make_gif, 2)
    assert seen == [1, 0, 1, 0, 1, 1, 1, 1, 1]
    assert image.finished


def test_a_huge_step_costs_no_more_than_a_small_one(make_gif):
    page, image = animation(make_gif(1, 1, [RED, GREEN, BLUE]))
    image.start()
    step(page, 0)
    step(page, 10**15 + 100)
    assert image.index == (10**15 + 100) // 100 % 3


def test_frames_are_decoded_at_the_first_change(make_gif, monkeypatch):
    calls = []
    real = page_module.decode_image

    def counting(*args, **kwargs):
        calls.append(kwargs.get("max_frames"))
        return real(*args, **kwargs)

    monkeypatch.setattr(page_module, "decode_image", counting)
    data = make_gif(2, 2, [RED, GREEN])
    page, image = animation(data)
    assert calls == [1]
    image.start()
    step(page, 0)
    step(page, 100)
    step(page, 100)
    step(page, 100)
    assert calls == [1, 2]
    assert image.rgba == decode_gif(data).frames[1].image.rgba


def test_a_step_runs_no_layout_and_no_style(make_gif, monkeypatch):
    page, image = animation(make_gif(8, 8, [RED, GREEN]))
    page.display_list(1024.0)
    text = TextBackend(40).render(page)
    target = RasterBackend(1024, 100)
    page.paint(target)

    def forbidden(*args, **kwargs):
        raise AssertionError("a step ran the layout again")

    monkeypatch.setattr(page_module, "layout_block_tree", forbidden)
    monkeypatch.setattr(page_module, "build_box_tree", forbidden)
    monkeypatch.setattr(page_module, "paint_box_tree", forbidden)
    image.start()
    step(page, 0)
    step(page, 100)
    for record in text.animated:
        assert refresh_animated_cells(text, record)
    for rect in page.image_regions(1024.0)[image]:
        page.paint(target, clip=rect, cull=True)


def test_past_the_budget_an_image_keeps_its_first_frame(make_gif):
    # Two frames of 4 pixels fit, two of 16 no longer do.
    small = data_url(make_gif(2, 2, [RED, GREEN]))
    large = data_url(make_gif(4, 4, [RED, GREEN]))
    animations = Animations(budget=10)
    page = Page(
        dom.parse(f'<img src="{small}"><img src="{large}">'), animations=animations
    )
    page.layout()
    assert animations.used == 8
    assert [(i.width, i.frame_count) for i in animations] == [(2, 2)]
    assert page.image_errors == {}


def test_a_still_gif_is_a_plain_image(make_gif):
    page = Page(dom.parse(f'<img src="{data_url(make_gif(2, 2, [RED]))}">'))
    page.layout()
    assert len(page.animations) == 0


def test_a_broken_later_frame_leaves_the_first_one(make_gif):
    data = bytearray(make_gif(2, 2, [RED, GREEN]))
    # The LZW minimum code size of the second frame's data, made a lie.
    second = data.rindex(b"\x02", 0, data.rindex(b";") - 3)
    data[second] = 8
    page, image = animation(bytes(data))
    first = image.rgba
    image.start()
    step(page, 0)
    step(page, 100)
    assert image.rgba == first
    assert image.failed is not None
    assert image.next_ms() is None
    assert list(page.image_errors.values()) == [image.failed]


def test_one_url_is_one_animation_and_outlives_its_page(make_gif):
    src = data_url(make_gif(2, 2, [RED, GREEN]))
    tag = f'<img src="{src}" width=64 height=64>'
    document = dom.parse(tag * 2)
    animations = Animations()
    page = Page(document, animations=animations)
    boxes = TextBackend(20).render(page).images
    assert len(boxes) == 2
    assert boxes[0].image is boxes[1].image
    image = boxes[0].image
    image.start()
    step(page, 0)
    step(page, 100)
    again = TextBackend(20).render(Page(document, animations=animations))
    assert again.images[0].image is image
    assert animations.used == 8


STRIPES = [RED, CLEAR, GREEN, BLUE] * 16
OTHER = [CLEAR, BLUE, RED, GREEN] * 16

TEXT_OVER = (
    "<img src=GIF width=160 height=96 style='display:block'>"
    "<div style='margin-top:-64px; position:relative'>over the image</div>"
)

CASES = {
    "plain": "<p>a</p><img src=GIF width=64 height=64><p>b</p>",
    "transparent over a background": (
        "<div style='background:#ff0'><img src=GIF width=64 height=64></div>"
    ),
    "a box over it": (
        "<div style='position:relative'><img src=GIF width=160 height=96>"
        "<div style='position:absolute; left:16px; top:16px; width:48px;"
        " height:32px; background:#888'>x</div></div>"
    ),
    "clipped": (
        "<div style='width:80px; height:40px; overflow:hidden'>"
        "<img src=GIF width=160 height=96></div>"
    ),
    "object-fit": (
        "<img src=GIF style='width:160px; height:64px; object-fit:cover'>"
        "<img src=GIF style='width:160px; height:64px; object-fit:contain'>"
    ),
    "rounded and faded": (
        "<div style='opacity:.5'><img src=GIF width=64 height=64"
        " style='border-radius:20px'></div>"
    ),
    "a link": "<a href=x><img src=GIF width=64 height=64 alt=a></a> <a href=y>y</a>",
    "a background": (
        "<div style='width:96px; height:64px; background:url(GIF)'>words</div>"
    ),
    "moved": (
        "<div style='transform:translate(24px,16px)'>"
        "<img src=GIF width=64 height=64></div>"
    ),
    "scaled": (
        "<img src=GIF width=64 height=64 style='transform:scale(1.5); margin:32px'>"
    ),
}


def built(make_gif, case, animations):
    data = data_url(make_gif(8, 8, [STRIPES, OTHER, BLUE]))
    html = {**CASES, "text over it": TEXT_OVER}[case].replace("GIF", data)
    return Page(dom.parse(html), animations=animations)


@pytest.mark.parametrize("method", ["halfblocks", "braille", "ascii"])
@pytest.mark.parametrize("case", CASES)
def test_updated_cells_equal_a_fresh_render(make_gif, case, method):
    animations = Animations()
    page = built(make_gif, case, animations)
    backend = TextBackend(30, images=method)
    grid = backend.render(page)
    for image in animations:
        image.start()
    step(page, 0)
    for _ in range(3):
        step(page, 100)
        for record in grid.animated:
            refresh_animated_cells(grid, record)
        fresh = backend.render(built(make_gif, case, animations))
        assert grid.to_data() == fresh.to_data()


def test_text_over_an_image_stays_and_the_rest_changes(make_gif):
    """The text keeps the background of the frame it was drawn over: a
    documented gap."""
    src = data_url(make_gif(8, 8, [RED, BLUE]))
    page = Page(dom.parse(TEXT_OVER.replace("GIF", src)))
    grid = TextBackend(30).render(page)
    before = grid.to_string()
    (image,) = list(page.animations)
    image.start()
    step(page, 0)
    step(page, 100)
    changed = [c for r in grid.animated for c in refresh_animated_cells(grid, r)]
    assert changed
    assert "over the image" in grid.to_string()
    assert "over the image" in before
    row, column, _ = changed[0]
    assert grid.rows[row][column].fg == (0, 0, 255)


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("case", [*CASES, "text over it"])
def test_updated_pixels_equal_a_fresh_paint(make_gif, case, scale):
    animations = Animations()
    page = built(make_gif, case, animations)
    size = (int(240 * scale), int(160 * scale))
    target = RasterBackend(*size)
    page.paint(target, scale=scale)
    for image in animations:
        image.start()
    step(page, 0)
    for _ in range(3):
        step(page, 100)
        regions = page.image_regions(240.0 if scale == 1 else size[0] / scale)
        for rect in itertools.chain.from_iterable(regions.values()):
            page.paint(
                target,
                scale=scale,
                clip=Rect(0, 0, 240, 160) if rect is None else rect,
                cull=True,
            )
        fresh = RasterBackend(*size)
        built(make_gif, case, animations).paint(fresh, scale=scale)
        assert target.rgba == fresh.rgba


def test_exports():
    assert renderer.DEFAULT_ANIMATION_BUDGET == 64 * 1024 * 1024
