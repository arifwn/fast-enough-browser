"""``internalBinding('dns')``: ``getaddrinfo`` and ``getnameinfo`` on worker
threads.

``lookup(name, family, flags, done)`` calls ``done(status, code, list)``,
where ``list`` is JSON of ``[address, family]`` pairs;
``lookupService(address, port, done)`` calls ``done(status, code, host,
service)``. ``status`` is ``0`` or libuv's number for the failure.
"""

from __future__ import annotations

import json
import socket
import weakref
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.bindings.fs import _threadpool_size, _WorkerPool

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_FAMILIES = {0: socket.AF_UNSPEC, 4: socket.AF_INET, 6: socket.AF_INET6}

#: ``EAI_*`` name, then libuv's number and Node's code for it.
_FAILURES = {
    "EAI_ADDRFAMILY": (-3000, "EAI_ADDRFAMILY"),
    "EAI_AGAIN": (-3001, "EAI_AGAIN"),
    "EAI_BADFLAGS": (-3002, "EAI_BADFLAGS"),
    "EAI_FAIL": (-3004, "EAI_FAIL"),
    "EAI_FAMILY": (-3005, "EAI_FAMILY"),
    "EAI_MEMORY": (-3006, "EAI_MEMORY"),
    "EAI_NODATA": (-3007, "ENOTFOUND"),
    "EAI_NONAME": (-3008, "ENOTFOUND"),
    "EAI_SERVICE": (-3010, "EAI_SERVICE"),
    "EAI_SOCKTYPE": (-3011, "EAI_SOCKTYPE"),
}


def _failure(error: Exception) -> tuple[int, str]:
    if isinstance(error, socket.gaierror):
        for name, result in _FAILURES.items():
            if getattr(socket, name, None) == error.errno:
                return result
        return -3004, "EAI_FAIL"
    # A name with a NUL or one that is no IDNA name is no name at all.
    return -3008, "ENOTFOUND"


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    pool: _WorkerPool | None = None

    def submit(
        work: Callable[[], tuple[Any, ...]], done: Any, empty: tuple[Any, ...]
    ) -> None:
        nonlocal pool
        if pool is None:
            pool = _WorkerPool(_threadpool_size(runtime))
            weakref.finalize(runtime, pool.shutdown)

        def completed(result: Any, error: BaseException | None) -> None:
            if error is None:
                realm.call(done, None, 0.0, js.Undefined, *result)
            else:
                assert isinstance(error, Exception)
                status, code = _failure(error)
                realm.call(done, None, float(status), code, *empty)

        job = loop.start_job(completed)

        def task() -> None:
            try:
                result = work()
            except (OSError, ValueError) as error:  # ``UnicodeError`` too
                job.complete(None, error)
                return
            job.complete(result, None)

        pool.submit(task)

    def lookup(name: Any, family: Any, flags: Any, done: Any) -> None:
        host, wanted, hints = str(name), _FAMILIES[int(family)], int(flags)

        def work() -> tuple[str]:
            found = socket.getaddrinfo(host, None, wanted, socket.SOCK_STREAM, 0, hints)
            addresses = [
                (entry[4][0], 6 if entry[0] == socket.AF_INET6 else 4)
                for entry in found
                if entry[0] in (socket.AF_INET, socket.AF_INET6)
            ]
            return (json.dumps(addresses),)

        submit(work, done, ("[]",))

    def lookup_service(address: Any, port: Any, done: Any) -> None:
        target = (str(address), int(port))

        def work() -> tuple[str, str]:
            return socket.getnameinfo(target, 0)

        submit(work, done, (js.Undefined, js.Undefined))

    binding: Any = realm.evaluate_script("({})")
    for function, js_name in ((lookup, "lookup"), (lookup_service, "lookupService")):
        binding.set(js_name, realm.host_function(function, js_name, 0))
    constants: Any = realm.evaluate_script("({})")
    for js_name, name in (
        ("ADDRCONFIG", "AI_ADDRCONFIG"),
        ("V4MAPPED", "AI_V4MAPPED"),
        ("ALL", "AI_ALL"),
    ):
        constants.set(js_name, float(getattr(socket, name, 0)))
    binding.set("constants", constants)
    return binding
