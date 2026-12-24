"""Classic BPF seccomp allow list for x86-64 and ARM64 Linux."""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import struct
from dataclasses import dataclass

__all__ = [
    "AUDIT_ARCH_AARCH64",
    "AUDIT_ARCH_X86_64",
    "CLONE_THREAD",
    "PROT_EXEC",
    "X32_SYSCALL_BIT",
    "build_seccomp_program",
    "decode_seccomp_program",
    "detect_seccomp_arch",
    "install_seccomp",
    "syscall_table",
]

# <linux/audit.h> and <elf.h>: (EM_* | __AUDIT_ARCH_64BIT | __AUDIT_ARCH_LE)
AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7

# <asm/unistd.h>
X32_SYSCALL_BIT = 0x40000000

# <asm-generic/mman-common.h>
PROT_EXEC = 0x4

# <linux/sched.h>
CLONE_NEWTIME = 0x00000080
CLONE_PTRACE = 0x00002000
CLONE_VFORK = 0x00004000
CLONE_PARENT = 0x00008000
CLONE_THREAD = 0x00010000
CLONE_NEWNS = 0x00020000
CLONE_UNTRACED = 0x00800000
CLONE_NEWCGROUP = 0x02000000
CLONE_NEWUTS = 0x04000000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
CLONE_NEWNET = 0x40000000

_CLONE_FORBIDDEN_FLAGS = (
    CLONE_NEWTIME
    | CLONE_PTRACE
    | CLONE_VFORK
    | CLONE_PARENT
    | CLONE_NEWNS
    | CLONE_UNTRACED
    | CLONE_NEWCGROUP
    | CLONE_NEWUTS
    | CLONE_NEWIPC
    | CLONE_NEWUSER
    | CLONE_NEWPID
    | CLONE_NEWNET
)

# <linux/prctl.h> and <linux/seccomp.h>
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2

_SECCOMP_RET_KILL_PROCESS = 0x80000000
_SECCOMP_RET_ERRNO = 0x00050000
_SECCOMP_RET_ALLOW = 0x7FFF0000

# Offsets inside struct seccomp_data (<linux/seccomp.h>, little-endian 64-bit)
_OFF_NR = 0
_OFF_ARCH = 4
_OFF_ARG0_LO = 16
_OFF_ARG1_LO = 24
_OFF_ARG2_LO = 32

# <asm-generic/fcntl.h> and <linux/fcntl.h>
_ALLOWED_FCNTL_CMDS: tuple[int, ...] = (
    1,  # F_GETFD
    2,  # F_SETFD
    3,  # F_GETFL
    4,  # F_SETFL
    1030,  # F_DUPFD_CLOEXEC
)

# <linux/bpf_common.h>
_BPF_LD_W_ABS = 0x20
_BPF_JMP_JA = 0x05
_BPF_JMP_JEQ_K = 0x15
_BPF_JMP_JSET_K = 0x45
_BPF_RET_K = 0x06

_SOCK_FILTER_STRUCT = struct.Struct("=HBBI")

# System call numbers from Linux arch/x86/entry/syscalls/syscall_64.tbl
# (verified against <asm/unistd_64.h>).
_X86_64_SYSCALLS: dict[str, int] = {
    "read": 0,
    "write": 1,
    "close": 3,
    "fstat": 5,
    "poll": 7,
    "lseek": 8,
    "mmap": 9,
    "mprotect": 10,
    "munmap": 11,
    "brk": 12,
    "rt_sigaction": 13,
    "rt_sigprocmask": 14,
    "rt_sigreturn": 15,
    "pread64": 17,
    "pwrite64": 18,
    "readv": 19,
    "writev": 20,
    "sched_yield": 24,
    "mremap": 25,
    "madvise": 28,
    "nanosleep": 35,
    "getpid": 39,
    "clone": 56,
    "exit": 60,
    "fcntl": 72,
    "ftruncate": 77,
    "gettimeofday": 96,
    "rt_sigpending": 127,
    "rt_sigtimedwait": 128,
    "rt_sigsuspend": 130,
    "sigaltstack": 131,
    "gettid": 186,
    "futex": 202,
    "sched_getaffinity": 204,
    "epoll_create": 213,
    "restart_syscall": 219,
    "clock_gettime": 228,
    "clock_getres": 229,
    "clock_nanosleep": 230,
    "exit_group": 231,
    "epoll_wait": 232,
    "epoll_ctl": 233,
    "ppoll": 271,
    "set_robust_list": 273,
    "get_robust_list": 274,
    "epoll_pwait": 281,
    "epoll_create1": 291,
    "getrandom": 318,
    "memfd_create": 319,
    "rseq": 334,
    "clone3": 435,
    "epoll_pwait2": 441,
}

# System call numbers from Linux include/uapi/asm-generic/unistd.h
# (used by ARM64 / aarch64).
_AARCH64_SYSCALLS: dict[str, int] = {
    "epoll_create1": 20,
    "epoll_ctl": 21,
    "epoll_pwait": 22,
    "fcntl": 25,
    "ftruncate": 46,
    "close": 57,
    "lseek": 62,
    "read": 63,
    "write": 64,
    "readv": 65,
    "writev": 66,
    "pread64": 67,
    "pwrite64": 68,
    "ppoll": 73,
    "fstat": 80,
    "exit": 93,
    "exit_group": 94,
    "futex": 98,
    "set_robust_list": 99,
    "get_robust_list": 100,
    "nanosleep": 101,
    "clock_gettime": 113,
    "clock_getres": 114,
    "clock_nanosleep": 115,
    "sched_getaffinity": 123,
    "sched_yield": 124,
    "restart_syscall": 128,
    "sigaltstack": 132,
    "rt_sigsuspend": 133,
    "rt_sigaction": 134,
    "rt_sigprocmask": 135,
    "rt_sigpending": 136,
    "rt_sigtimedwait": 137,
    "rt_sigreturn": 139,
    "gettimeofday": 169,
    "getpid": 172,
    "gettid": 178,
    "brk": 214,
    "munmap": 215,
    "mremap": 216,
    "clone": 220,
    "mmap": 222,
    "mprotect": 226,
    "madvise": 233,
    "getrandom": 278,
    "memfd_create": 279,
    "rseq": 293,
    "clone3": 435,
    "epoll_pwait2": 441,
}

# Syscalls allowed unconditionally once warmed (measured with strace -f -c,
# plus kept-fd I/O, shared-memory pixel handoff, clocks, signals, and epoll).
_UNCONDITIONAL_SYSCALLS: tuple[str, ...] = (
    "read",
    "write",
    "close",
    "fstat",
    "lseek",
    "pread64",
    "pwrite64",
    "readv",
    "writev",
    "ftruncate",
    "memfd_create",
    "munmap",
    "brk",
    "mremap",
    "madvise",
    "poll",
    "ppoll",
    "epoll_create",
    "epoll_create1",
    "epoll_ctl",
    "epoll_wait",
    "epoll_pwait",
    "epoll_pwait2",
    "sched_yield",
    "sched_getaffinity",
    "getpid",
    "gettid",
    "futex",
    "set_robust_list",
    "get_robust_list",
    "rseq",
    "gettimeofday",
    "nanosleep",
    "clock_gettime",
    "clock_getres",
    "clock_nanosleep",
    "getrandom",
    "rt_sigaction",
    "rt_sigprocmask",
    "rt_sigreturn",
    "rt_sigpending",
    "rt_sigtimedwait",
    "rt_sigsuspend",
    "sigaltstack",
    "restart_syscall",
    "exit",
    "exit_group",
)

_ARCH_TABLES: dict[str, tuple[int, dict[str, int], bool]] = {
    "x86_64": (AUDIT_ARCH_X86_64, _X86_64_SYSCALLS, True),
    "aarch64": (AUDIT_ARCH_AARCH64, _AARCH64_SYSCALLS, False),
}


@dataclass(frozen=True, slots=True)
class _Insn:
    code: int
    k: int | str = 0
    jt: int | str = 0
    jf: int | str = 0


class _SockFprog(ctypes.Structure):
    _fields_ = [
        ("len", ctypes.c_ushort),
        ("filter", ctypes.c_void_p),
    ]


def detect_seccomp_arch(machine: str | None = None) -> str | None:
    """Normalize ``platform.machine()`` to ``'x86_64'``, ``'aarch64'``, or ``None``."""
    raw = (platform.machine() if machine is None else machine).lower()
    if raw in ("x86_64", "amd64"):
        return "x86_64"
    if raw in ("aarch64", "arm64"):
        return "aarch64"
    return None


def syscall_table(arch: str) -> dict[str, int]:
    """Return a copy of the syscall number table for ``arch``."""
    entry = _ARCH_TABLES.get(arch)
    if entry is None:
        raise ValueError(f"unsupported architecture: {arch!r}")
    return dict(entry[1])


def _assemble(items: list[_Insn | str]) -> bytes:
    """Resolve forward string labels into 8-byte ``sock_filter`` instructions."""
    labels: dict[str, int] = {}
    insns: list[_Insn] = []
    for item in items:
        if isinstance(item, str):
            labels[item] = len(insns)
        else:
            insns.append(item)

    def resolve_jump(pc: int, target: int | str, *, max_offset: int) -> int:
        if isinstance(target, int):
            return target
        delta = labels[target] - (pc + 1)
        if not 0 <= delta <= max_offset:
            raise ValueError(f"BPF jump out of range: {delta} for {target!r}")
        return delta

    packed = bytearray()
    for pc, insn in enumerate(insns):
        jt = resolve_jump(pc, insn.jt, max_offset=255)
        jf = resolve_jump(pc, insn.jf, max_offset=255)
        k = (
            resolve_jump(pc, insn.k, max_offset=0xFFFFFFFF)
            if insn.code == _BPF_JMP_JA and isinstance(insn.k, str)
            else int(insn.k)
        )
        packed += _SOCK_FILTER_STRUCT.pack(insn.code, jt, jf, k)
    return bytes(packed)


def build_seccomp_program(arch: str) -> bytes:
    """Build the packed classic BPF allow-list program for ``arch``."""
    entry = _ARCH_TABLES.get(arch)
    if entry is None:
        raise ValueError(f"unsupported seccomp architecture: {arch!r}")
    audit_arch, table, reject_x32 = entry

    items: list[_Insn | str] = [
        _Insn(_BPF_LD_W_ABS, _OFF_ARCH),
        _Insn(_BPF_JMP_JEQ_K, audit_arch, jt=1, jf=0),
        _Insn(_BPF_RET_K, _SECCOMP_RET_KILL_PROCESS),
        _Insn(_BPF_LD_W_ABS, _OFF_NR),
    ]
    if reject_x32:
        items.append(_Insn(_BPF_JMP_JSET_K, X32_SYSCALL_BIT, jt="ret_eperm", jf=0))

    items.extend(
        [
            _Insn(_BPF_JMP_JEQ_K, table["clone3"], jt="ret_enosys", jf=0),
            _Insn(_BPF_JMP_JEQ_K, table["clone"], jt="check_clone", jf=0),
            _Insn(_BPF_JMP_JEQ_K, table["fcntl"], jt="check_fcntl", jf=0),
            _Insn(_BPF_JMP_JEQ_K, table["mmap"], jt="check_prot", jf=0),
            _Insn(_BPF_JMP_JEQ_K, table["mprotect"], jt="check_prot", jf=0),
        ]
    )

    for name in _UNCONDITIONAL_SYSCALLS:
        nr = table.get(name)
        if nr is not None:
            items.append(_Insn(_BPF_JMP_JEQ_K, nr, jt="ret_allow", jf=0))

    items.extend(
        [
            _Insn(_BPF_JMP_JA, k="ret_eperm"),
            "check_clone",
            _Insn(_BPF_LD_W_ABS, _OFF_ARG0_LO),
            _Insn(_BPF_JMP_JSET_K, CLONE_THREAD, jt=0, jf="ret_eperm"),
            _Insn(
                _BPF_JMP_JSET_K, _CLONE_FORBIDDEN_FLAGS, jt="ret_eperm", jf="ret_allow"
            ),
            "check_fcntl",
            _Insn(_BPF_LD_W_ABS, _OFF_ARG1_LO),
            *(
                _Insn(_BPF_JMP_JEQ_K, cmd, jt="ret_allow", jf=0)
                for cmd in _ALLOWED_FCNTL_CMDS
            ),
            _Insn(_BPF_JMP_JA, k="ret_eperm"),
            "check_prot",
            _Insn(_BPF_LD_W_ABS, _OFF_ARG2_LO),
            _Insn(_BPF_JMP_JSET_K, PROT_EXEC, jt="ret_eperm", jf="ret_allow"),
            "ret_eperm",
            _Insn(_BPF_RET_K, _SECCOMP_RET_ERRNO | errno.EPERM),
            "ret_enosys",
            _Insn(_BPF_RET_K, _SECCOMP_RET_ERRNO | errno.ENOSYS),
            "ret_allow",
            _Insn(_BPF_RET_K, _SECCOMP_RET_ALLOW),
        ]
    )
    return _assemble(items)


def decode_seccomp_program(program: bytes) -> list[tuple[int, int, int, int]]:
    """Unpack a classic BPF program into ``(code, jt, jf, k)`` tuples."""
    if len(program) % _SOCK_FILTER_STRUCT.size != 0:
        raise ValueError("BPF byte length must be a multiple of 8")
    return list(_SOCK_FILTER_STRUCT.iter_unpack(program))


def install_seccomp() -> tuple[bool, str | None, str | None]:
    """Install the seccomp-BPF allow list on the calling thread.

    Assumes ``PR_SET_NO_NEW_PRIVS`` is already set.
    """
    arch = detect_seccomp_arch()
    if arch is None:
        return (
            False,
            None,
            f"unsupported architecture for seccomp allow list: {platform.machine()}",
        )

    program = build_seccomp_program(arch)
    count = len(program) // _SOCK_FILTER_STRUCT.size
    buf = ctypes.create_string_buffer(program)
    fprog = _SockFprog(len=count, filter=ctypes.addressof(buf))

    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.restype = ctypes.c_int
    ctypes.set_errno(0)
    rc = libc.prctl(
        ctypes.c_int(_PR_SET_SECCOMP),
        ctypes.c_ulong(_SECCOMP_MODE_FILTER),
        ctypes.byref(fprog),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
    )
    if rc != 0:
        err = ctypes.get_errno()
        return (
            False,
            None,
            os.strerror(err) if err else "prctl(PR_SET_SECCOMP) failed",
        )
    return True, arch, None
