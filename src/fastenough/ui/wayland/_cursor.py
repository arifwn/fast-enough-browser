"""Wayland cursors: ``wp_cursor_shape_device_v1``, Xcursor themes and fallback arrow."""

from __future__ import annotations

import mmap
import os
import struct
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ._protocol import INTERFACES
from ._shm import FORMAT_ARGB8888

if TYPE_CHECKING:
    from ._display import Display

__all__ = [
    "CURSOR_SHAPE_ALIASES",
    "CursorImage",
    "CursorManager",
    "builtin_arrow_cursor",
    "find_cursor_file",
    "parse_xcursor",
]

_XCURSOR_MAGIC = b"Xcur"
_XCURSOR_IMAGE_TYPE = 0xFFFD0002
_HEADER_STRUCT = struct.Struct("<4sIII")
_TOC_STRUCT = struct.Struct("<III")
_IMAGE_STRUCT = struct.Struct("<9I")

_SHAPE_ENUM = INTERFACES["wp_cursor_shape_device_v1"].enum("shape")

# Canonical shape names (matching wp_cursor_shape_device_v1.shape) -> Xcursor file names.
CURSOR_SHAPE_ALIASES: dict[str, tuple[str, ...]] = {
    "default": ("default", "left_ptr", "arrow"),
    "context_menu": ("context-menu", "left_ptr"),
    "help": ("help", "question_arrow"),
    "pointer": ("pointer", "hand2", "hand1", "hand"),
    "progress": ("progress", "left_ptr_watch", "half-busy"),
    "wait": ("wait", "watch"),
    "cell": ("cell", "plus"),
    "crosshair": ("crosshair", "cross"),
    "text": ("text", "xterm", "ibeam"),
    "vertical_text": ("vertical-text",),
    "alias": ("alias", "dnd-link"),
    "copy": ("copy", "dnd-copy"),
    "move": ("move", "fleur", "dnd-move"),
    "no_drop": ("no-drop", "dnd-none"),
    "not_allowed": ("not-allowed", "crossed_circle"),
    "grab": ("grab", "openhand"),
    "grabbing": ("grabbing", "closedhand"),
    "e_resize": ("e-resize", "right_side"),
    "n_resize": ("n-resize", "top_side"),
    "ne_resize": ("ne-resize", "top_right_corner"),
    "nw_resize": ("nw-resize", "top_left_corner"),
    "s_resize": ("s-resize", "bottom_side"),
    "se_resize": ("se-resize", "bottom_right_corner"),
    "sw_resize": ("sw-resize", "bottom_left_corner"),
    "w_resize": ("w-resize", "left_side"),
    "ew_resize": ("ew-resize", "sb_h_double_arrow", "h_double_arrow"),
    "ns_resize": ("ns-resize", "sb_v_double_arrow", "v_double_arrow"),
    "nesw_resize": ("nesw-resize", "fd_double_arrow", "size_bdiag"),
    "nwse_resize": ("nwse-resize", "bd_double_arrow", "size_fdiag"),
    "col_resize": ("col-resize", "sb_h_double_arrow"),
    "row_resize": ("row-resize", "sb_v_double_arrow"),
    "all_scroll": ("all-scroll", "fleur"),
    "zoom_in": ("zoom-in",),
    "zoom_out": ("zoom-out",),
}


@dataclass(frozen=True, slots=True)
class CursorImage:
    """A single cursor bitmap in premultiplied ARGB8888 (little-endian BGRA) bytes."""

    nominal_size: int
    width: int
    height: int
    hotspot_x: int
    hotspot_y: int
    delay_ms: int
    pixels_argb: bytes


def parse_xcursor(data: bytes | bytearray | memoryview) -> tuple[CursorImage, ...]:
    """Parse an Xcursor binary file into :class:`CursorImage` entries."""
    view = memoryview(data)
    if len(view) < _HEADER_STRUCT.size:
        raise ValueError("truncated Xcursor header")
    magic, header_size, _version, ntoc = _HEADER_STRUCT.unpack_from(view, 0)
    if magic != _XCURSOR_MAGIC:
        raise ValueError(f"invalid Xcursor magic {bytes(magic)!r}")
    if header_size < _HEADER_STRUCT.size or header_size + ntoc * _TOC_STRUCT.size > len(
        view
    ):
        raise ValueError("invalid Xcursor table of contents")

    images: list[CursorImage] = []
    for index in range(ntoc):
        toc_off = header_size + index * _TOC_STRUCT.size
        entry_type, subtype, pos = _TOC_STRUCT.unpack_from(view, toc_off)
        if entry_type != _XCURSOR_IMAGE_TYPE:
            continue
        if pos + _IMAGE_STRUCT.size > len(view):
            raise ValueError("truncated Xcursor image header")
        (
            chunk_size,
            chunk_type,
            _chunk_sub,
            _chunk_ver,
            width,
            height,
            xhot,
            yhot,
            delay,
        ) = _IMAGE_STRUCT.unpack_from(view, pos)
        if chunk_type != _XCURSOR_IMAGE_TYPE or chunk_size < _IMAGE_STRUCT.size:
            raise ValueError("invalid Xcursor image chunk header")
        if not (0 < width <= 0x7FFF and 0 < height <= 0x7FFF):
            raise ValueError(f"invalid Xcursor dimensions {width}x{height}")
        if xhot > width or yhot > height:
            raise ValueError(f"invalid Xcursor hotspot ({xhot}, {yhot})")
        pixel_off = pos + _IMAGE_STRUCT.size
        pixel_len = width * height * 4
        if pixel_off + pixel_len > len(view):
            raise ValueError("truncated Xcursor pixel payload")
        images.append(
            CursorImage(
                nominal_size=subtype,
                width=width,
                height=height,
                hotspot_x=xhot,
                hotspot_y=yhot,
                delay_ms=delay,
                pixels_argb=bytes(view[pixel_off : pixel_off + pixel_len]),
            )
        )
    if not images:
        raise ValueError("Xcursor file contains no images")
    return tuple(images)


def select_xcursor_size(images: Sequence[CursorImage], target_size: int) -> CursorImage:
    """Pick the first image whose nominal size is nearest to ``target_size``."""
    best = min(
        images,
        key=lambda img: (abs(img.nominal_size - target_size), img.nominal_size),
    )
    return best


def _default_search_dirs() -> list[Path]:
    env_path = os.environ.get("XCURSOR_PATH")
    if env_path:
        return [Path(p).expanduser() for p in env_path.split(":") if p]
    dirs: list[Path] = []
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        dirs.append(Path(xdg_data_home) / "icons")
    else:
        dirs.append(Path.home() / ".local/share/icons")
    dirs.append(Path.home() / ".icons")
    xdg_data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    for base in xdg_data_dirs.split(":"):
        if base:
            dirs.append(Path(base) / "icons")
    dirs.append(Path("/usr/share/pixmaps"))
    return dirs


def _read_theme_inherits(theme_dir: Path) -> list[str]:
    index = theme_dir / "index.theme"
    if not index.is_file():
        return []
    try:
        lines = index.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    in_section = False
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = line == "[Icon Theme]"
            continue
        if in_section and line.startswith("Inherits="):
            value = line.partition("=")[2]
            return [item.strip() for item in value.split(",") if item.strip()]
    return []


def find_cursor_file(
    names: Iterable[str],
    *,
    theme: str | None = None,
    search_dirs: Sequence[Path] | None = None,
) -> Path | None:
    """Locate a cursor file across Xcursor theme directories and ``Inherits``."""
    dirs = list(search_dirs) if search_dirs is not None else _default_search_dirs()
    start_theme = theme or os.environ.get("XCURSOR_THEME") or "default"
    name_list = tuple(names)
    queue: deque[str] = deque([start_theme])
    visited: set[str] = set()

    while queue and len(visited) < 32:
        current = queue.popleft()
        if current in visited:
            continue
        visited.add(current)
        inherited: list[str] = []
        for base in dirs:
            theme_dir = base / current
            if not theme_dir.is_dir():
                continue
            cursors_dir = theme_dir / "cursors"
            if cursors_dir.is_dir():
                for cname in name_list:
                    candidate = cursors_dir / cname
                    if candidate.is_file():
                        return candidate
            inherited.extend(_read_theme_inherits(theme_dir))
        for parent in inherited:
            if parent not in visited:
                queue.append(parent)
        if not queue and "default" not in visited:
            queue.append("default")
    return None


def _configured_cursor_size() -> int:
    raw = os.environ.get("XCURSOR_SIZE", "24")
    try:
        size = int(raw)
        return size if size > 0 else 24
    except ValueError:
        return 24


# 16x16 built-in fallback arrow ('.' transparent, '#' black outline, 'W' white fill).
_ARROW_PATTERN = (
    "#...............",
    "##..............",
    "#W#.............",
    "#WW#............",
    "#WWW#...........",
    "#WWWW#..........",
    "#WWWWW#.........",
    "#WWWWWW#........",
    "#WWWWWWW#.......",
    "#WWWWWWWW#......",
    "#WWWWW#####.....",
    "#WW#WW#.........",
    "#W#.#WW#........",
    "##..#WW#........",
    ".....#W#........",
    ".....##.........",
)


def builtin_arrow_cursor(scale: int = 1) -> CursorImage:
    """Return a built-in arrow :class:`CursorImage` scaled by integer ``scale``."""
    s = max(1, scale)
    src_h = len(_ARROW_PATTERN)
    src_w = len(_ARROW_PATTERN[0])
    out_w = src_w * s
    out_h = src_h * s
    buf = bytearray(out_w * out_h * 4)
    # Premultiplied ARGB8888 (little-endian B, G, R, A).
    black = b"\x00\x00\x00\xff"
    white = b"\xff\xff\xff\xff"
    for y, row in enumerate(_ARROW_PATTERN):
        for x, ch in enumerate(row):
            if ch == ".":
                continue
            px = black if ch == "#" else white
            for dy in range(s):
                row_off = ((y * s + dy) * out_w + x * s) * 4
                buf[row_off : row_off + 4 * s] = px * s
    return CursorImage(
        nominal_size=16 * s,
        width=out_w,
        height=out_h,
        hotspot_x=s // 2,
        hotspot_y=s // 2,
        delay_ms=0,
        pixels_argb=bytes(buf),
    )


class CursorManager:
    """Sets pointer cursors via ``wp_cursor_shape_device_v1`` or cursor surfaces."""

    def __init__(
        self,
        display: Display,
        pointer_oid: int,
        *,
        theme: str | None = None,
        base_size: int | None = None,
        search_dirs: Sequence[Path] | None = None,
    ) -> None:
        self._display = display
        self._conn = display.connection
        self._pointer_oid = pointer_oid
        self._theme = theme
        self._base_size = (
            base_size if base_size is not None else _configured_cursor_size()
        )
        self._search_dirs = search_dirs

        self._shape_device_oid: int | None = None
        if display.cursor_shape_manager_oid is not None:
            self._shape_device_oid = self._conn.allocate_id(
                "wp_cursor_shape_device_v1", version=display.cursor_shape_version
            )
            self._conn.send(
                display.cursor_shape_manager_oid,
                "get_pointer",
                self._shape_device_oid,
                pointer_oid,
            )

        self._cursor_surface_oid: int | None = None
        self._cursor_viewport_oid: int | None = None
        self._cursor_buffer_oid: int | None = None
        self._cache: dict[tuple[str, int], CursorImage] = {}

    @property
    def uses_shape_protocol(self) -> bool:
        return self._shape_device_oid is not None

    def set_cursor(
        self,
        serial: int,
        shape: str = "default",
        *,
        scale: float = 1.0,
    ) -> None:
        """Set the cursor for ``serial`` using ``shape`` at window ``scale``."""
        if self._shape_device_oid is not None:
            shape_val = _SHAPE_ENUM.get(shape)
            if shape_val is None:
                shape_val = _SHAPE_ENUM["default"]
            self._conn.send(self._shape_device_oid, "set_shape", serial, shape_val)
            return

        eff_scale = max(1.0, scale)
        target_px = max(1, round(self._base_size * eff_scale))
        image = self._load_cursor_image(shape, target_px, eff_scale)
        self._commit_cursor_surface(serial, image, eff_scale)

    def _load_cursor_image(
        self, shape: str, target_px: int, scale: float
    ) -> CursorImage:
        key = (shape, target_px)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        names = CURSOR_SHAPE_ALIASES.get(shape, (shape,))
        path = find_cursor_file(names, theme=self._theme, search_dirs=self._search_dirs)
        if path is None and shape != "default":
            path = find_cursor_file(
                CURSOR_SHAPE_ALIASES["default"],
                theme=self._theme,
                search_dirs=self._search_dirs,
            )
        image: CursorImage | None = None
        if path is not None:
            try:
                images = parse_xcursor(path.read_bytes())
                image = select_xcursor_size(images, target_px)
            except (OSError, ValueError):
                image = None
        if image is None:
            image = builtin_arrow_cursor(max(1, round(scale)))
        self._cache[key] = image
        return image

    def _commit_cursor_surface(
        self, serial: int, image: CursorImage, scale: float
    ) -> None:
        if self._cursor_surface_oid is None:
            self._cursor_surface_oid = self._conn.allocate_id(
                "wl_surface", version=self._display.compositor_version
            )
            self._conn.send(
                self._display.compositor_oid,
                "create_surface",
                self._cursor_surface_oid,
            )
            if self._display.viewporter_oid is not None:
                self._cursor_viewport_oid = self._conn.allocate_id(
                    "wp_viewport", version=1
                )
                self._conn.send(
                    self._display.viewporter_oid,
                    "get_viewport",
                    self._cursor_viewport_oid,
                    self._cursor_surface_oid,
                )

        if self._cursor_buffer_oid is not None:
            self._conn.send(self._cursor_buffer_oid, "destroy")
            self._cursor_buffer_oid = None

        size = len(image.pixels_argb)
        stride = image.width * 4
        fd = os.memfd_create("fastenough-wl-cursor")
        try:
            os.ftruncate(fd, size)
            with mmap.mmap(
                fd,
                size,
                flags=mmap.MAP_SHARED,
                prot=mmap.PROT_READ | mmap.PROT_WRITE,
            ) as mm:
                mm[:size] = image.pixels_argb
            pool_oid = self._conn.allocate_id("wl_shm_pool", version=1)
            self._conn.send(self._display.shm_oid, "create_pool", pool_oid, fd, size)
        finally:
            os.close(fd)

        buf_oid = self._conn.allocate_id("wl_buffer", version=1)
        self._conn.send(
            pool_oid,
            "create_buffer",
            buf_oid,
            0,
            image.width,
            image.height,
            stride,
            FORMAT_ARGB8888,
        )
        self._conn.send(pool_oid, "destroy")
        self._cursor_buffer_oid = buf_oid

        if self._cursor_viewport_oid is not None:
            logical_w = max(1, round(image.width / scale))
            logical_h = max(1, round(image.height / scale))
            hot_x = round(image.hotspot_x / scale)
            hot_y = round(image.hotspot_y / scale)
            if self._display.compositor_version >= 3:
                self._conn.send(self._cursor_surface_oid, "set_buffer_scale", 1)
            self._conn.send(
                self._cursor_viewport_oid, "set_destination", logical_w, logical_h
            )
        else:
            int_scale = max(1, round(scale))
            hot_x = round(image.hotspot_x / int_scale)
            hot_y = round(image.hotspot_y / int_scale)
            if self._display.compositor_version >= 3:
                self._conn.send(self._cursor_surface_oid, "set_buffer_scale", int_scale)

        self._conn.send(self._cursor_surface_oid, "attach", buf_oid, 0, 0)
        if self._display.compositor_version >= 4:
            self._conn.send(
                self._cursor_surface_oid,
                "damage_buffer",
                0,
                0,
                image.width,
                image.height,
            )
        else:
            self._conn.send(
                self._cursor_surface_oid, "damage", 0, 0, image.width, image.height
            )
        self._conn.send(self._cursor_surface_oid, "commit")
        self._conn.send(
            self._pointer_oid,
            "set_cursor",
            serial,
            self._cursor_surface_oid,
            hot_x,
            hot_y,
        )

    def close(self) -> None:
        if self._conn.closed:
            return
        if self._shape_device_oid is not None:
            self._conn.send(self._shape_device_oid, "destroy")
            self._shape_device_oid = None
        if self._cursor_buffer_oid is not None:
            self._conn.send(self._cursor_buffer_oid, "destroy")
            self._cursor_buffer_oid = None
        if self._cursor_viewport_oid is not None:
            self._conn.send(self._cursor_viewport_oid, "destroy")
            self._cursor_viewport_oid = None
        if self._cursor_surface_oid is not None:
            self._conn.send(self._cursor_surface_oid, "destroy")
            self._cursor_surface_oid = None
