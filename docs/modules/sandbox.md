# `fastenough.sandbox`

## Purpose

Isolate the untrusted engine (`dom`, `css`, `renderer`, `js`, `webapi`, `driver.page`) inside a locked child process while keeping files, network access, cookies, and platform UI in the browser process ([ADR 0021](../adr/0021-sandboxed-engine-process.md)). Library callers rendering untrusted documents can also use it directly.

## Scope

In scope:

- `sandbox.prepare_engine()` to pre-load lazy engine imports, the user-agent stylesheet, and bundled bitmap fonts before locking.
- `sandbox.lock(*, keep_fds=(), memory_limit=None) -> LockReport` to lock the calling process irreversibly and report exactly what was enforced or omitted.
- (Next, step 3) The length-prefixed JSON/bytes message protocol, the engine host, and the browser-side client.

Out of scope:

- Browser-side policy (`file:` restrictions, cookie/origin isolation, download handling): the browser process enforces those before sending data to the engine process.
- Replacing JS/DOM capability rules: scripts must still never hold arbitrary Python objects (ADR 0021).

## Dependencies

- Standard library and `fastenough.utils` for the lock half (`_lock`, and in steps 1–2 the Linux Landlock/seccomp/rlimit implementation) and the future browser-side client.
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
- `prepare_engine() -> None`: warms the parser, cascade, layout, rasterizer, and bundled Spleen bitmap fonts so the locked process needs no further filesystem reads or lazy imports for normal rendering.

## What the lock covers per system

| System | Mechanism | Coverage |
| --- | --- | --- |
| Linux | Landlock + `PR_SET_NO_NEW_PRIVS` + seccomp-BPF allow list + `resource` limits | Planned in steps 1–2 of `sandbox 1` (not active yet in step 0). |
| macOS | `resource` limits only (`sandbox_init` not implemented yet) | `sufficient` is `False`; reason recorded in `not_applied`. |
| Windows | Not implemented yet (AppContainer / restricted token / job object planned) | `sufficient` is `False`; reason recorded in `not_applied`. |

## Roadmap

1. `sandbox.lock` API, `prepare_engine`, and module doc (**this step**).
2. Linux `no_new_privs`, Landlock ruleset, `resource` limits, seccomp allow list (x86-64 and ARM64), and locked-engine tests (`sandbox 1`).
3. Length-prefixed JSON/bytes message protocol, engine host, and client (`sandbox 2` / ADR 0021 step 3).
4. One process per site (ADR 0021 step 4).
5. macOS and Windows locks (ADR 0021 step 5).
