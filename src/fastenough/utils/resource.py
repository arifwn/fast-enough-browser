"""A loaded resource with its MIME type, as a ``loader`` may return it (ADR 0019)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Resource", "ResourcePending", "mime_charset", "mime_essence"]

# HTTP whitespace (Fetch) plus form feed.
_WHITESPACE = " \t\r\n\f"
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


class ResourcePending(Exception):
    """Raised by a ``loader``: the resource has not arrived yet (ADR 0046).

    The page is drawn without it and asks again after
    ``Page.resources_arrived`` names its URL. Unlike any other exception it is
    not a failure: nothing is remembered or reported.
    """


@dataclass(frozen=True, slots=True)
class Resource:
    """Data a loader fetched, with the ``Content-Type`` it was served with.

    ``data`` is ``bytes``, or ``str`` for text the loader already decoded
    (``bytearray`` and ``memoryview`` are copied to ``bytes``).
    ``content_type`` is the raw header value, parameters included.
    """

    data: bytes | str
    content_type: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.data, (bytearray, memoryview)):
            object.__setattr__(self, "data", bytes(self.data))
        elif not isinstance(self.data, (bytes, str)):
            raise TypeError(
                f"Resource data must be bytes or str, got {type(self.data).__name__}"
            )
        if self.content_type is not None and not isinstance(self.content_type, str):
            raise TypeError(
                "Resource content_type must be str or None, "
                f"got {type(self.content_type).__name__}"
            )


def mime_essence(content_type: str | None) -> str | None:
    """Return the lowercase ``type/subtype`` of a ``Content-Type``, or ``None``."""
    if content_type is None:
        return None
    essence = content_type.partition(";")[0].strip(_WHITESPACE)
    return essence.translate(_ASCII_LOWER) or None


def mime_charset(content_type: str | None) -> str | None:
    """Return the ``charset`` parameter of a ``Content-Type``, or ``None``.

    Follows the parameter parsing of the MIME Sniffing Standard: the first
    ``charset`` wins and a quoted value may hold ``;`` and backslash escapes.
    """
    if content_type is None:
        return None
    end = len(content_type)
    position = content_type.find(";")
    if position < 0:
        return None
    while position < end:
        position += 1
        while position < end and content_type[position] in _WHITESPACE:
            position += 1
        start = position
        while position < end and content_type[position] not in ";=":
            position += 1
        name = content_type[start:position].translate(_ASCII_LOWER)
        if position >= end or content_type[position] == ";":
            continue
        position += 1
        if position < end and content_type[position] == '"':
            position += 1
            chars: list[str] = []
            while position < end and content_type[position] != '"':
                if content_type[position] == "\\" and position + 1 < end:
                    position += 1
                chars.append(content_type[position])
                position += 1
            value = "".join(chars)
            while position < end and content_type[position] != ";":
                position += 1
        else:
            start = position
            while position < end and content_type[position] != ";":
                position += 1
            value = content_type[start:position].rstrip(_WHITESPACE)
            if not value:
                continue
        if name == "charset":
            return value or None
    return None
