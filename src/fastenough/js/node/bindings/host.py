"""``internalBinding('host')``: what several built-ins need of the host
(js-node-base). ``cwd()`` is ``runtime.cwd`` (``process.chdir`` changes
that, never this process's own directory, so that runtimes in one process
stay apart; every relative path a binding takes is resolved against it),
and ``platform`` is Node's name for the operating system.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["NODE_PLATFORM", "create"]

#: ``process.platform``: Node's names for ``sys.platform``.
NODE_PLATFORM = {"darwin": "darwin", "win32": "win32", "cygwin": "cygwin"}.get(
    sys.platform, "linux" if sys.platform.startswith("linux") else sys.platform
)


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    binding.set("cwd", realm.host_function(lambda: runtime.cwd, "cwd"))
    binding.set("platform", NODE_PLATFORM)
    return binding
