# `fastenough.sandbox`

See also the [implementation notes](sandbox-notes.md) of each finished step.

## Purpose

Isolate the untrusted engine (`dom`, `css`, `renderer`, `js`, `webapi`, `driver.page`) inside a locked child process while keeping files, network access, cookies, and platform UI in the browser process ([ADR 0021](../adr/0021-sandboxed-engine-process.md)). Library callers rendering untrusted documents can also use it directly.

## Scope

In scope:

- `sandbox.prepare_engine()` to pre-load lazy engine imports, the user-agent stylesheet, and bundled Spleen bitmap fonts before locking.
- `sandbox.lock(*, keep_fds=(), memory_limit=None) -> LockReport` to lock the calling process irreversibly and report exactly what was enforced or omitted.
- The length-prefixed JSON/bytes message protocol, the engine host, and the browser-side client (`SandboxPages`, `EngineProcess`).

Out of scope:

- Browser-side policy (`file:` restrictions, cookie/origin isolation, download handling): the browser process enforces those before sending data to the engine process.
- Replacing JS/DOM capability rules: scripts must still never hold arbitrary Python objects ([ADR 0021](../adr/0021-sandboxed-engine-process.md)).

## Dependencies

- Standard library and `fastenough.utils` for the lock half (`_lock`, `_limits`, `_linux`, `_seccomp`), the messages (`_schema`, `_api`, `_messages`) and the browser-side client (`_client`, `_pages`).
- `sandbox.prepare_engine()` and the engine host (`engine.py`) may import `css`, `dom`, `renderer`, `js`, `webapi`, and `driver`, lazily inside the engine-side entry points so that importing `fastenough.sandbox` in the browser process loads no engine module.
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
2. **Resource limits**: sets `RLIMIT_CORE=0`, `RLIMIT_FSIZE=0`, `RLIMIT_NPROC=0`, and `RLIMIT_AS` (capped at existing soft/hard limits) when `memory_limit` is given. Note that `RLIMIT_FSIZE=0` blocks `ftruncate(fd, size > 0)` with `EFBIG`; frames cross the pipe as bytes; if shared memory is used later, the browser process has to create and size the `memfd` before handing it to the engine.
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

## The engine process

```python
pages = sandbox.SandboxPages(width=1024, height=720, fonts=True)
page = pages(url, status, headers, [body], loader)  # like driver.InProcessPages
frame = page.frame_pixels(1024, 768)  # PageSession's methods
page.close()
pages.close()
```

### Messages

A message is two big-endian 32-bit lengths (JSON, raw bytes), a UTF-8 JSON
object with a `type`, and the raw bytes. Byte strings are `{"$b": [offset,
length]}` references that must cover the raw bytes in order. Never `pickle`.

| To the engine | Fields | From the engine | Fields |
| --- | --- | --- | --- |
| `init` | font index, memory limit | `ready` | the `LockReport` |
| `open` | id, URL, status, headers, viewport, `color_scheme` (`light` or `dark`) | `result` | id, method, ok, value, error, cancelled, memory |
| `body`, `body_end` | document bytes in chunks | `fetch` | id, URL |
| `call` | id, method, arguments | `font` | id, file number |
| `response` | id, kind (a `Resource`, bytes, text, tuple, none, pending or error), bytes, content type | `progress` | a `ProgressEvent` |
| `font` | id, bytes or error | `error` | text |
| `cancel` | id of the call | | |
| `quit` | | | |

### What the browser process checks

Every message is checked against one table of types (`_messages.py`,
`_api.py`), and every result against its method's shape:

- exact field names, no duplicate keys, the right types (a boolean is not an
  integer), finite numbers in range, bounded strings and lists;
- pixel bytes exactly `width * height * 4`, at most 100 million pixels; cells
  and colours in range; a placement only of an image that was sent;
- lengths over the limits refused from the header, before anything is kept (see
  "Limits and encoding");
- a `result` only for the outstanding call and method, fetches and font
  requests numbered in order and only during a call, at most 20,000 fetches,
  a font file only by a number of the index and only once;
- `info()["url"]` must be the document that was opened (fragments aside), and a
  navigation's `referrer` is replaced with it, so a taken-over engine cannot
  spoof the address bar or the SameSite context;
- the same for the `url` of `context_at` (ADR 0048), and its reaction may not
  navigate. The other URLs it gives
  are the page's and are judged by the shell before anything is done with them;
  it sends at most 64 Ki characters of each, and `context_url` gives the whole
  one, with the raw-byte budget of `selected_text`.

The first wrong message, an unexpected exit, a call that takes longer than
`call_timeout` (not counting the time the browser spends answering), a start over
`start_timeout` or an engine that reports being out of memory **ends the engine**
(killed and reaped) and raises `EngineError`. A `CallError` (the page raised an
exception) leaves it alive. Engine stderr is logged as warnings on
`fastenough.sandbox`, at most 200 lines per process.

Text from the page that reaches a terminal is cleaned by the writers in the
browser process (`TextGrid`, `ui.dump`), so it does not matter what the engine
sends.

### Limits and encoding

`describe_for_saving` (ADR 0049) may answer with 192 MiB of raw bytes, the text
of the document and its style sheets; at most 300 files, 2000 resources and
20,000 references, each of which must point at a file and a resource that are
there, in order.

A message is two lengths (8 bytes), JSON and raw bytes. JSON can take thirty
times its size in memory, so for messages from the engine it is small and the
bulk travels as raw bytes, which cost about their own size.

| Limit on a message from the engine | Value |
| --- | --- |
| JSON bytes (`MAX_ENGINE_JSON`) | 4 MiB |
| Values in the JSON (`,`, `[` and `{` counted before parsing) | 300,000 |
| Text that is not ASCII in the raw bytes, per message | 8 MiB |
| Raw bytes, any call but the two frames | 16 MiB |
| Raw bytes, `frame_cells` | 24 MiB |
| Raw bytes, `frame_pixels` | 16 MiB and the pixels asked for (`max_height` for a full page); a moved frame ([ADR 0045](../adr/0045-scrolling.md)) holds no more, its rectangles lie in the frame and its bytes are exactly theirs; one that was not asked for with `base` ends the engine; `scrollbar=` only makes the frame smaller than asked, and `bars` is two numbers ([ADR 0050](../adr/0050-fixed-and-sticky-while-scrolling.md)); `canvas` is three bytes and each rectangle of `fixed` and `view` lie in the frame, `from` only with a move, and the byte cap counts `margins` ([ADR 0051](../adr/0051-input-first-scrolling.md)) |
| Raw bytes, `frame_cells(graphics=True)` and the most anything gets | 464 MiB |
| Raw bytes, `advance_animations` | those of the last frame asked for |

The raw bytes allowed grow by twice the URL and body that were sent to the
engine, since URLs and links of the document come back. Messages to the engine
keep the 128 MiB JSON limit.

Two things travel as raw bytes besides `bytes` values. A string over 2,048
characters is UTF-8 there (a document read from standard input is a `data:` URL
of megabytes). The rows of a cell frame are one piece (`_cells.py`): four counts
(rows, cells, distinct cells, text bytes), a length per row, a 32-bit index per
cell into a table of distinct cells, a 20-byte record per distinct cell (text
length, flags, which colours, the colours, the link) and the table's UTF-8 text.
The limits are 200,000 rows, 2,000,000 cells, 150,000 distinct cells and 4 MiB
of text. Before any cell is built the counts are checked against the limits and
the piece's size, the row lengths against the cell count and the largest index
against the table; records are checked as the table is read. `rows` is the last
field of the frame, so the rest is checked first. Equal cells decode to one
list, and `TextGrid.from_data` makes one `Cell` per kind, so a reader must not
change a cell. The engine cuts a frame over any of these four limits at a row
and marks it `truncated`; without the sandbox there is no such cut.

What a message costs the browser process (the real reader, peak memory above
its start, Linux x86-64):

| Message | Before | After |
| --- | --- | --- |
| 120 MB of zeros as a list | 5.2 s, 687 MB | refused at the header, 0 MB |
| 20 MB of `{}` | 4.6 s, 540 MB | refused at the header, 0 MB |
| 125 MB of `[0]` | 9.7 s, 3,350 MB | refused at the header, 0 MB |
| 460 MB of raw bytes, wrong JSON | 0.5 s, 878 MB | refused at the header in any call but the two with pictures |
| Worst JSON that passes the limits | | at most 0.12 s, 40 MB |
| 8 MiB of wide text in the raw bytes (the most allowed) | | 56 MB |
| Raw bytes at the limit, wrong JSON (16 MiB, 32 MiB) | | 16 MB, 33 MB |
| Largest valid cell frame (2,000,000 cells, 150,000 distinct, all colours different) | | 0.6 s, 76 MB |
| The same through `TextGrid.from_data` | | 2.3 s, 168 MB |
| Wikipedia "Python (programming language)", full page, 160 columns | 5.17 MB, 0.25 s, 61 MB; `from_data` 0.73 s, 71 MB | 1.42 MB, 0.06 s, 6 MB; `from_data` 0.12 s, 16 MB |

That page has 228,160 cells, 17,737 of them distinct.

### The host

The client starts `python -I -c BOOTSTRAP DIRECTORY`, with a minimal environment
(only the locale), `close_fds=True` and three pipes. `DIRECTORY` is the
`fastenough` package the browser process runs, from its own `__file__`. The
fixed bootstrap loads that directory as the package `fastenough` and calls
`sandbox.engine.main`. `-I` keeps the current directory, the user site and the
`PYTHON*` variables out, and the directory above the package is not put on
`sys.path`, so `pip install --user` works and nothing beside the package can be
imported. It reads `init`, warms up
(`prepare_engine`), builds the font source, locks with `keep_fds=(0, 1, 2)` and
says `ready`. One page per process. It has one thread, as the lock requires: a
fetch writes a message and reads until the answer arrives, and at every progress
report it polls its input without blocking for `cancel`. An exception becomes the
`error` of a `result`; `MemoryError` ends the process. It ends on `quit` or end
of input, and ignores SIGINT (Ctrl+C goes to the whole process group).

`prepare_engine` imports every text codec (the CJK ones are extension modules),
every lazily imported engine module, both user-agent sheets and the Spleen fonts,
and renders a page that walks most of the engine.

### The client

`EngineProcess` writes and reads its pipes without blocking, and `fileno()` is a
selector over them, so it fits a `selectors` loop. Stop: the `progress=` callback
(or the loader) raises `ProgressCancelled`, the client sends `cancel` and waits
`cancel_grace` (5 s) for the call to end, then kills the engine; either way the
caller gets `ProgressCancelled`, and the navigator reports a load stopped that
way as `stopped`. The default memory limit is 2 GiB of address space (a
sandboxed full-page screenshot of the Wikipedia article on Python, 1024 by
16384, takes 8 s and peaks at 273 MiB).

`SandboxPages.prepare()` starts the engine of the next page without waiting for
it, so that a later load does not pay for the start. A second call does nothing
while that engine lives.

A loader that raises `ResourcePending` (ADR 0046) is answered with the kind
`pending`, and the engine's loader raises it in turn. The browser gives the
resource later through the page's `resources_arrived(urls)`, an ordinary call:
the engine then asks for each URL again. `blocking_resources()` returns URLs.

### Fonts

`utils.fontfiles.FontIndex` (in the browser process) indexes the system fonts:
family, weight, width, style, local names, file number and the `maxp` and `cmap`
tables that say what a face covers (under 1 MiB of distinct tables for 768 faces
here). It is sent in `init`, before the lock. In the engine
`SystemFontSource._from_index` builds the same faces in the same order; a face's
bytes are asked for by file number on first use and kept. No path crosses the
pipe.

### Measured times

Linux 7.3.7, x86-64, median of 3 runs of `python -m fastenough.browser` (5 for the
start), network included; dump at `--columns 80`, screenshot at 1024 by 768.
Sandboxed output was byte for byte that of `--no-sandbox` when both rendered the
same bytes.

| Step | Sandbox | `--no-sandbox` |
| --- | --- | --- |
| Engine start (spawn, warm, lock) | 0.52 s | |
| Wikipedia "Python (programming language)", dump | 7.9 s | 6.3 s |
| Wikipedia, screenshot | 7.8 s | 7.2 s |
| Hacker News, dump | 2.9 s | 2.3 s |
| Hacker News, screenshot | 4.5 s | 4.0 s |
| DuckDuckGo HTML search, dump | 2.3 s | 1.8 s |
| DuckDuckGo, screenshot | 3.2 s | 2.6 s |

The difference is the engine start and, for cells, the messages. These times
were taken when a cell frame was all JSON (about 6 MB for the Wikipedia
article).

## Current state

Steps 1 to 3 of ADR 0021 are done: the Linux lock (`sandbox 1`), and the
messages, host, client and `SandboxPages`, with fonts over the pipe
(`sandbox 2`). `fastenough --dump` and `--screenshot` use them.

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

- **Asynchronous use.** `SandboxPages` calls are synchronous; the navigator does
  not yet drive `EngineProcess` from its loop, so a front end can stop a call
  only from the progress callback, and a subresource is loaded while the
  engine waits.
- **One process per site** (ADR 0021 step 4): a new engine per page, none reused.
- **macOS (`sandbox_init`) and Windows (AppContainer / restricted token / job
  object)** locks are not implemented; `EngineProcess` needs a POSIX system.
- A local document may still ask for other local files as subresources, and a
  taken-over engine showing one could send them out in a later fetch.
- A taken-over engine can still make the browser process hold a frame's worth
  of pixels: up to twice 464 MiB during `frame_cells(graphics=True)`, and twice
  the requested pixels during `frame_pixels`.
- A valid cell frame at the limits costs more in `TextGrid.from_data` and the
  writers than in the reader.
- A page whose links or other lists need over 4 MiB of JSON or 300,000 values
  fails the call. A cell frame is cut before that for links with text: about 8
  distinct cells a link, so near 18,000 links.
- Half-block pictures make nearly every cell distinct (113,000 for a page at the
  renderer's image budget), so a page with both many pictures and many links is
  cut earlier in the sandbox than without it.
- A document given on standard input larger than about 24 MB does not fit a
  message.
- **ARM64 seccomp execution** is verified through table inspection and the BPF
  simulator unit tests, not executed on ARM64 hardware here.

## Roadmap

1. `sandbox.lock` API, `prepare_engine`, and module doc. **Done.**
2. Linux `no_new_privs`, Landlock ruleset, `resource` limits, seccomp allow list (x86-64 and ARM64), and locked-engine tests (`sandbox 1`). **Done.**
3. Length-prefixed JSON/bytes message protocol, engine host, and client (`sandbox 2` / ADR 0021 step 3). **Done.**
4. One process per site (ADR 0021 step 4).
5. macOS and Windows locks (ADR 0021 step 5).
