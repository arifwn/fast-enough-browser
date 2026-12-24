"""Shared-memory buffer pools and fast pixel conversion for Wayland."""

from __future__ import annotations

import mmap
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._protocol import INTERFACES

if TYPE_CHECKING:
    from ._connection import Connection

__all__ = [
    "FORMAT_ABGR8888",
    "FORMAT_ARGB8888",
    "FORMAT_XRGB8888",
    "BufferChain",
    "ShmBuffer",
    "rgba_to_argb8888",
]

FORMAT_ARGB8888: int = INTERFACES["wl_shm"].enum("format")["argb8888"]
FORMAT_XRGB8888: int = INTERFACES["wl_shm"].enum("format")["xrgb8888"]
FORMAT_ABGR8888: int = INTERFACES["wl_shm"].enum("format")["abgr8888"]


def rgba_to_argb8888(
    rgba: bytes | bytearray | memoryview,
    dst: bytearray,
) -> bytearray:
    """Convert straight/premultiplied RGBA bytes into little-endian ARGB8888 (BGRA).

    ``dst`` must already be sized to ``len(rgba)`` bytes; returns ``dst``.
    """
    dst[:] = rgba
    blue = dst[2::4]
    dst[2::4] = dst[0::4]
    dst[0::4] = blue
    return dst


@dataclass(slots=True)
class ShmBuffer:
    """One ``wl_buffer`` backed by a slice of a ``wl_shm_pool``."""

    oid: int
    width: int
    height: int
    stride: int
    offset: int
    size: int
    shm_format: int
    busy: bool = False
    retired: bool = False


class _PoolMemory:
    """Owned ``memfd`` + ``mmap`` + ``wl_shm_pool`` shared by two buffer slots."""

    def __init__(
        self,
        conn: Connection,
        shm_oid: int,
        total_size: int,
    ) -> None:
        self.conn = conn
        self.size = total_size
        self.fd = os.memfd_create("fastenough-wl-shm")
        try:
            os.ftruncate(self.fd, total_size)
            self.mm = mmap.mmap(
                self.fd,
                total_size,
                flags=mmap.MAP_SHARED,
                prot=mmap.PROT_READ | mmap.PROT_WRITE,
            )
        except Exception:
            os.close(self.fd)
            raise
        self.pool_oid = conn.allocate_id("wl_shm_pool", version=1)
        conn.send(shm_oid, "create_pool", self.pool_oid, self.fd, total_size)
        os.close(self.fd)
        self.fd = -1
        self.pool_destroyed = False
        self.live_buffers = 0

    def destroy_pool(self) -> None:
        if not self.pool_destroyed and not self.conn.closed:
            self.pool_destroyed = True
            self.conn.send(self.pool_oid, "destroy")

    def close_storage(self) -> None:
        self.destroy_pool()
        if self.mm is not None:
            self.mm.close()
            self.mm = None  # type: ignore[assignment]
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


class BufferChain:
    """Double-buffered ``wl_shm`` swap chain that respects ``wl_buffer.release``."""

    def __init__(
        self,
        conn: Connection,
        shm_oid: int,
        shm_format: int,
    ) -> None:
        self._conn = conn
        self._shm_oid = shm_oid
        self._shm_format = shm_format
        self._pool: _PoolMemory | None = None
        self._slots: list[ShmBuffer] = []
        self._retired: dict[int, tuple[ShmBuffer, _PoolMemory]] = {}
        self._scratch = bytearray()

    @property
    def shm_format(self) -> int:
        return self._shm_format

    def _ensure_pool(self, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid buffer size {width}x{height}")
        if (
            self._pool is not None
            and len(self._slots) == 2
            and self._slots[0].width == width
            and self._slots[0].height == height
        ):
            return

        # Retire existing slots; busy buffers stay alive until wl_buffer.release.
        old_pool = self._pool
        for buf in self._slots:
            self._retire_buffer(buf, old_pool)
        self._slots.clear()
        if old_pool is not None:
            old_pool.destroy_pool()
            if old_pool.live_buffers == 0:
                old_pool.close_storage()

        stride = width * 4
        slot_size = stride * height
        total_size = slot_size * 2
        pool = _PoolMemory(self._conn, self._shm_oid, total_size)
        self._pool = pool

        for index in range(2):
            offset = index * slot_size
            buf_oid = self._conn.allocate_id("wl_buffer", version=1)
            buf = ShmBuffer(
                oid=buf_oid,
                width=width,
                height=height,
                stride=stride,
                offset=offset,
                size=slot_size,
                shm_format=self._shm_format,
            )
            pool.live_buffers += 1
            self._conn.set_handler(
                buf_oid,
                lambda event, _args, b=buf, p=pool: self._on_buffer_event(event, b, p),
            )
            self._conn.send(
                pool.pool_oid,
                "create_buffer",
                buf_oid,
                offset,
                width,
                height,
                stride,
                self._shm_format,
            )
            self._slots.append(buf)

    def _retire_buffer(self, buf: ShmBuffer, pool: _PoolMemory | None) -> None:
        if pool is None:
            return
        buf.retired = True
        if buf.busy:
            self._retired[buf.oid] = (buf, pool)
        else:
            if not self._conn.closed:
                self._conn.send(buf.oid, "destroy")
            pool.live_buffers -= 1

    def _on_buffer_event(self, event: str, buf: ShmBuffer, pool: _PoolMemory) -> None:
        if event != "release":
            return
        buf.busy = False
        if buf.retired:
            self._retired.pop(buf.oid, None)
            if not self._conn.closed:
                self._conn.send(buf.oid, "destroy")
            pool.live_buffers -= 1
            if pool.live_buffers == 0 and pool is not self._pool:
                pool.close_storage()

    def has_free_buffer(self, width: int, height: int) -> bool:
        """Whether a buffer of ``width`` x ``height`` is free right now."""
        if (
            self._pool is None
            or len(self._slots) != 2
            or self._slots[0].width != width
            or self._slots[0].height != height
        ):
            return True
        return any(not buf.busy for buf in self._slots)

    def acquire(self, width: int, height: int) -> ShmBuffer | None:
        """Return an idle ``ShmBuffer`` for ``width`` x ``height``, or ``None``."""
        self._ensure_pool(width, height)
        for buf in self._slots:
            if not buf.busy:
                return buf
        return None

    def write_rgba(
        self,
        buf: ShmBuffer,
        rgba: bytes | bytearray | memoryview,
    ) -> None:
        """Write ``rgba`` pixels into ``buf`` in the negotiated Wayland SHM format."""
        if self._pool is None or self._pool.mm is None:
            raise RuntimeError("buffer pool is closed")
        if buf.busy:
            raise RuntimeError("cannot write to a busy buffer before release")
        expected = buf.size
        if len(rgba) != expected:
            raise ValueError(f"expected {expected} RGBA bytes, got {len(rgba)}")

        start = buf.offset
        end = start + expected
        if self._shm_format == FORMAT_ABGR8888:
            self._pool.mm[start:end] = rgba
        else:
            if len(self._scratch) != expected:
                self._scratch = bytearray(expected)
            rgba_to_argb8888(rgba, self._scratch)
            self._pool.mm[start:end] = self._scratch

    def mark_busy(self, buf: ShmBuffer) -> None:
        buf.busy = True

    def close(self) -> None:
        """Destroy buffers and close all shared memory mappings and fds."""
        for buf_oid, (_buf, pool) in list(self._retired.items()):
            if not self._conn.closed:
                self._conn.send(buf_oid, "destroy")
            pool.live_buffers -= 1
            if pool.live_buffers == 0:
                pool.close_storage()
        self._retired.clear()

        if self._pool is not None:
            for buf in self._slots:
                if not self._conn.closed:
                    self._conn.send(buf.oid, "destroy")
                self._pool.live_buffers -= 1
            self._slots.clear()
            self._pool.close_storage()
            self._pool = None
        self._scratch.clear()
