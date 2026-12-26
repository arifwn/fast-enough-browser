"""Lazy CSS ``@font-face`` sources for the font matcher."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

from fastenough.css import StyleResolver
from fastenough.css.values import FontSrcLocal, FontSrcUrl, Percentage
from fastenough.utils.progress import ProgressEvent, _reporter
from fastenough.utils.resource import Resource, ResourcePending
from fastenough.utils.url import resolve_url

from .._data_url import parse_data_url
from .source import FontFace, FontSource
from .truetype import FontError, VectorFont, parse_truetype

__all__ = ["WebFontSource"]

_LOG = logging.getLogger("fastenough.renderer")
DEFAULT_MAX_FONT_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_FONT_FETCHES = 64


class _FontBudget:
    def __init__(self, max_bytes: int, max_fetches: int) -> None:
        if not isinstance(max_bytes, int) or max_bytes < 0:
            raise ValueError("max_font_bytes must be a non-negative integer")
        if not isinstance(max_fetches, int) or max_fetches < 0:
            raise ValueError("max_font_fetches must be a non-negative integer")
        self.max_bytes = max_bytes
        self.max_fetches = max_fetches
        self.urls: set[str] = set()
        self.raw: dict[str, bytes] = {}


class _AdjustedFont:
    """Apply CSS metric descriptors in font units for measurement and paint."""

    def __init__(self, font: VectorFont, descriptors: dict[str, Any]) -> None:
        self._font = font
        adjust = descriptors.get("size-adjust", Percentage(100.0)).value / 100.0
        self.units_per_em = font.units_per_em / adjust if adjust else float("inf")
        self.key = (
            font.key
            + ":css:"
            + repr(
                tuple(
                    descriptors.get(name)
                    for name in (
                        "size-adjust",
                        "ascent-override",
                        "descent-override",
                        "line-gap-override",
                    )
                )
            )
        )
        for attr, descriptor, sign in (
            ("ascender", "ascent-override", 1),
            ("descender", "descent-override", -1),
            ("line_gap", "line-gap-override", 1),
        ):
            value = descriptors.get(descriptor, "normal")
            setattr(
                self,
                attr,
                getattr(font, attr)
                if value == "normal"
                else sign * font.units_per_em * value.value / 100.0,
            )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._font, name)


class _WebFace:
    def __init__(self, source: WebFontSource, descriptors: dict[str, Any]) -> None:
        self._source = source
        self._descriptors = descriptors
        self.family = descriptors["font-family"]
        self.weight = descriptors.get("font-weight", 400.0)
        self.width = descriptors.get("font-width", Percentage(100.0))
        self.style = descriptors.get("font-style", "normal")
        if self.weight == "auto":
            self.weight = 400.0
        if self.width == "auto":
            self.width = Percentage(100.0)
        if self.style == "auto":
            self.style = "normal"
        self._font: VectorFont | None = None
        self._web_face = True

    def has_character(self, code_point: int) -> bool:
        ranges = self._descriptors.get("unicode-range", ((0, 0x10FFFF),))
        if not any(start <= code_point <= end for start, end in ranges):
            return False
        self.open()
        return bool(self.check_glyph(code_point))

    def check_glyph(self, code_point: int) -> int:
        """Return the glyph for ``code_point``, reading its outline as a test."""
        font = self.open()
        try:
            glyph = font.glyph_id(code_point)
            if glyph:
                font.glyph_path(glyph)
            return glyph
        except Exception as exc:
            if exc is self._source._progress_failure:
                raise
            error = FontError(str(exc))
            self._source._record_error(self.family, error)
            raise error from exc

    def open(self) -> VectorFont:
        if self._font is not None:
            return self._font
        failures = []
        failure_names = []
        for entry in self._descriptors["src"]:
            failure_name = self.family
            try:
                if isinstance(entry, FontSrcLocal):
                    failure_name = f"local({entry.name})"
                    font = self._source._local(entry.name)
                elif isinstance(entry, FontSrcUrl):
                    if entry.format is not None and entry.format.lower() not in (
                        "truetype",
                        "opentype",
                        "woff",
                    ):
                        continue
                    if entry.tech:
                        continue
                    url = resolve_url(
                        entry.url.base or self._source.base_url, entry.url.value
                    )
                    failure_name = url
                    font = self._source._load(url)
                else:
                    continue
                if any(
                    name in self._descriptors
                    for name in (
                        "size-adjust",
                        "ascent-override",
                        "descent-override",
                        "line-gap-override",
                    )
                ):
                    font = _AdjustedFont(font, self._descriptors)
                self._font = font
                return font
            except ResourcePending:
                # Not a failure and no reason to try the next ``src``: the
                # text takes a fallback until the file is here.
                raise FontError("web font not arrived") from None
            except FontError as exc:
                if exc is self._source._progress_failure or any(
                    exc is getattr(source, "_progress_failure", None)
                    for source in self._source.sources
                ):
                    raise
                failures.append(str(exc))
                failure_names.append(failure_name)
        error = FontError("no usable font source: " + "; ".join(failures))
        self._source._record_error(
            failure_names[0] if failure_names else self.family, error
        )
        raise error


class WebFontSource:
    """A lazy font source built from a resolver's enabled font-face rules."""

    _web_font_source = True

    def __init__(
        self,
        resolver: StyleResolver,
        loader: Callable[[str], object] | None,
        *,
        base_url: str | None = None,
        sources: Sequence[FontSource] = (),
        max_font_bytes: int = DEFAULT_MAX_FONT_BYTES,
        max_font_fetches: int = DEFAULT_MAX_FONT_FETCHES,
    ) -> None:
        self.loader = loader
        self.base_url = base_url
        self.sources = tuple(sources)
        self._budget = _FontBudget(max_font_bytes, max_font_fetches)
        self.errors: dict[str, Exception] = {}
        # URLs the loader said have not arrived.
        self.pending: set[str] = set()
        self._loaded: dict[str, VectorFont | FontError] = {}
        self.progress: Callable[[ProgressEvent], object] | None = None
        self._progress_failure: BaseException | None = None
        self._progress_url: str | None = None
        self._faces = tuple(
            _WebFace(self, rule.descriptors) for rule in resolver.font_faces()
        )

    def faces(self) -> tuple[FontFace, ...]:
        return self._faces

    def _local(self, name: str) -> VectorFont:
        for source in self.sources:
            lookup = getattr(source, "local_face", None)
            if lookup is not None:
                face = lookup(name)
                if face is not None:
                    return face.open()
        raise FontError(f"local font not found: {name}")

    def _record_error(self, name: str, error: FontError) -> None:
        if name not in self.errors:
            self.errors[name] = FontError(str(error))
            _LOG.warning("Could not load font %s: %s", name[:200], error)

    def _report(self, event: ProgressEvent) -> None:
        assert self.progress is not None
        try:
            self.progress(replace(event, resource=event.resource or self._progress_url))
        except BaseException as exc:
            self._progress_failure = exc
            raise

    def _load(self, url: str) -> VectorFont:
        cached = self._loaded.get(url)
        if cached is not None:
            if isinstance(cached, FontError):
                raise FontError(str(cached))
            return cached
        self._progress_failure = None
        self._progress_url = url
        reporter = _reporter(self._report if self.progress else None)
        try:
            data = self._budget.raw.get(url)
            if data is None:
                if url not in self._budget.urls:
                    if len(self._budget.urls) >= self._budget.max_fetches:
                        raise FontError("web font fetch limit exceeded")
                    self._budget.urls.add(url)
                with (
                    reporter.start("fetch", url)
                    if reporter is not None
                    else nullcontext()
                ):
                    if url.lower().startswith("data:"):
                        if len(url) > self._budget.max_bytes * 3 + 4096:
                            raise FontError("web font exceeds size limit")
                        data, _ = parse_data_url(url)
                    else:
                        if self.loader is None:
                            raise FontError("no font loader")
                        data = self.loader(url)
                        if isinstance(data, Resource):
                            data = data.data
                        elif isinstance(data, tuple) and data:
                            data = data[0]
                        if not isinstance(data, (bytes, bytearray, memoryview)):
                            raise FontError("font loader did not return bytes")
                        if (
                            isinstance(data, memoryview)
                            and data.nbytes > self._budget.max_bytes
                        ):
                            raise FontError("web font exceeds size limit")
                    if len(data) > self._budget.max_bytes:
                        raise FontError("web font exceeds size limit")
                    data = bytes(data)
                    self._budget.raw[url] = data
            font = parse_truetype(
                data, progress=self._report if self.progress else None
            )
            # A broken ``.notdef`` would otherwise fail while painting.
            font.glyph_path(0)
        except ResourcePending:
            self.pending.add(url)
            raise
        except Exception as exc:
            if exc is self._progress_failure:
                raise
            error = FontError(str(exc))
            self._loaded[url] = FontError(str(error))
            self._budget.raw.pop(url, None)
            raise error from exc
        self._loaded[url] = font
        self._budget.raw.pop(url, None)
        return font
