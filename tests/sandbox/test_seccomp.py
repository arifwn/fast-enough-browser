"""Tests for the seccomp-BPF allow list (x86-64 and ARM64)."""

from __future__ import annotations

import errno
import json
import os
import socket
import struct
import subprocess
import sys

import pytest

from fastenough.sandbox._seccomp import (
    AUDIT_ARCH_AARCH64,
    AUDIT_ARCH_X86_64,
    CLONE_THREAD,
    PROT_EXEC,
    X32_SYSCALL_BIT,
    build_seccomp_program,
    decode_seccomp_program,
    syscall_table,
)

_SECCOMP_RET_KILL_PROCESS = 0x80000000
_SECCOMP_RET_ERRNO = 0x00050000
_SECCOMP_RET_ALLOW = 0x7FFF0000


def _clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in ("PATH", "LANG", "LC_ALL")
    }


def _run_child(
    code: str, *, pass_fds: tuple[int, ...] = ()
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=_clean_env(),
        close_fds=True,
        pass_fds=pass_fds,
        check=False,
    )


def _run_bpf(
    program: bytes,
    *,
    arch: int,
    nr: int,
    args: tuple[int, ...] = (0, 0, 0, 0, 0, 0),
) -> int:
    """Execute a classic BPF seccomp program against simulated ``seccomp_data``."""
    padded_args = (*args, 0, 0, 0, 0, 0, 0)[:6]
    seccomp_data = struct.pack("=IIQ6Q", nr & 0xFFFFFFFF, arch, 0, *padded_args)
    insns = decode_seccomp_program(program)
    pc = 0
    acc = 0
    while 0 <= pc < len(insns):
        code, jt, jf, k = insns[pc]
        if code == 0x20:  # BPF_LD | BPF_W | BPF_ABS
            (acc,) = struct.unpack_from("=I", seccomp_data, k)
            pc += 1
        elif code == 0x05:  # BPF_JMP | BPF_JA
            pc += 1 + k
        elif code == 0x15:  # BPF_JMP | BPF_JEQ | BPF_K
            pc += 1 + (jt if acc == k else jf)
        elif code == 0x45:  # BPF_JMP | BPF_JSET | BPF_K
            pc += 1 + (jt if (acc & k) != 0 else jf)
        elif code == 0x06:  # BPF_RET | BPF_K
            return k
        else:
            raise AssertionError(f"unexpected BPF opcode 0x{code:02x}")
    raise AssertionError(f"BPF program fell off end at pc={pc}")


def test_syscall_tables_have_distinct_arch_numbers() -> None:
    x86 = syscall_table("x86_64")
    arm = syscall_table("aarch64")

    assert x86["read"] == 0
    assert x86["write"] == 1
    assert x86["fstat"] == 5
    assert x86["mmap"] == 9
    assert x86["clone"] == 56
    assert x86["memfd_create"] == 319

    assert arm["read"] == 63
    assert arm["write"] == 64
    assert arm["fstat"] == 80
    assert arm["mmap"] == 222
    assert arm["clone"] == 220
    assert arm["memfd_create"] == 279


@pytest.mark.parametrize(
    ("arch_name", "audit_arch", "foreign_arch"),
    [
        pytest.param("x86_64", AUDIT_ARCH_X86_64, AUDIT_ARCH_AARCH64, id="x86_64"),
        pytest.param("aarch64", AUDIT_ARCH_AARCH64, AUDIT_ARCH_X86_64, id="aarch64"),
    ],
)
def test_bpf_program_structure_for_both_architectures(
    arch_name: str, audit_arch: int, foreign_arch: int
) -> None:
    program = build_seccomp_program(arch_name)
    table = syscall_table(arch_name)
    insns = decode_seccomp_program(program)

    assert len(insns) <= 4096
    # Foreign architecture is killed immediately.
    assert _run_bpf(program, arch=foreign_arch, nr=table["read"]) == (
        _SECCOMP_RET_KILL_PROCESS
    )

    # Allowed syscalls pass.
    for name in ("read", "write", "fstat", "futex", "exit_group", "memfd_create"):
        assert _run_bpf(program, arch=audit_arch, nr=table[name]) == _SECCOMP_RET_ALLOW

    # mmap and mprotect allow RW but refuse PROT_EXEC.
    for name in ("mmap", "mprotect"):
        assert (
            _run_bpf(program, arch=audit_arch, nr=table[name], args=(0, 4096, 3))
            == _SECCOMP_RET_ALLOW
        )
        assert _run_bpf(
            program, arch=audit_arch, nr=table[name], args=(0, 4096, 3 | PROT_EXEC)
        ) == (_SECCOMP_RET_ERRNO | errno.EPERM)

    # clone3 returns ENOSYS; clone requires CLONE_THREAD without namespace flags.
    assert _run_bpf(program, arch=audit_arch, nr=table["clone3"]) == (
        _SECCOMP_RET_ERRNO | errno.ENOSYS
    )
    assert (
        _run_bpf(
            program, arch=audit_arch, nr=table["clone"], args=(CLONE_THREAD | 0xF00,)
        )
        == _SECCOMP_RET_ALLOW
    )
    assert _run_bpf(program, arch=audit_arch, nr=table["clone"], args=(17,)) == (
        _SECCOMP_RET_ERRNO | errno.EPERM
    )
    assert _run_bpf(
        program,
        arch=audit_arch,
        nr=table["clone"],
        args=(CLONE_THREAD | 0x10000000,),
    ) == (_SECCOMP_RET_ERRNO | errno.EPERM)

    # fcntl allows F_GETFD/F_SETFD/F_GETFL/F_SETFL/F_DUPFD_CLOEXEC, refuses others.
    for cmd in (1, 2, 3, 4, 1030):
        assert (
            _run_bpf(program, arch=audit_arch, nr=table["fcntl"], args=(0, cmd))
            == _SECCOMP_RET_ALLOW
        )
    assert _run_bpf(program, arch=audit_arch, nr=table["fcntl"], args=(0, 1024)) == (
        _SECCOMP_RET_ERRNO | errno.EPERM
    )

    # Arbitrary unlisted syscalls fail with EPERM.
    assert _run_bpf(program, arch=audit_arch, nr=9999) == (
        _SECCOMP_RET_ERRNO | errno.EPERM
    )


def test_x86_64_bpf_refuses_x32_abi() -> None:
    program = build_seccomp_program("x86_64")
    x86 = syscall_table("x86_64")

    assert _run_bpf(
        program, arch=AUDIT_ARCH_X86_64, nr=x86["read"] | X32_SYSCALL_BIT
    ) == (_SECCOMP_RET_ERRNO | errno.EPERM)


def test_locked_child_blocks_dangerous_syscalls_and_allows_work(
    tmp_path: object,
) -> None:
    r_fd, w_fd = os.pipe()
    pre_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock_fd = pre_sock.fileno()
    try:
        os.set_inheritable(w_fd, True)
        os.set_inheritable(sock_fd, True)
        code = (
            "import ctypes, errno, json, os, selectors, socket, subprocess, time\n"
            "from fastenough import sandbox\n"
            f"report = sandbox.lock(keep_fds=({w_fd}, {sock_fd}))\n"
            "assert report.sufficient is True\n"
            "libc = ctypes.CDLL(None, use_errno=True)\n"
            "libc.syscall.restype = ctypes.c_long\n"
            "def call_nr(nr, *args):\n"
            "    ctypes.set_errno(0)\n"
            "    rc = libc.syscall(ctypes.c_long(nr), *(ctypes.c_ulong(a) for a in args))\n"
            "    return rc, ctypes.get_errno()\n"
            "blocked = {}\n"
            "def expect_fail(name, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        blocked[name] = 'ALLOWED'\n"
            "    except OSError as exc:\n"
            "        blocked[name] = exc.errno\n"
            "def expect_syscall_eperm(name, nr, *args):\n"
            "    rc, err = call_nr(nr, *args)\n"
            "    blocked[name] = err if rc == -1 else 'ALLOWED'\n"
            f"expect_fail('open', lambda: open({str(tmp_path)!r} + '/x', 'w'))\n"
            f"expect_fail('listdir', lambda: os.listdir({str(tmp_path)!r}))\n"
            "expect_fail('socket', lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM))\n"
            f"expect_syscall_eperm('connect', 42, {sock_fd}, 0, 16)\n"
            "expect_fail('fork', os.fork)\n"
            "expect_fail('subprocess', lambda: subprocess.run(['/bin/true'], check=False))\n"
            "expect_fail('execv', lambda: os.execv('/bin/true', ['/bin/true']))\n"
            "expect_fail('kill_parent', lambda: os.kill(os.getppid(), 0))\n"
            "expect_syscall_eperm('ptrace', 101, 0, 0, 0, 0)\n"
            "expect_syscall_eperm('mount', 165, 0, 0, 0, 0, 0)\n"
            "expect_syscall_eperm('unshare', 272, 0)\n"
            "expect_syscall_eperm('bpf', 321, 0, 0, 0)\n"
            "expect_syscall_eperm('perf_event_open', 298, 0, 0, -1, -1, 0)\n"
            "expect_syscall_eperm('io_uring_setup', 425, 8, 0)\n"
            "expect_syscall_eperm('keyctl', 250, 0, 0, 0, 0, 0)\n"
            "expect_syscall_eperm('userfaultfd', 323, 0)\n"
            "expect_syscall_eperm('personality', 135, 0xffffffff)\n"
            "expect_syscall_eperm('x32_getpid', 0x40000000 | 39)\n"
            "expect_syscall_eperm('mprotect_exec', 10, 0, 4096, 5)\n"
            "expect_syscall_eperm('mmap_exec', 9, 0, 4096, 5, 0x22, -1, 0)\n"
            "# Allowed operations:\n"
            "total = sum(i * i for i in range(1000))\n"
            "buf = bytearray(8 * 1024 * 1024)\n"
            "buf[0] = 42\n"
            f"st = os.fstat({w_fd})\n"
            "mfd = os.memfd_create('px')\n"
            "os.ftruncate(mfd, 0)\n"
            "try:\n"
            "    os.ftruncate(mfd, 4096)\n"
            "    ftruncate_err = None\n"
            "except OSError as exc:\n"
            "    ftruncate_err = exc.errno\n"
            "os.close(mfd)\n"
            "sel = selectors.DefaultSelector()\n"
            "sel.close()\n"
            "rnd = len(os.urandom(16))\n"
            "t0 = time.monotonic()\n"
            f"os.write({w_fd}, b'pipe-ok')\n"
            "print(json.dumps({\n"
            "    'blocked': blocked,\n"
            "    'total': total,\n"
            "    'buf0': buf[0],\n"
            "    'fstat_ok': st is not None,\n"
            "    'ftruncate_efbig': ftruncate_err == errno.EFBIG,\n"
            "    'rnd': rnd,\n"
            "    'monotonic_ok': t0 >= 0.0,\n"
            "}))\n"
        )
        proc = _run_child(code, pass_fds=(w_fd, sock_fd))
    finally:
        pre_sock.close()
        os.close(w_fd)
        pipe_data = os.read(r_fd, 64)
        os.close(r_fd)

    assert proc.returncode == 0, proc.stderr
    assert pipe_data == b"pipe-ok"
    data = json.loads(proc.stdout)
    for name, val in data["blocked"].items():
        assert isinstance(val, int), f"{name} was not blocked: {val}"
        assert val != 0, f"{name} returned 0"
    for eperm_name in (
        "connect",
        "ptrace",
        "mount",
        "unshare",
        "bpf",
        "perf_event_open",
        "io_uring_setup",
        "keyctl",
        "userfaultfd",
        "personality",
        "x32_getpid",
        "mprotect_exec",
        "mmap_exec",
    ):
        assert data["blocked"][eperm_name] == errno.EPERM, (
            f"{eperm_name} expected EPERM, got {data['blocked'][eperm_name]}"
        )
    assert data["total"] == sum(i * i for i in range(1000))
    assert data["buf0"] == 42
    assert data["fstat_ok"] is True
    assert data["ftruncate_efbig"] is True
    assert data["rnd"] == 16
    assert data["monotonic_ok"] is True


def test_seccomp_allows_threads_and_memfd_without_rlimits() -> None:
    code = (
        "import errno, json, mmap, os, threading\n"
        "from fastenough.sandbox import _linux, _seccomp\n"
        "nnp, nnp_err = _linux.enable_no_new_privs()\n"
        "assert nnp, nnp_err\n"
        "ok, arch, sec_err = _seccomp.install_seccomp()\n"
        "assert ok, sec_err\n"
        "seen = []\n"
        "t = threading.Thread(target=lambda: seen.append('thread-ran'))\n"
        "t.start()\n"
        "t.join()\n"
        "mfd = os.memfd_create('px')\n"
        "os.ftruncate(mfd, 4096)\n"
        "mm = mmap.mmap(mfd, 4096)\n"
        "mm[:4] = b'rgba'\n"
        "head = bytes(mm[:4])\n"
        "mm.close()\n"
        "os.close(mfd)\n"
        "try:\n"
        "    os.fork()\n"
        "    fork_err = None\n"
        "except OSError as exc:\n"
        "    fork_err = exc.errno\n"
        "print(json.dumps({'arch': arch, 'seen': seen, 'head': head.decode(), 'fork_err': fork_err}))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["arch"] == "x86_64"
    assert data["seen"] == ["thread-ran"]
    assert data["head"] == "rgba"
    assert data["fork_err"] == errno.EPERM
