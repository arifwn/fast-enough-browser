"""Images over the cells of a :class:`~.output.Screen` (ADR 0012, 0017).

A page drawn as pixels is cut into one picture for each row of cells, and a
row that did not change is the same picture as before, wherever a scroll has
put it: kitty places the image it holds again without its pixels, and sixel
and iTerm2 rows are not encoded again, and not written where they stay.

The kitty protocol keeps image data in the terminal: an image is sent once
under a number, and placed, deleted and placed again as the page moves. Sixel
and iTerm2 images are only pixels on the cells: whatever writes a cell erases
them, so they are drawn again, and the screen is cleared when one moves.
The encoders are those of :mod:`fastenough.renderer.terminal`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import Image
from fastenough.renderer.terminal import encode_iterm2, encode_kitty, encode_sixel
from fastenough.renderer.terminal.sixel import DEFAULT_MAX_PIXELS

__all__ = [
    "PROTOCOLS",
    "Graphics",
    "Picture",
    "crop_cells",
    "invert",
    "pixel_page",
]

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
    # An animation's frame: it takes the place of the last one, over it.
    animated: bool = field(default=False, compare=False)
    # It has transparent pixels, so what it replaces must be erased first.
    erase: bool = field(default=False, compare=False)
    # A row of a page's picture: opaque, and as large as its cells.
    tile: bool = field(default=False, compare=False)

    @property
    def place(self) -> tuple[int, int, int, int]:
        return self.row, self.column, self.rows, self.columns

    def overlaps(self, other: Picture) -> bool:
        return (
            self.row < other.row + other.rows
            and other.row < self.row + self.rows
            and self.column < other.column + other.columns
            and other.column < self.column + self.columns
        )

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
        return replace(
            self,
            row=top,
            column=left,
            rows=bottom - top,
            columns=right - left,
            source=source,
        )


def pixel_page(
    rgba: bytes | bytearray,
    size: tuple[int, int],
    row: int,
    column: int,
    cell_size: tuple[int, int],
    caret: Sequence[int] | None = None,
    held: dict[bytes, Image] | None = None,
) -> list[Picture]:
    """A page drawn as pixels, placed from a cell on: pixel mode (ADR 0012),
    one picture for each row of cells.

    ``caret`` is ``[x, y, width, height]`` in the pixels of the page: the
    terminal's own cursor cannot go inside an image, so it is drawn into it.
    ``held`` are the images of the last call by their pixels; a row that is
    one of them uses it, and it is left holding those of this call.
    """
    width, height = size
    cell_width, cell_height = cell_size
    columns = -(-width // cell_width)
    across = columns * cell_width
    found: dict[bytes, Image] = {}
    pictures = []
    for number in range(-(-height // cell_height)):
        top = number * cell_height
        pixels = crop_cells(rgba, size, 0, top, across, cell_height)
        if caret is not None:
            x, y, w, h = caret
            pixels = invert(pixels, (across, cell_height), (x, y - top, w, h))
        image = found.get(pixels)
        if image is None:
            image = held.get(pixels) if held is not None else None
            if image is None:
                image = Image(across, cell_height, pixels)
            found[pixels] = image
        pictures.append(
            Picture(
                row + number,
                column,
                1,
                columns,
                image,
                Rect(0, 0, across, cell_height),
                tile=True,
            )
        )
    if held is not None:
        held.clear()
        held.update(found)
    return pictures


def crop_cells(
    rgba: bytes | bytearray,
    size: tuple[int, int],
    x: int,
    y: int,
    width: int,
    height: int,
) -> bytes:
    """``width`` by ``height`` pixels of ``rgba`` from ``(x, y)``. Where that
    runs over the right or the bottom edge the last column or row goes on, so
    that the result is not stretched over its cells."""
    stride = size[0] * 4
    inside = min(width, size[0] - x)
    rows = []
    for line in range(y, min(y + height, size[1])):
        start = line * stride + x * 4
        part = rgba[start : start + inside * 4]
        if inside < width:
            part += part[-4:] * (width - inside)
        rows.append(part)
    rows += rows[-1:] * (height - len(rows))
    return b"".join(rows)


def invert(rgba: bytes, size: tuple[int, int], caret: Sequence[int]) -> bytes:
    """``rgba`` with the colours of the rectangle ``caret`` turned over."""
    width, height = size
    x, y, w, h = caret
    right = min(width, x + max(1, w))
    if right <= max(0, x) or min(height, y + h) <= max(0, y):
        return rgba
    data = bytearray(rgba)
    for line in range(max(0, y), min(height, y + h)):
        start = (line * width + max(0, x)) * 4
        stop = (line * width + right) * 4
        for at in range(start, stop, 4):
            data[at : at + 3] = bytes(255 - part for part in data[at : at + 3])
    return bytes(data)


def _swaps(
    shown: list[Picture], pictures: list[Picture], tiles: bool = True
) -> tuple[list[Picture], list[Picture]] | None:
    """What was added and removed, if all of it is new pictures over old ones,
    which need no clearing: an animation's frames and, with ``tiles``, the
    rows of a page. (Where pictures are not pixels of the cells, as in kitty,
    a row that moved would be left at its old place.)"""
    added = [p for p in pictures if p not in shown]
    removed = [p for p in shown if p not in pictures]
    if not all(p.animated or (tiles and p.tile) for p in added):
        return None
    if not tiles and any(p.tile for p in removed):
        return None
    places = {p.place for p in added}
    if not all(p.place in places for p in removed):
        return None
    return added, removed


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
        if self.protocol == "kitty" or not self.shown or pictures == self.shown:
            return False
        return _swaps(self.shown, pictures) is None

    def stale_rows(self, pictures: list[Picture]) -> set[int]:
        """Rows whose old pixels would show through a new frame."""
        if self.protocol == "kitty":
            return set()
        return {
            row
            for picture in pictures
            if picture.erase and picture not in self.shown
            for row in range(picture.row, picture.row + picture.rows)
        }

    def draw(
        self, pictures: list[Picture], written: set[int], cleared: bool
    ) -> list[bytes]:
        """The bytes that show ``pictures``, after the rows in ``written`` were
        written again and, with ``cleared``, the screen erased."""
        out: list[bytes] = []
        if self.protocol == "kitty":
            if pictures != self.shown or cleared:
                swaps = None if cleared else _swaps(self.shown, pictures, tiles=False)
                if swaps is None or not self.shown:
                    out += self._kitty(pictures)
                else:
                    out += self._kitty_swap(pictures, *swaps)
        else:
            drawn: list[Picture] = []
            for picture in pictures:
                touched = range(picture.row, picture.row + picture.rows)
                if (
                    cleared
                    or picture not in self.shown
                    or not written.isdisjoint(touched)
                    # What lies over a picture drawn again goes on top again.
                    or any(picture.overlaps(under) for under in drawn)
                ):
                    drawn.append(picture)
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
            out += self._kitty_place(picture)
        return out

    def _kitty_swap(
        self,
        pictures: list[Picture],
        added: list[Picture],
        removed: list[Picture],
    ) -> list[bytes]:
        """Show the new frames, then delete the old: nothing else moves."""
        out: list[bytes] = []
        for picture in added:
            out += self._kitty_place(picture)
        used = {picture.image for picture in pictures}
        for picture in removed:
            if picture.image in used:
                continue
            number = self._numbers.pop(picture.image, None)
            if number is not None:
                out.append(f"\x1b_Ga=d,d=I,i={number},q=2\x1b\\".encode("ascii"))
        return out

    def _kitty_place(self, picture: Picture) -> list[bytes]:
        out = []
        number = self._numbers.get(picture.image)
        if number is None:
            number = self._numbers[picture.image] = self._next
            self._next = self._next % 0xFFFFFFFF + 1
            out.append(
                encode_kitty(picture.image, 0, 0, image_id=number, action="transmit")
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
                    # Rows that look the same are one image, placed for each.
                    placement_id=picture.row + 1 if picture.tile else None,
                )
            )
        except ValueError:
            pass  # nothing of the image is in the source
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
