"""``internalBinding('process')``: what ``process`` needs of the host."""

from __future__ import annotations

import os
import sys
import time
from importlib import metadata
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

from ..errors import throw_system_error
from .host import NODE_PLATFORM

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

#: ``process.arch``: Node's names for the machine.
_ARCH = {
    "x86_64": "x64",
    "amd64": "x64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "arm",
    "i386": "ia32",
    "i686": "ia32",
}


def _arch() -> str:
    if sys.platform == "win32":
        machine = os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64")
    else:
        machine = os.uname().machine
    return _ARCH.get(machine.lower(), machine.lower())


def _rss() -> float:
    try:
        import resource
    except ImportError:  # Windows
        return 0.0
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return float(used if sys.platform == "darwin" else used * 1024)


def create(runtime: Runtime) -> js.Object:
    from fastenough.js.node.runtime import NODE_VERSION, ProcessExit

    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")
    array = realm.evaluate_script("(...items) => items")
    started = time.monotonic()

    def strings(items: Any) -> Any:
        return realm.call(array, None, *items)

    try:
        version = metadata.version("fastenough")
    except metadata.PackageNotFoundError:
        version = ""
    values = {
        "platform": NODE_PLATFORM,
        "arch": _arch(),
        "pid": float(os.getpid()),
        "ppid": float(os.getppid()),
        "execPath": sys.executable,
        "nodeVersion": NODE_VERSION,
        "fastenoughVersion": version,
        "argv": strings([sys.executable, *runtime.argv]),
        "execArgv": strings(runtime.exec_argv),
        "envKeys": strings(runtime.env),
    }
    for name, value in values.items():
        binding.set(name, value)

    def chdir(directory: Any) -> None:
        target = os.path.normpath(os.path.join(runtime.cwd, directory))
        try:
            os.stat(os.path.join(target, "."))
        except OSError as error:
            throw_system_error(runtime, error, "chdir", runtime.cwd, directory)
        runtime.cwd = target

    def set_env(key: Any, value: Any) -> None:
        runtime.env[key] = value

    def delete_env(key: Any) -> None:
        runtime.env.pop(key, None)

    def exit_(code: Any) -> None:
        runtime.stdout.flush()
        runtime.stderr.flush()
        raise ProcessExit(int(code))

    def set_hooks(hooks: Any) -> None:
        loop.process = hooks

    for name, function, length in (
        ("cwd", lambda: runtime.cwd, 0),
        ("chdir", chdir, 1),
        ("env", lambda key: runtime.env.get(key), 1),
        ("setEnv", set_env, 2),
        ("deleteEnv", delete_env, 1),
        ("exit", exit_, 1),
        ("setHooks", set_hooks, 1),
        ("enqueueMicrotask", runtime.agent.enqueue_microtask, 1),
        ("uptime", lambda: time.monotonic() - started, 0),
        ("hrtimeSeconds", lambda: float(time.monotonic_ns() // 10**9), 0),
        ("hrtimeNanoseconds", lambda: float(time.monotonic_ns() % 10**9), 0),
        ("hrtimeText", lambda: str(time.monotonic_ns()), 0),
        ("rss", _rss, 0),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding
