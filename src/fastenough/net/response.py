"""What a fetch returned (ADR 0035)."""

from __future__ import annotations

from dataclasses import dataclass, field

from fastenough.utils.resource import mime_charset

from .headers import Headers

__all__ = ["Response"]


@dataclass(frozen=True, slots=True)
class Response:
    """The answer to a request. The body is complete and decoded.

    ``url`` is the final URL, after redirects, and ``url_list`` every URL
    that was asked, the first one first. An HTTP error status is a response
    like any other; see :attr:`ok`. ``from_cache`` says that the body came from
    the cache, after a ``304`` too.
    """

    url: str
    status: int = 200
    status_text: str = "OK"
    headers: Headers = field(default_factory=Headers)
    body: bytes = b""
    url_list: tuple[str, ...] = ()
    from_cache: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", Headers(self.headers))
        if not isinstance(self.body, bytes):
            object.__setattr__(self, "body", bytes(self.body))
        if not self.url_list:
            object.__setattr__(self, "url_list", (self.url,))

    @property
    def ok(self) -> bool:
        """Whether the status is 200 to 299."""
        return 200 <= self.status <= 299

    @property
    def redirected(self) -> bool:
        return len(self.url_list) > 1

    @property
    def content_type(self) -> str | None:
        """The ``Content-Type`` header, the last one if repeated."""
        values = self.headers.get_all("content-type")
        return values[-1] if values else None

    @property
    def charset(self) -> str | None:
        """The ``charset`` of the ``Content-Type`` header.

        Only the header counts. Give it to :func:`fastenough.dom.parse_bytes`
        as ``transport_encoding``, which does the sniffing.
        """
        return mime_charset(self.content_type)
