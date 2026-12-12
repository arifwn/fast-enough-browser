"""What a decoder returns: :class:`DecodedImage` and its :class:`ImageFrame` objects.

They live apart from ``decoder`` so that codecs which build them, such as
``gif``, can be imported by it.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import Image

__all__ = ["DecodedImage", "ImageFrame"]


@dataclass(frozen=True, slots=True)
class ImageFrame:
    """One frame of a decoded image: the full canvas, already composited."""

    image: Image
    duration_ms: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.image, Image):
            raise TypeError(
                f"ImageFrame image must be an Image, got {type(self.image).__name__}"
            )
        if not isinstance(self.duration_ms, int):
            raise TypeError(
                "ImageFrame duration_ms must be an int, "
                f"got {type(self.duration_ms).__name__}"
            )
        if self.duration_ms < 0:
            raise ValueError(
                f"ImageFrame duration_ms must be >= 0, got {self.duration_ms}"
            )


@dataclass(frozen=True, slots=True)
class DecodedImage:
    """Every decoded frame of an image, all of one non-zero size.

    ``loop_count`` is how many times to play an animation; 0 means forever.
    """

    frames: tuple[ImageFrame, ...]
    loop_count: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.frames, tuple):
            raise TypeError(
                f"DecodedImage frames must be a tuple, got {type(self.frames).__name__}"
            )
        if not self.frames:
            raise ValueError("DecodedImage needs at least one frame")
        for frame in self.frames:
            if not isinstance(frame, ImageFrame):
                raise TypeError(
                    "DecodedImage frames must be ImageFrame objects, "
                    f"got {type(frame).__name__}"
                )
        width, height = self.width, self.height
        if width <= 0 or height <= 0:
            raise ValueError(f"DecodedImage is empty: {width}x{height}")
        for index, frame in enumerate(self.frames):
            if frame.image.width != width or frame.image.height != height:
                raise ValueError(
                    f"DecodedImage frame {index} is "
                    f"{frame.image.width}x{frame.image.height}, "
                    f"frame 0 is {width}x{height}"
                )
        if not isinstance(self.loop_count, int):
            raise TypeError(
                "DecodedImage loop_count must be an int, "
                f"got {type(self.loop_count).__name__}"
            )
        if self.loop_count < 0:
            raise ValueError(
                f"DecodedImage loop_count must be >= 0, got {self.loop_count}"
            )

    @property
    def image(self) -> Image:
        """The first frame's image."""
        return self.frames[0].image

    @property
    def width(self) -> int:
        """Canvas width in pixels."""
        return self.frames[0].image.width

    @property
    def height(self) -> int:
        """Canvas height in pixels."""
        return self.frames[0].image.height

    @property
    def is_animated(self) -> bool:
        """Whether more than one frame was returned."""
        return len(self.frames) > 1
