"""Playing animated images: the frames, the timing and the memory budget.

Time is given in, never read: :meth:`Animations.advance` takes the
milliseconds that passed. An :class:`AnimatedImage` stands for one image URL,
so every place that shows the URL shows the same frame. Its pixels are those
of the frame it was last :meth:`~AnimatedImage.sync`-ed to; a new one shows
the first frame, and stays on it until something advances it.

Frames are decoded when a frame after the first is first wanted, so a page
that is only drawn once (a screenshot) pays nothing for them. The frame list
is that of :class:`~.frames.DecodedImage`, whatever the format;
:func:`animation_timing` recognizes the animated GIF, WebP and PNG files.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterator, Sequence
from itertools import accumulate

from . import Image
from .apng import apng_timing
from .frames import DecodedImage
from .gif import gif_timing
from .webp import webp_timing

__all__ = [
    "DEFAULT_ANIMATION_BUDGET",
    "AnimatedImage",
    "Animations",
    "animation_timing",
    "frame_duration",
]

#: Total pixels of all the decoded frames of one :class:`Animations`: 64
#: megapixels, 256 MB of RGBA, an eighth of the sandboxed engine's memory
#: limit. Past it an image shows its first frame only.
DEFAULT_ANIMATION_BUDGET = 64 * 1024 * 1024

# Chrome plays a delay of 0 or 1 centisecond as 100 ms.
_SHORT_DELAY = 10
_DEFAULT_DELAY = 100


def frame_duration(duration_ms: int) -> int:
    """How long a frame with the file's delay ``duration_ms`` is shown."""
    return _DEFAULT_DELAY if duration_ms <= _SHORT_DELAY else duration_ms


def animation_timing(data: bytes, max_pixels: int) -> tuple[list[int], int] | None:
    """The frame delays of an animated file in milliseconds and its play
    count, read without decompressing anything. ``None`` for a still or broken
    file, or one over ``max_pixels``."""
    if data[:3] == b"GIF":
        return gif_timing(data, max_pixels)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return webp_timing(data, max_pixels)
    return apng_timing(data, max_pixels)


class AnimatedImage(Image):
    """The one image of an animated URL: its pixels follow the current frame.

    Unlike other images it changes, at :meth:`sync` only. ``index`` is the
    frame that is due, ``shown`` the one the pixels are of.
    """

    __slots__ = (
        "_decode",
        "_elapsed",
        "_ends",
        "_first",
        "_frames",
        "_loops",
        "_plays",
        "_waiting",
        "failed",
        "index",
        "shown",
        "started",
    )

    def __init__(
        self,
        first: Image,
        durations: Sequence[int],
        loop_count: int,
        decode: Callable[[Callable[..., object] | None], DecodedImage],
    ) -> None:
        super().__init__(first.width, first.height, first.rgba)
        self._ends = list(accumulate(frame_duration(d) for d in durations))
        self._loops = loop_count
        self._decode = decode
        self._frames: tuple[Image, ...] | None = None
        self._first: Image | None = None
        self.failed: Exception | None = None
        self.index = 0
        self.shown = 0
        self.started = False
        # The time already in the current play, and the plays that are over.
        self._elapsed = 0
        self._plays = 0
        # Started, but no time has passed for it yet.
        self._waiting = False

    @property
    def frame_count(self) -> int:
        return len(self._ends)

    def first_frame(self) -> Image:
        """The first frame, as a still image whose pixels never change."""
        if self._frames is not None:
            return self._frames[0]
        if self._first is None:
            # Before the frames are decoded, the pixels are the first frame.
            self._first = Image(self.width, self.height, self.rgba)
        return self._first

    @property
    def decoded(self) -> bool:
        """Whether the frames are decoded, so that :meth:`sync` is cheap."""
        return self._frames is not None

    @property
    def finished(self) -> bool:
        """Whether the last play is over, so that no more frames are due."""
        if self.failed is not None:
            return True
        return bool(self._loops) and self._plays >= self._loops

    def start(self) -> None:
        """The image was shown: time passes for it from the next advance on."""
        if not self.started:
            self.started = True
            self._waiting = True

    def advance(self, elapsed_ms: int) -> None:
        """Let ``elapsed_ms`` pass. Only the frame that is due changes."""
        if not self.started or self.finished:
            return
        if self._waiting:
            # The time given began before the image was shown.
            self._waiting = False
            return
        total = self._ends[-1]
        plays, self._elapsed = divmod(self._elapsed + max(0, elapsed_ms), total)
        self._plays += plays
        if self.finished:
            self.index = len(self._ends) - 1
            self._elapsed = 0
        else:
            self.index = bisect_right(self._ends, self._elapsed)

    def next_ms(self) -> int | None:
        """Milliseconds until another frame is due, ``None`` if none will be."""
        if self.finished or not self.started:
            return None
        return self._ends[bisect_right(self._ends, self._elapsed)] - self._elapsed

    def sync(
        self,
        progress: Callable[..., object] | None = None,
        check: Callable[[Exception], object] | None = None,
    ) -> bool:
        """Show the frame that is due. Whether the pixels changed.

        The first call for a later frame decodes them all. If that fails, the
        image stays as it is for good and :attr:`failed` says why. ``check``
        sees that error first and may raise it again (a progress callback's
        exception is not the image's fault).
        """
        if self.index == self.shown or self.failed is not None:
            return False
        if self._frames is None:
            try:
                decoded = self._decode(progress)
                if len(decoded.frames) != len(self._ends) or (
                    decoded.width,
                    decoded.height,
                ) != (self.width, self.height):
                    raise ValueError("the frames do not match the file's blocks")
            except Exception as error:  # noqa: BLE001 - a broken image is data
                if check is not None:
                    check(error)
                self.failed = error
                self.index = self.shown
                return False
            self._frames = tuple(frame.image for frame in decoded.frames)
        self.shown = self.index
        self._rgba = self._frames[self.shown].rgba
        return True


class Animations:
    """The animated images of a page, by URL, within a memory budget.

    It outlives a :class:`~fastenough.renderer.Page` if the caller keeps it, so
    that a page built again goes on playing where it was.
    """

    def __init__(self, budget: int = DEFAULT_ANIMATION_BUDGET) -> None:
        self.budget = budget
        #: Pixels of the frames of the images registered.
        self.used = 0
        self._images: dict[str, AnimatedImage] = {}

    def get(self, url: str) -> AnimatedImage | None:
        return self._images.get(url)

    def add(
        self,
        url: str,
        first: Image,
        durations: Sequence[int],
        loop_count: int,
        decode: Callable[[Callable[..., object] | None], DecodedImage],
    ) -> Image:
        """The image to show for ``url``: ``first`` itself when its frames do
        not fit in what is left of the budget."""
        pixels = first.width * first.height * len(durations)
        if self.used + pixels > self.budget:
            return first
        self.used += pixels
        image = self._images[url] = AnimatedImage(first, durations, loop_count, decode)
        return image

    def advance(self, elapsed_ms: int) -> None:
        """Let time pass for every image that was shown. Cheap: no pixels
        change until :meth:`AnimatedImage.sync`."""
        for image in self._images.values():
            image.advance(elapsed_ms)

    def __iter__(self) -> Iterator[AnimatedImage]:
        return iter(self._images.values())

    def __len__(self) -> int:
        return len(self._images)
