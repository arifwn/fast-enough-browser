"""Resource limits and file descriptor cleanup for locked processes."""

from __future__ import annotations

import os
from collections.abc import Iterable

__all__ = ["apply_limits", "close_unkept_fds"]

_FALLBACK_MAX_FD = 65536


def close_unkept_fds(keep_fds: Iterable[int]) -> None:
    """Close open file descriptors >= 3 that are not in ``keep_fds``."""
    keep = {0, 1, 2}
    keep.update(keep_fds)
    try:
        entries = os.listdir("/proc/self/fd")
    except OSError:
        max_fd = _FALLBACK_MAX_FD
        try:
            import resource

            soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
            if soft != resource.RLIM_INFINITY and soft > 0:
                max_fd = min(int(soft), 1_048_576)
        except (ImportError, OSError, ValueError):
            pass
        sorted_keep = sorted(fd for fd in keep if 3 <= fd < max_fd)
        cursor = 3
        for fd in sorted_keep:
            if cursor < fd:
                os.closerange(cursor, fd)
            cursor = fd + 1
        if cursor < max_fd:
            os.closerange(cursor, max_fd)
        return

    for name in entries:
        try:
            fd = int(name)
        except ValueError:
            continue
        if fd >= 3 and fd not in keep:
            try:
                os.close(fd)
            except OSError:
                pass


def _lower_limit(
    resource_mod: object,
    name: str,
    target: int,
    limits: dict[str, tuple[int, int]],
    not_applied: dict[str, str],
) -> None:
    rlimit = getattr(resource_mod, name, None)
    if rlimit is None:
        not_applied[name] = f"{name} unavailable on this platform"
        return
    try:
        soft, hard = resource_mod.getrlimit(rlimit)  # type: ignore[attr-defined]
        bounded = target
        rlim_inf = resource_mod.RLIM_INFINITY  # type: ignore[attr-defined]
        if hard != rlim_inf:
            bounded = min(bounded, hard)
        if soft != rlim_inf:
            bounded = min(bounded, soft)
        resource_mod.setrlimit(rlimit, (bounded, bounded))  # type: ignore[attr-defined]
        limits[name] = (bounded, bounded)
    except (OSError, ValueError) as exc:
        not_applied[name] = str(exc)


def apply_limits(
    memory_limit: int | None,
    limits: dict[str, tuple[int, int]],
    not_applied: dict[str, str],
) -> None:
    """Apply POSIX ``resource`` limits to the current process."""
    try:
        import resource
    except ImportError as exc:
        not_applied["limits"] = f"resource module unavailable: {exc}"
        return

    if memory_limit is not None:
        _lower_limit(resource, "RLIMIT_AS", memory_limit, limits, not_applied)
    _lower_limit(resource, "RLIMIT_CORE", 0, limits, not_applied)
    _lower_limit(resource, "RLIMIT_FSIZE", 0, limits, not_applied)
    _lower_limit(resource, "RLIMIT_NPROC", 0, limits, not_applied)
