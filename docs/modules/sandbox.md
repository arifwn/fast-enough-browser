# `fastenough.sandbox`

## Purpose

Isolate the untrusted engine (`dom`, `css`, `renderer`, `js`, `webapi`, `driver.page`) inside a locked child process while keeping files, network access, cookies, and platform UI in the browser process ([ADR 0021](../adr/0021-sandboxed-engine-process.md)). Library callers rendering untrusted documents can also use it directly.

## Scope

In scope:

- `sandbox.prepare_engine()` to pre-load lazy engine imports, the user-agent stylesheet, and bundled Spleen bitmap fonts before locking.
- `sandbox.lock(*, keep_fds=(), memory_limit=None) -> LockReport` to lock the calling process irreversibly and report exactly what was enforced or omitted.
- (Next, step 3) The length-prefixed JSON/bytes message protocol, the engine host, and the browser-side client.

Out of scope:

- Browser-side policy (`file:` restrictions, cookie/origin isolation, download handling): the browser process enforces those before sending data to the engine process.
- Replacing JS/DOM capability rules: scripts must still never hold arbitrary Python objects ([ADR 0021](../adr/0021-sandboxed-engine-process.md)).

## Dependencies

- Standard library and `fastenough.utils` for the lock half (`_lock`, `_limits`, `_linux`, `_seccomp`) and the future browser-side client.
- `sandbox.prepare_engine()` (and the future engine-side host) may import `css`, `dom`, `renderer`, `js`, `webapi`, and `driver`, lazily inside the engine-side entry points so that importing `fastenough.sandbox` in the browser process loads no engine module.
- Must not import `net`, `ui`, or `browser`.

## Public API

```python
from fastenough import sandbox

# In the engine child process, before touching untrusted input:
sandbox.prepare_engine()
report = sandbox.lock(keep_fds=(0, 1, 2), memory_limit=512 * 1024 * 1024)
if not report.sufficient:
    raise RuntimeError(f"sandbox insufficient: {report.not_applied}")
```

- `LockReport`: frozen summary dataclass with `platform`, `sufficient`, `no_new_privs`, `landlock_abi`, `landlock_handled`, `landlock_missing`, `seccomp`, `seccomp_arch`, `limits`, and `not_applied`.
- `lock(*, keep_fds=(), memory_limit=None) -> LockReport`: locks the calling process for good. `sufficient` is `True` only when the process can no longer open files, use the network, or start programs.
- `prepare_engine() -> None`: warms `dom`, `css`, `renderer.Page`, `RasterBackend`, inline SVG, and all five bundled Spleen bitmap fonts so the locked process needs no further filesystem reads or lazy imports for `RasterBackend` rendering.

## What the lock covers per system

| System | Mechanism | Coverage |
| --- | --- | --- |
| Linux (x86-64, ARM64) | Unkept fd closing (`>= 3`), `resource` limits (`RLIMIT_AS`, `RLIMIT_CORE=0`, `RLIMIT_FSIZE=0`, `RLIMIT_NPROC=0`), `PR_SET_NO_NEW_PRIVS`, empty Landlock ruleset across all ABI rights (`1..10`), and classic BPF seccomp allow list (`prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER)`). | `sufficient` is `True` when `no_new_privs`, Landlock (`abi >= 1`), and seccomp all succeed. |
| macOS | `resource` limits only (`sandbox_init` not implemented yet). | `sufficient` is `False`; reason recorded in `not_applied`. |
| Windows | Not implemented yet (AppContainer / restricted token / job object planned). | `sufficient` is `False`; reason recorded in `not_applied`. |

### Linux layers in detail

1. **File descriptor cleanup**: closes any open fd `>= 3` not listed in `keep_fds` (fds `0`, `1`, `2` are always preserved).
2. **Resource limits**: sets `RLIMIT_CORE=0`, `RLIMIT_FSIZE=0`, `RLIMIT_NPROC=0`, and `RLIMIT_AS` (capped at existing soft/hard limits) when `memory_limit` is given. Note that `RLIMIT_FSIZE=0` blocks `ftruncate(fd, size > 0)` with `EFBIG`; in step 3 the browser process should create/size any shared-memory `memfd` before handing it to the engine (or adjust `RLIMIT_FSIZE` if the engine sizes it).
3. **Landlock (no rules added)**:
   - ABI 1: `execute`, `write_file`, `read_file`, `read_dir`, `remove_dir`, `remove_file`, `make_char`, `make_dir`, `make_reg`, `make_sock`, `make_fifo`, `make_block`, `make_sym`.
   - ABI 2: `refer`.
   - ABI 3: `truncate`.
   - ABI 4: `bind_tcp`, `connect_tcp`.
   - ABI 5: `ioctl_dev`.
   - ABI 6: `abstract_unix_socket`, `signal` scope.
   - ABI 9: `resolve_unix`.
   - ABI 10: `bind_udp`, `connect_send_udp`.
   - Older kernels enforce the rights of their ABI and list the rest in `landlock_missing`. Missing Landlock (`ENOSYS`/`EOPNOTSUPP`) is non-fatal (`landlock_abi=None`, `sufficient=False`) so the caller decides per ADR 0021.
4. **Seccomp-BPF allow list (`_seccomp.py`)**:
   - Kills the process (`SECCOMP_RET_KILL_PROCESS`) on a foreign `AUDIT_ARCH_*`.
   - On x86-64, refuses x32 ABI calls (`nr & 0x40000000`) with `EPERM`.
   - Allows: `read`, `write`, `close`, `fstat`, `lseek`, `pread64`, `pwrite64`, `readv`, `writev`, `ftruncate`, `memfd_create`, `munmap`, `brk`, `mremap`, `madvise`, `poll` (x86-64), `ppoll`, `epoll_create` (x86-64), `epoll_create1`, `epoll_ctl`, `epoll_wait` (x86-64), `epoll_pwait`, `epoll_pwait2`, `sched_yield`, `sched_getaffinity`, `getpid`, `gettid`, `futex`, `set_robust_list`, `get_robust_list`, `rseq`, `gettimeofday`, `nanosleep`, `clock_gettime`, `clock_getres`, `clock_nanosleep`, `getrandom`, `rt_sigaction`, `rt_sigprocmask`, `rt_sigreturn`, `rt_sigpending`, `rt_sigtimedwait`, `rt_sigsuspend`, `sigaltstack`, `restart_syscall`, `exit`, `exit_group`.
   - `mmap` and `mprotect`: allowed only without `PROT_EXEC`.
   - `fcntl`: allowed only for `F_GETFD`, `F_SETFD`, `F_GETFL`, `F_SETFL`, and `F_DUPFD_CLOEXEC`.
   - `clone3` returns `ENOSYS` (forcing glibc fallback to `clone`); `clone` is allowed only with `CLONE_THREAD` and without namespace/ptrace/vfork/parent flags.
   - All other syscalls return `EPERM`.

## Current state

Steps 1 and 2 of ADR 0021 are done (`sandbox 1`): `sandbox.prepare_engine()` and `sandbox.lock()` exist with full Linux Landlock, `no_new_privs`, `resource` limits, and x86-64/ARM64 seccomp allow-list support.

### Measured system calls (`strace -f -c` / `strace -f`)

Measured on Linux 7.3.7 (`x86_64`) rendering a page with text, borders, a PNG `data:` URL, and an inline SVG (and separately with a TrueType `FontSource`):

- Full Python startup + `prepare_engine()` + render (`strace -f -c`, 3,621 calls across 34 syscalls): dominated by module/font loading (`newfstatat` 1,183, `read` 578, `openat` 327, `fstat` 317, `close` 313, `lseek` 267, `mmap` 185, `getcwd` 88, `getdents64` 70, `rt_sigaction` 66, `brk` 63, `munmap` 39, `mprotect` 35, `madvise` 27, `futex` 20, plus startup/IO/clock calls).
- **Post-warm render only** (after `prepare_engine()`, reading HTML from stdin, rendering at 1024×768 with `RasterBackend`, writing RGBA to stdout): only `munmap` (28), `read` (2), `mmap` (2), `brk` (1), `write` (1), `rt_sigaction` (1), and `exit_group` (1).

### Measured times (Linux 7.3.7, x86-64, 1024×768 RGBA)

| Step | Default bitmap font | TrueType `FontSource` |
| --- | --- | --- |
| `prepare_engine()` (+ font parse for TTF) | ~0.133–0.140 s | ~0.138–0.140 s |
| `sandbox.lock(...)` | ~1.0 ms | ~0.9 ms |
| Render (`dom.parse` + `Page` + `RasterBackend`) | ~20 ms | ~33 ms |
| Write 3 MiB RGBA to stdout pipe | ~1.3–1.9 ms | ~1.3–1.5 ms |

Locked renders produce byte-for-byte identical pixels to unlocked renders for both bitmap and TrueType fonts. All `dom`, `css`, and `renderer` submodules used by `RasterBackend` are loaded by `prepare_engine()`; un-warmed paths (`dom.serialize`, `renderer.terminal`) fail cleanly with `ModuleNotFoundError` inside the locked child, and a 1 GiB allocation under `memory_limit=200 MiB` raises `MemoryError`.

## Gaps

- **Message protocol, host, and client** (ADR 0021 step 3 / `sandbox 2`) are not built yet; the browser does not launch sandboxed engine processes yet.
- **One process per site** (ADR 0021 step 4) is not built yet.
- **macOS (`sandbox_init`) and Windows (AppContainer / restricted token / job object)** locks are not implemented yet.
- **ARM64 seccomp execution** is verified through table inspection against `include/uapi/asm-generic/unistd.h` and the BPF simulator unit tests, not executed on ARM64 hardware here.

## Roadmap

1. `sandbox.lock` API, `prepare_engine`, and module doc. **Done.**
2. Linux `no_new_privs`, Landlock ruleset, `resource` limits, seccomp allow list (x86-64 and ARM64), and locked-engine tests (`sandbox 1`). **Done.**
3. Length-prefixed JSON/bytes message protocol, engine host, and client (`sandbox 2` / ADR 0021 step 3).
4. One process per site (ADR 0021 step 4).
5. macOS and Windows locks (ADR 0021 step 5).
