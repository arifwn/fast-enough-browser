"""Images over the cells of a :class:`~.output.Screen` (ADR 0012, 0017).

The kitty protocol keeps image data in the terminal: an image is sent once
under a number, and placed, deleted and placed again as the page moves. Sixel
and iTerm2 images are only pixels on the cells: whatever writes a cell erases
them, so they are drawn again, and the screen is cleared when one moves.
The encoders are those of :mod:`fastenough.renderer.terminal`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import Image
from fastenough.renderer.terminal import encode_iterm2, encode_kitty, encode_sixel
from fastenough.renderer.terminal.sixel import DEFAULT_MAX_PIXELS

__all__ = ["PROTOCOLS", "Graphics", "Picture", "pixel_page"]

PROTOCOLS = ("kitty", "iterm2", "sixel")
# Encoded sixel and iTerm2 images kept for redraws.
_CACHE_BYTES = 16 << 20

_KITTY_DELETE_ALL = b"\x1b_Ga=d,d=A,q=2\x1b\\"
_KITTY_UNPLACE = b"\x1b_Ga=d,d=a,q=2\x1b\\"


@dataclass(frozen=True, slots=True)
class Picture:
    """``source`` of ``image`` (pixels) scaled into cells of the frame."""

    row: int
    column: int
    rows: int
    columns: int
    image: Image
    source: Rect

    def clipped(self, rows: int, columns: int) -> Picture | None:
        """What shows in a frame of ``rows`` by ``columns`` cells."""
        top, left = max(0, self.row), max(0, self.column)
        bottom = min(rows, self.row + self.rows)
        right = min(columns, self.column + self.columns)
        if bottom <= top or right <= left or self.rows <= 0 or self.columns <= 0:
            return None
        if (top, left, bottom - top, right - left) == (
            self.row,
            self.column,
            self.rows,
            self.columns,
        ):
            return self
        across = self.source.width / self.columns
        down = self.source.height / self.rows
        source = Rect(
            self.source.x + (left - self.column) * across,
            self.source.y + (top - self.row) * down,
            (right - left) * across,
            (bottom - top) * down,
        )
        return Picture(top, left, bottom - top, right - left, self.image, source)


def pixel_page(
    rgba: bytes,
    size: tuple[int, int],
    row: int,
    column: int,
    cell_size: tuple[int, int],
    caret: Sequence[int] | None = None,
) -> Picture:
    """A page drawn as pixels, placed from a cell on: pixel mode (ADR 0012).

    ``caret`` is ``[x, y, width, height]`` in the pixels of the page: the
    terminal's own cursor cannot go inside an image, so it is drawn into it.
    """
    width, height = size
    if caret is not None:
        data = bytearray(rgba)
        x, y, w, h = caret
        for line in range(max(0, y), min(height, y + h)):
            start = (line * width + max(0, x)) * 4
            stop = (line * width + min(width, x + max(1, w))) * 4
            for at in range(start, stop, 4):
                data[at : at + 3] = bytes(255 - part for part in data[at : at + 3])
        rgba = bytes(data)
    columns = -(-width // cell_size[0])
    rows = -(-height // cell_size[1])
    image = Image(width, height, rgba)
    return Picture(row, column, rows, columns, image, Rect(0, 0, width, height))


class Graphics:
    """What is shown of one protocol's images, and the bytes to change it."""

    def __init__(self, protocol: str, cell_size: tuple[int, int] = (8, 16)) -> None:
        if protocol not in PROTOCOLS:
            raise ValueError(f"unknown graphics protocol: {protocol!r}")
        self.protocol = protocol
        self.cell_size = cell_size
        self.shown: list[Picture] = []
        self._numbers: dict[Image, int] = {}
        self._next = 1
        self._encoded: dict[tuple, bytes] = {}
        self._encoded_size = 0

    def visible(
        self, pictures: Sequence[Picture], rows: int, columns: int
    ) -> list[Picture]:
        # A sixel image on the last line makes many terminals scroll.
        if self.protocol == "sixel":
            rows -= 1
        parts = (picture.clipped(rows, columns) for picture in pictures)
        return [p for p in parts if p is not None and p.image.width and p.image.height]

    def must_clear(self, pictures: list[Picture]) -> bool:
        """Whether old pixels would stay behind unless the screen is cleared."""
        return self.protocol != "kitty" and bool(self.shown) and pictures != self.shown

    def draw(
        self, pictures: list[Picture], written: set[int], cleared: bool
    ) -> list[bytes]:
        """The bytes that show ``pictures``, after the rows in ``written`` were
        written again and, with ``cleared``, the screen erased."""
        out: list[bytes] = []
        if self.protocol == "kitty":
            if pictures != self.shown or cleared:
                out += self._kitty(pictures)
        else:
            for picture in pictures:
                touched = range(picture.row, picture.row + picture.rows)
                if (
                    cleared
                    or picture not in self.shown
                    or not written.isdisjoint(touched)
                ):
                    data = self._encode(picture)
                    if data:
                        out.append(_at(picture) + data)
        self.shown = list(pictures)
        return out

    def forget(self) -> list[bytes]:
        """Remove everything from the terminal."""
        out = [_KITTY_DELETE_ALL] if self.protocol == "kitty" and self._numbers else []
        self.shown = []
        self._numbers.clear()
        return out

    def _kitty(self, pictures: list[Picture]) -> list[bytes]:
        out = [_KITTY_UNPLACE] if self.shown else []
        used = {picture.image for picture in pictures}
        for image in [i for i in self._numbers if i not in used]:
            number = self._numbers.pop(image)
            out.append(f"\x1b_Ga=d,d=I,i={number},q=2\x1b\\".encode("ascii"))
        for picture in pictures:
            number = self._numbers.get(picture.image)
            if number is None:
                number = self._numbers[picture.image] = self._next
                self._next = self._next % 0xFFFFFFFF + 1
                out.append(
                    encode_kitty(
                        picture.image, 0, 0, image_id=number, action="transmit"
                    )
                )
            try:
                out.append(
                    _at(picture)
                    + encode_kitty(
                        picture.image,
                        picture.columns,
                        picture.rows,
                        source=picture.source,
                        image_id=number,
                        action="place",
                    )
                )
            except ValueError:
                continue  # nothing of the image is in the source
        return out

    def _encode(self, picture: Picture) -> bytes:
        key = (picture.image, picture.source, picture.rows, picture.columns)
        data = self._encoded.get(key)
        if data is not None:
            return data
        try:
            if self.protocol == "iterm2":
                data = encode_iterm2(
                    picture.image,
                    picture.columns,
                    picture.rows,
                    source=picture.source,
                )
            else:
                width = picture.columns * self.cell_size[0]
                height = picture.rows * self.cell_size[1]
                if width * height > DEFAULT_MAX_PIXELS:
                    return b""
                data = encode_sixel(picture.image, width, height, source=picture.source)
        except ValueError:
            return b""
        if self._encoded_size + len(data) > _CACHE_BYTES:
            self._encoded.clear()
            self._encoded_size = 0
        if len(data) <= _CACHE_BYTES:
            self._encoded[key] = data
            self._encoded_size += len(data)
        return data


def _at(picture: Picture) -> bytes:
    return f"\x1b[{picture.row + 1};{picture.column + 1}H".encode("ascii")
