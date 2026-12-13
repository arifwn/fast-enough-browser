"""Tests for user-supplied image decoders and image failure reports (ADR 0019)."""

from __future__ import annotations

import base64
import gc
import logging
import weakref
from collections.abc import Callable
from urllib.parse import quote

import pytest

from fastenough import dom, renderer
from fastenough.renderer import (
    DecodedImage,
    DecodeRequest,
    Image,
    ImageDecodeError,
    ImageFrame,
    ImageLoadError,
    PngDecoder,
    Resource,
    UnsupportedImageError,
    decode_image,
    encode_png,
)
from fastenough.renderer.display_list import DrawImage, DrawTiledImage

RED = (255, 0, 0, 255)
GREEN = (0, 128, 0, 255)


def _image(width: int = 4, height: int = 4, color: tuple = GREEN) -> Image:
    return Image(width, height, bytes(color) * (width * height))


def _decoded(*images: Image) -> DecodedImage:
    return DecodedImage(tuple(ImageFrame(image) for image in images or [_image()]))


RED_PNG = encode_png(4, 4, bytes(RED) * 16)
FAKE = b"FAKE image"
WBMP = "image/vnd.wap.wbmp"


class Fake:
    """A decoder for data starting with ``magic``, recording its requests."""

    def __init__(
        self,
        magic: bytes | None = b"FAKE",
        *,
        mime_types: tuple[str, ...] = (),
        result: object = None,
        error: Exception | None = None,
    ) -> None:
        self.magic = magic
        self.mime_types = mime_types
        self.result = _decoded() if result is None else result
        self.error = error
        self.headers: list[bytes] = []
        self.requests: list[DecodeRequest] = []

    def matches(self, header: bytes) -> bool:
        self.headers.append(header)
        return self.magic is not None and header.startswith(self.magic)

    def decode(self, data: bytes, request: DecodeRequest) -> DecodedImage:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.result  # type: ignore[return-value]


PNG_MAGIC = b"\x89PNG"


@pytest.fixture
def builtin_calls(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    calls: list[bytes] = []
    original = PngDecoder.decode

    def decode(self: PngDecoder, data: bytes, request: DecodeRequest) -> DecodedImage:
        calls.append(data)
        return original(self, data, request)

    monkeypatch.setattr(PngDecoder, "decode", decode)
    return calls


def _page(
    body: str, loader: Callable | None = None, *decoders: renderer.ImageDecoder
) -> renderer.Page:
    return renderer.Page(
        dom.parse(f"<body style='margin:0'>{body}</body>"),
        viewport_width=100,
        url="https://ex/",
        loader=loader,
        image_decoders=decoders,
    )


def _drawn(page: renderer.Page) -> list[Image]:
    return [c.image for c in page.display_list() if isinstance(c, DrawImage)]


def _data_url(data: bytes, mime_type: str = "") -> str:
    return f"data:{mime_type};base64,{base64.b64encode(data).decode()}"


# Selection


def test_the_first_matching_user_decoder_beats_the_builtin(builtin_calls: list) -> None:
    first = Fake(PNG_MAGIC, result=_decoded(_image(color=GREEN)))
    second = Fake(PNG_MAGIC, result=_decoded(_image(color=RED)))

    decoded = decode_image(RED_PNG, decoders=[first, second])

    assert decoded.image.rgba == bytes(GREEN) * 16
    assert not second.requests
    assert not builtin_calls


def test_a_decoder_for_another_format_leaves_png_to_the_builtin() -> None:
    other = Fake()
    assert decode_image(RED_PNG, decoders=[other]).image.rgba == bytes(RED) * 16
    assert not other.requests


def test_matches_sees_only_the_first_1024_bytes() -> None:
    fake = Fake()
    data = bytearray(FAKE + bytes(5000))
    decode_image(data, decoders=[fake])
    assert fake.headers == [bytes(data[:1024])]


def test_bytes_beat_a_wrong_mime_type() -> None:
    typed = Fake(None, mime_types=("image/jxl",))
    decoded = decode_image(RED_PNG, decoders=[typed], mime_type="image/jxl")
    assert decoded.image.rgba == bytes(RED) * 16
    assert not typed.requests


def test_the_mime_type_is_normalized_and_picks_the_first_listing_decoder() -> None:
    first = Fake(None, mime_types=(WBMP,))
    second = Fake(None, mime_types=(WBMP,))

    decode_image(
        b"\0\0\4\4", decoders=[first, second], mime_type=" Image/VND.wap.WBMP ; a=b"
    )

    assert first.requests == [DecodeRequest(mime_type=WBMP)]
    assert not second.requests


def test_a_builtin_is_chosen_by_mime_type_and_reports_its_own_error() -> None:
    with pytest.raises(ImageDecodeError, match="Invalid PNG signature"):
        decode_image(b"junk", mime_type="image/png")


@pytest.mark.parametrize(
    ("mime_type", "message"),
    [
        (None, "recognizes"),
        ("; charset=x", "recognizes"),
        ("image/x-none", "image/x-none"),
    ],
)
def test_no_decoder(mime_type: str | None, message: str) -> None:
    with pytest.raises(UnsupportedImageError, match=message):
        decode_image(b"junk", mime_type=mime_type)


def test_data_must_be_bytes() -> None:
    with pytest.raises(TypeError, match="must be bytes"):
        decode_image("text")  # type: ignore[arg-type]


# Failures and invalid results


def test_a_decoder_error_passes_through_unchanged() -> None:
    error = ImageDecodeError("broken")
    with pytest.raises(ImageDecodeError) as caught:
        decode_image(FAKE, decoders=[Fake(error=error)])
    assert caught.value is error


def test_another_exception_is_wrapped_with_the_decoder_name(
    builtin_calls: list,
) -> None:
    error = OSError("native library says no")
    with pytest.raises(
        ImageDecodeError, match=r"Fake failed.*native library"
    ) as caught:
        decode_image(RED_PNG, decoders=[Fake(PNG_MAGIC, error=error)])
    assert caught.value.__cause__ is error
    assert not builtin_calls


def test_base_exceptions_are_not_caught() -> None:
    fake = Fake(error=KeyboardInterrupt())  # type: ignore[arg-type]
    with pytest.raises(KeyboardInterrupt):
        decode_image(FAKE, decoders=[fake])


@pytest.mark.parametrize(
    ("error", "match"),
    [(RuntimeError("bad"), "Raising.matches failed"), (ImageDecodeError("own"), "own")],
)
def test_matches_raising_stops_selection(
    error: Exception, match: str, builtin_calls: list
) -> None:
    class Raising(Fake):
        def matches(self, header: bytes) -> bool:
            raise error

    with pytest.raises(ImageDecodeError, match=match):
        decode_image(RED_PNG, decoders=[Raising()])
    assert not builtin_calls


@pytest.mark.parametrize(
    ("result", "kwargs", "match"),
    [
        (_image(), {}, "Fake returned Image, not DecodedImage"),
        (_decoded(_image(), _image()), {"max_frames": 1}, "Fake returned 2 frames"),
        (_decoded(_image()), {"max_pixels": 15}, "Fake returned 4x4x1 pixels"),
        (_decoded(_image(), _image()), {"max_pixels": 31}, "Fake returned 4x4x2"),
    ],
)
def test_invalid_results(result: object, kwargs: dict, match: str) -> None:
    with pytest.raises(ImageDecodeError, match=match):
        decode_image(FAKE, decoders=[Fake(result=result)], **kwargs)


def test_none_is_an_invalid_result() -> None:
    fake = Fake()
    fake.result = None
    with pytest.raises(ImageDecodeError, match="Fake returned NoneType"):
        decode_image(FAKE, decoders=[fake])


def test_results_at_the_limits_are_accepted() -> None:
    fake = Fake(result=_decoded(_image(), _image()))
    decoded = decode_image(FAKE, decoders=[fake], max_frames=2, max_pixels=32)
    assert len(decoded.frames) == 2
    assert fake.requests == [DecodeRequest(max_frames=2, max_pixels=32)]


def test_the_builtin_honours_max_pixels() -> None:
    with pytest.raises(ImageDecodeError, match="max_pixels=15"):
        decode_image(RED_PNG, max_pixels=15)


@pytest.mark.parametrize("kwargs", [{"max_frames": 0}, {"max_pixels": 0}])
def test_nonsense_limits_are_the_callers_error(kwargs: dict) -> None:
    with pytest.raises(ValueError, match="must be >= 1") as caught:
        decode_image(RED_PNG, **kwargs)
    assert not isinstance(caught.value, ImageDecodeError)


# The result types


def test_every_frame_is_returned_by_default() -> None:
    frames = (ImageFrame(_image(), 10), ImageFrame(_image(color=RED), 20))
    animation = DecodedImage(frames, loop_count=0)
    fake = Fake(result=animation)

    decoded = decode_image(FAKE, decoders=[fake])

    assert decoded.frames == frames
    assert decoded.is_animated
    assert decoded.image is frames[0].image
    assert (decoded.width, decoded.height, decoded.loop_count) == (4, 4, 0)
    assert fake.requests[0].max_frames is None
    assert not _decoded().is_animated


@pytest.mark.parametrize(
    ("make", "error", "match"),
    [
        (lambda: DecodedImage(()), ValueError, "at least one frame"),
        (lambda: DecodedImage([ImageFrame(_image())]), TypeError, "tuple"),
        (lambda: DecodedImage((_image(),)), TypeError, "ImageFrame objects"),
        (lambda: _decoded(_image(4, 4), _image(4, 5)), ValueError, "frame 1 is 4x5"),
        (lambda: _decoded(_image(0, 4)), ValueError, "empty"),
        (lambda: DecodedImage(_decoded().frames, -1), ValueError, "loop_count"),
        (lambda: DecodedImage(_decoded().frames, 1.5), TypeError, "loop_count"),
        (lambda: ImageFrame(b""), TypeError, "must be an Image"),
        (lambda: ImageFrame(_image(), -1), ValueError, "duration_ms"),
        (lambda: ImageFrame(_image(), 1.5), TypeError, "duration_ms"),
    ],
)
def test_validation(make: Callable, error: type, match: str) -> None:
    with pytest.raises(error, match=match):
        make()


# Page


def test_page_asks_for_one_frame_and_draws_a_custom_format_as_img() -> None:
    fake = Fake(result=_decoded(_image(6, 3)))
    page = _page("<img src='a.fake' style='display:block'>", lambda url: FAKE, fake)

    buf = renderer.RasterBackend(20, 10)
    page.paint(buf)

    img = page.layout().children[0].children[0]
    assert (img.border_box.width, img.border_box.height) == (6.0, 3.0)
    assert bytes(buf.rgba[: 6 * 4]) == bytes(GREEN) * 6
    assert bytes(buf.rgba[6 * 4 : 7 * 4]) == b"\xff" * 4
    assert fake.requests == [DecodeRequest(max_frames=1)]
    assert page.image_errors == {}


def test_image_set_offers_the_custom_decoders_types() -> None:
    """``type()`` options are kept for every format the page can decode."""
    loaded = []

    def loader(url: str) -> bytes:
        loaded.append(url)
        return FAKE

    decoder = Fake(mime_types=("image/Fake",), result=_decoded(_image(2, 2)))
    page = _page(
        "<div style='width:5px;height:5px;background-image:image-set("
        '"a.fake" type("image/fake"), "b.png" type("image/png"))'
        "'></div>",
        loader,
        decoder,
    )

    assert any(isinstance(c, DrawTiledImage) for c in page.display_list())
    assert loaded == ["https://ex/a.fake"]


def test_a_custom_format_as_background_image() -> None:
    fake = Fake(result=_decoded(_image(2, 2)))
    page = _page(
        "<div style='width:5px;height:5px;background-image:url(a.fake)'></div>",
        lambda url: FAKE,
        fake,
    )

    buf = renderer.RasterBackend(10, 10)
    page.paint(buf)

    assert any(isinstance(c, DrawTiledImage) for c in page.display_list())
    assert bytes(buf.rgba[(4 * 10 + 4) * 4 :][:4]) == bytes(GREEN)


@pytest.mark.parametrize(
    "result",
    [
        Resource(b"\0\0\4\4", "Image/vnd.wap.wbmp; x=y"),
        None,  # a data: URL instead of the loader
    ],
)
def test_a_format_without_signature_is_chosen_by_mime_type(result: object) -> None:
    fake = Fake(None, mime_types=(WBMP,))
    src = "a.wbmp" if result else _data_url(b"\0\0\4\4", WBMP)
    page = _page(f"<img src='{src}'>", lambda url: result, fake)

    assert len(_drawn(page)) == 1
    assert fake.requests == [DecodeRequest(max_frames=1, mime_type=WBMP)]


@pytest.mark.parametrize(
    "result",
    [RED_PNG, bytearray(RED_PNG), (RED_PNG, "utf-8"), Resource(RED_PNG, "a/wrong")],
)
def test_loader_result_forms(result: object) -> None:
    page = _page("<img src='a.png'>", lambda url: result)
    assert [i.rgba for i in _drawn(page)] == [bytes(RED) * 16]
    assert page.image_errors == {}


@pytest.mark.parametrize(
    "url",
    [
        _data_url(RED_PNG),
        _data_url(RED_PNG, "text/plain"),
        _data_url(RED_PNG, "image/x-wrong"),
        _data_url(RED_PNG, "charset=utf-8"),
    ],
)
def test_a_data_url_of_any_media_type_is_sniffed(url: str) -> None:
    assert len(_drawn(_page(f"<img src='{url}'>"))) == 1


@pytest.mark.parametrize("width", [6, 1, 2])
@pytest.mark.parametrize(
    "write",
    [
        lambda text: text,
        lambda text: quote(text, safe=""),
        lambda text: text.rstrip("="),
        lambda text: text + "#fragment",
        lambda text: f" {text[:9]}\n\t{text[9:]}%0A",
    ],
    ids=["plain", "percent-encoded", "unpadded", "fragment", "whitespace"],
)
def test_base64_data_urls_decode_as_in_browsers(width: int, write: Callable) -> None:
    pixels = bytes(i * 37 % 256 for i in range(width * 4 * 4))
    # The three widths give no padding, one and two padding characters.
    text = base64.b64encode(encode_png(width, 4, pixels)).decode()

    page = _page(f"<img src='data:image/png;base64,{write(text)}'>")

    assert len(_drawn(page)) == 1
    assert page.image_errors == {}


@pytest.mark.parametrize("text", ["a", "ab=", "ab=c", "ab===", "ab-_", "a%b"])
def test_invalid_base64_is_a_load_error(text: str) -> None:
    page = _page(f"<img src='data:image/png;base64,{text}'>")
    page.layout()

    (error,) = page.image_errors.values()
    assert isinstance(error, ImageLoadError)


def test_no_fallback_from_a_failing_user_decoder(builtin_calls: list) -> None:
    error = OSError("native")
    page = _page(
        "<img src='a.png' alt='logo'>",
        lambda url: RED_PNG,
        Fake(PNG_MAGIC, error=error),
    )

    assert renderer.TextBackend(columns=20).render(page).to_string() == "[logo]"
    assert _drawn(page) == []
    assert not builtin_calls
    reported = page.image_errors["https://ex/a.png"]
    assert isinstance(reported, ImageDecodeError)
    assert reported.__cause__ is error


def _raise(url: str) -> bytes:
    raise RuntimeError("offline")


@pytest.mark.parametrize(
    ("src", "loader", "error", "match"),
    [
        ("a.png", lambda url: b"not an image", UnsupportedImageError, "recognizes"),
        ("a.png", lambda url: RED_PNG[:30], ImageDecodeError, "Truncated"),
        (
            "a.png",
            lambda url: Resource(b"x", "image/x-none"),
            UnsupportedImageError,
            "image/x-none",
        ),
        ("a.png", _raise, RuntimeError, "offline"),
        ("a.png", lambda url: None, ImageLoadError, "returned None"),
        ("a.png", lambda url: "text", TypeError, "returned str"),
        pytest.param(
            "a.png", lambda url: Resource("t"), TypeError, "returned str", id="resource"
        ),
        pytest.param(
            "a.png", lambda url: ("t", "u"), TypeError, "returned str", id="tuple"
        ),
        ("a.png", lambda url: (), TypeError, "returned tuple"),
        ("a.png", lambda url: 7, TypeError, "returned int"),
        ("data:image/png;base64", None, ImageLoadError, "no comma"),
        ("data:image/png;base64,a", None, ImageLoadError, "malformed"),
        ("data:,plain", None, UnsupportedImageError, "recognizes"),
        ("http://[", None, ValueError, "IPv6"),
    ],
)
def test_recorded_failures(
    src: str, loader: Callable | None, error: type, match: str
) -> None:
    page = _page(f"<img src='{src}' alt='x'><p>after</p>", loader)

    grid = renderer.TextBackend(columns=20).render(page)

    text = grid.to_string()
    assert "[x]" in text
    assert "after" in text
    ((url, reported),) = page.image_errors.items()
    assert url.endswith(src)
    assert type(reported) is error
    assert match in str(reported)


@pytest.mark.parametrize(
    ("body", "loader"),
    [
        ("<img src=''><img src='  '><img>", lambda url: None),
        ("<img src='a.png' alt='x'>", None),
        ("<div style='background-image:url(a.png)'>x</div>", None),
    ],
)
def test_failures_that_are_not_recorded(
    body: str, loader: Callable | None, caplog: pytest.LogCaptureFixture
) -> None:
    page = _page(body, loader)
    page.display_list()
    assert page.image_errors == {}
    assert caplog.records == []


@pytest.mark.parametrize(
    ("loader", "error"),
    [
        (lambda url: None, ImageLoadError),
        (lambda url: b"junk", UnsupportedImageError),
        (_raise, RuntimeError),
    ],
)
def test_background_image_failures_are_recorded(loader: Callable, error: type) -> None:
    page = _page("<div style='height:4px;background-image:url(a.png)'></div>", loader)
    page.display_list()
    assert type(page.image_errors["https://ex/a.png"]) is error


def test_one_failure_is_recorded_and_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[str] = []
    page = _page(
        "<img src='a.png'><img src='a.png'>"
        "<div style='height:4px;background-image:url(a.png)'></div>",
        calls.append,
    )

    page.display_list(width=100)
    page.display_list(width=50)

    assert calls == ["https://ex/a.png"]
    (record,) = caplog.records
    assert (record.name, record.levelno) == ("fastenough.renderer", logging.WARNING)
    assert "https://ex/a.png" in record.getMessage()


def test_a_long_url_is_truncated_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    url = _data_url(bytes(100_000), "image/" + "x" * 100_000)
    page = _page(f"<img src='{url}'>")
    page.layout()

    assert list(page.image_errors) == [url]
    (record,) = caplog.records
    assert url[:200] in record.getMessage()
    assert url[:201] not in record.getMessage()
    assert len(record.getMessage()) < 1000


def test_image_errors_is_a_copy() -> None:
    page = _page("<img src='a.png'>", lambda url: None)
    assert page.image_errors == {}  # nothing is loaded yet
    page.layout()
    page.image_errors.clear()
    assert list(page.image_errors) == ["https://ex/a.png"]


def test_a_failed_image_does_not_keep_the_page_alive() -> None:
    class TrackedPage(renderer.Page):
        __slots__ = ("__weakref__",)

    page = TrackedPage(
        dom.parse("<img src='a.png'>"),
        loader=lambda url: FAKE,
        image_decoders=[Fake(error=OSError("native"))],
    )
    page.layout()
    errors = page.image_errors
    reference = weakref.ref(page)

    gc.collect()
    gc.disable()
    try:
        del page
        assert reference() is None
    finally:
        gc.enable()

    (error,) = errors.values()
    assert error.__traceback__ is None
    assert error.__cause__.__traceback__ is None


def test_the_traceback_is_logged_at_debug_level(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="fastenough.renderer")
    _page("<img src='a.png'>", lambda url: FAKE, Fake(error=OSError("native"))).layout()

    assert "in decode" in caplog.text
    assert "OSError: native" in caplog.text


def test_image_decoders_are_stored_as_given_at_construction() -> None:
    decoders = [Fake()]
    page = renderer.Page(
        dom.parse("<img src='a'>"), loader=lambda url: FAKE, image_decoders=decoders
    )
    decoders.clear()
    assert len(_drawn(page)) == 1
