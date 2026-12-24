"""Irreversible process lockdown for untrusted engine execution."""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ._limits import apply_limits, close_unkept_fds
from ._linux import apply_landlock, enable_no_new_privs
from ._seccomp import install_seccomp

__all__ = ["LockReport", "lock"]


@dataclass(frozen=True, slots=True)
class LockReport:
    """Summary of the restrictions applied by :func:`lock`.

    ``sufficient`` is ``True`` only when the process can no longer open
    files, use the network, or start programs (ADR 0021's minimum).
    """

    platform: str
    sufficient: bool
    no_new_privs: bool = False
    landlock_abi: int | None = None
    landlock_handled: tuple[str, ...] = ()
    landlock_missing: tuple[str, ...] = ()
    seccomp: bool = False
    seccomp_arch: str | None = None
    limits: Mapping[str, tuple[int, int]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    not_applied: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


def _validate_keep_fds(keep_fds: Iterable[int]) -> tuple[int, ...]:
    validated: list[int] = []
    for fd in keep_fds:
        if isinstance(fd, bool) or not isinstance(fd, int) or fd < 0:
            raise ValueError(f"keep_fds entries must be non-negative ints, got {fd!r}")
        validated.append(fd)
    return tuple(dict.fromkeys(validated))


def _validate_memory_limit(memory_limit: int | None) -> int | None:
    if memory_limit is None:
        return None
    if isinstance(memory_limit, bool) or not isinstance(memory_limit, int):
        raise TypeError(
            f"memory_limit must be an int or None, got {type(memory_limit).__name__}"
        )
    if memory_limit <= 0:
        raise ValueError(f"memory_limit must be positive, got {memory_limit!r}")
    return memory_limit


def lock(
    *,
    keep_fds: Iterable[int] = (),
    memory_limit: int | None = None,
) -> LockReport:
    """Restrict the calling process irreversibly.

    On Linux, closes unkept file descriptors >= 3, applies ``resource``
    limits, sets ``PR_SET_NO_NEW_PRIVS``, enforces an empty Landlock ruleset
    covering every right of the running ABI, and (in phase 2) installs a
    seccomp-BPF allow list. On other platforms, applies whatever
    ``resource`` limits are available and returns a report with
    ``sufficient=False`` and the reason in ``not_applied``.
    """
    kept = _validate_keep_fds(keep_fds)
    limit_bytes = _validate_memory_limit(memory_limit)

    limits: dict[str, tuple[int, int]] = {}
    not_applied: dict[str, str] = {}
    close_unkept_fds(kept)
    apply_limits(limit_bytes, limits, not_applied)

    platform = sys.platform
    if platform != "linux":
        not_applied["sandbox"] = f"process sandboxing is not implemented for {platform}"
        return LockReport(
            platform=platform,
            sufficient=False,
            limits=MappingProxyType(limits),
            not_applied=MappingProxyType(not_applied),
        )

    no_new_privs, nnp_err = enable_no_new_privs()
    if not no_new_privs:
        not_applied["no_new_privs"] = nnp_err or "PR_SET_NO_NEW_PRIVS failed"
        not_applied["landlock"] = "requires PR_SET_NO_NEW_PRIVS"
        not_applied["seccomp"] = "requires PR_SET_NO_NEW_PRIVS"
        return LockReport(
            platform=platform,
            sufficient=False,
            no_new_privs=False,
            landlock_missing=("landlock",),
            limits=MappingProxyType(limits),
            not_applied=MappingProxyType(not_applied),
        )

    landlock_abi, landlock_handled, landlock_missing, ll_err = apply_landlock()
    if ll_err is not None:
        not_applied["landlock"] = ll_err

    seccomp_ok, seccomp_arch, seccomp_err = install_seccomp()
    if seccomp_err is not None:
        not_applied["seccomp"] = seccomp_err

    sufficient = bool(no_new_privs and landlock_abi is not None and seccomp_ok)
    return LockReport(
        platform=platform,
        sufficient=sufficient,
        no_new_privs=True,
        landlock_abi=landlock_abi,
        landlock_handled=landlock_handled,
        landlock_missing=landlock_missing,
        seccomp=seccomp_ok,
        seccomp_arch=seccomp_arch,
        limits=MappingProxyType(limits),
        not_applied=MappingProxyType(not_applied),
    )
