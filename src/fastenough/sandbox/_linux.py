"""Linux process lockdown primitives: ``no_new_privs`` and Landlock."""

from __future__ import annotations

import ctypes
import errno
import os
import struct
from dataclasses import dataclass

__all__ = [
    "LandlockSpec",
    "apply_landlock",
    "enable_no_new_privs",
    "landlock_ruleset_spec",
]

# Syscall numbers from arch/x86/entry/syscalls/syscall_64.tbl and
# include/uapi/asm-generic/unistd.h (identical on x86-64 and ARM64).
_SYS_LANDLOCK_CREATE_RULESET = 444
_SYS_LANDLOCK_RESTRICT_SELF = 446

# From <linux/prctl.h>
_PR_SET_NO_NEW_PRIVS = 38

# From <linux/landlock.h>
_LANDLOCK_CREATE_RULESET_VERSION = 1 << 0

# (constant_name, bit_mask, minimum_abi, category)
_FS_RIGHTS: tuple[tuple[str, int, int], ...] = (
    ("execute", 1 << 0, 1),
    ("write_file", 1 << 1, 1),
    ("read_file", 1 << 2, 1),
    ("read_dir", 1 << 3, 1),
    ("remove_dir", 1 << 4, 1),
    ("remove_file", 1 << 5, 1),
    ("make_char", 1 << 6, 1),
    ("make_dir", 1 << 7, 1),
    ("make_reg", 1 << 8, 1),
    ("make_sock", 1 << 9, 1),
    ("make_fifo", 1 << 10, 1),
    ("make_block", 1 << 11, 1),
    ("make_sym", 1 << 12, 1),
    ("refer", 1 << 13, 2),
    ("truncate", 1 << 14, 3),
    ("ioctl_dev", 1 << 15, 5),
    ("resolve_unix", 1 << 16, 9),
)

_NET_RIGHTS: tuple[tuple[str, int, int], ...] = (
    ("bind_tcp", 1 << 0, 4),
    ("connect_tcp", 1 << 1, 4),
    ("bind_udp", 1 << 2, 10),
    ("connect_send_udp", 1 << 3, 10),
)

_SCOPE_RIGHTS: tuple[tuple[str, int, int], ...] = (
    ("abstract_unix_socket", 1 << 0, 6),
    ("signal", 1 << 1, 6),
)


@dataclass(frozen=True, slots=True)
class LandlockSpec:
    """Ruleset attribute masks and human-readable coverage for an ABI."""

    abi: int
    handled_fs: int
    handled_net: int
    scoped: int
    attr_bytes: bytes
    handled: tuple[str, ...]
    missing: tuple[str, ...]


def _libc() -> ctypes.CDLL:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.restype = ctypes.c_int
    libc.syscall.restype = ctypes.c_long
    return libc


def enable_no_new_privs() -> tuple[bool, str | None]:
    """Set ``PR_SET_NO_NEW_PRIVS`` on the calling thread."""
    libc = _libc()
    ctypes.set_errno(0)
    rc = libc.prctl(
        ctypes.c_int(_PR_SET_NO_NEW_PRIVS),
        ctypes.c_ulong(1),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
    )
    if rc != 0:
        err = ctypes.get_errno()
        return False, os.strerror(err) if err else "prctl(PR_SET_NO_NEW_PRIVS) failed"
    return True, None


def _collect_rights(
    abi: int, table: tuple[tuple[str, int, int], ...]
) -> tuple[int, list[str], list[str]]:
    mask = 0
    handled: list[str] = []
    missing: list[str] = []
    for name, bit, min_abi in table:
        if abi >= min_abi:
            mask |= bit
            handled.append(name)
        else:
            missing.append(name)
    return mask, handled, missing


def landlock_ruleset_spec(abi: int) -> LandlockSpec:
    """Build the ``landlock_ruleset_attr`` payload for ``abi``."""
    if abi < 1:
        raise ValueError(f"Landlock ABI must be >= 1, got {abi!r}")

    handled_fs, fs_ok, fs_miss = _collect_rights(abi, _FS_RIGHTS)
    handled_net, net_ok, net_miss = _collect_rights(abi, _NET_RIGHTS)
    scoped, scope_ok, scope_miss = _collect_rights(abi, _SCOPE_RIGHTS)

    if abi >= 6:
        attr_bytes = struct.pack("=QQQ", handled_fs, handled_net, scoped)
    elif abi >= 4:
        attr_bytes = struct.pack("=QQ", handled_fs, handled_net)
    else:
        attr_bytes = struct.pack("=Q", handled_fs)

    return LandlockSpec(
        abi=abi,
        handled_fs=handled_fs,
        handled_net=handled_net,
        scoped=scoped,
        attr_bytes=attr_bytes,
        handled=tuple(fs_ok + net_ok + scope_ok),
        missing=tuple(fs_miss + net_miss + scope_miss),
    )


def _landlock_abi(libc: ctypes.CDLL) -> tuple[int | None, str | None]:
    ctypes.set_errno(0)
    abi = int(
        libc.syscall(
            ctypes.c_long(_SYS_LANDLOCK_CREATE_RULESET),
            ctypes.c_void_p(0),
            ctypes.c_size_t(0),
            ctypes.c_uint32(_LANDLOCK_CREATE_RULESET_VERSION),
        )
    )
    if abi < 0:
        err = ctypes.get_errno()
        if err == errno.ENOSYS:
            return None, "Landlock syscall not supported by kernel (ENOSYS)"
        if err == errno.EOPNOTSUPP:
            return None, "Landlock disabled in kernel (EOPNOTSUPP)"
        return None, os.strerror(err) if err else "landlock_create_ruleset failed"
    return abi, None


def apply_landlock() -> tuple[int | None, tuple[str, ...], tuple[str, ...], str | None]:
    """Create and enforce an empty Landlock ruleset covering every ABI right."""
    libc = _libc()
    abi, err_msg = _landlock_abi(libc)
    if abi is None:
        return None, (), ("landlock",), err_msg

    spec = landlock_ruleset_spec(abi)
    buf = ctypes.create_string_buffer(spec.attr_bytes)
    ctypes.set_errno(0)
    ruleset_fd = int(
        libc.syscall(
            ctypes.c_long(_SYS_LANDLOCK_CREATE_RULESET),
            ctypes.c_void_p(ctypes.addressof(buf)),
            ctypes.c_size_t(len(spec.attr_bytes)),
            ctypes.c_uint32(0),
        )
    )
    if ruleset_fd < 0:
        err = ctypes.get_errno()
        reason = os.strerror(err) if err else "landlock_create_ruleset failed"
        return None, (), ("landlock",), reason

    try:
        ctypes.set_errno(0)
        rc = int(
            libc.syscall(
                ctypes.c_long(_SYS_LANDLOCK_RESTRICT_SELF),
                ctypes.c_int(ruleset_fd),
                ctypes.c_uint32(0),
            )
        )
        if rc != 0:
            err = ctypes.get_errno()
            reason = os.strerror(err) if err else "landlock_restrict_self failed"
            return None, (), ("landlock",), reason
    finally:
        os.close(ruleset_fd)

    return spec.abi, spec.handled, spec.missing, None
