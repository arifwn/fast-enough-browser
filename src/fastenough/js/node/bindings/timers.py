"""``internalBinding('timers')``: the loop's timer and immediate queues."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")

    def set_runners(run_timer: Any, run_immediate: Any) -> None:
        loop.run_timer = run_timer
        loop.run_immediate = run_immediate

    for name, function, length in (
        ("setRunners", set_runners, 2),
        ("arm", lambda t, delay, ref: loop.arm(t, delay, bool(ref)), 3),
        ("disarm", loop.disarm, 1),
        ("setRef", lambda t, ref: loop.set_ref(t, bool(ref)), 2),
        ("addImmediate", lambda t, ref: loop.add_immediate(t, bool(ref)), 2),
        ("removeImmediate", loop.remove_immediate, 1),
        ("now", lambda: loop.clock(), 0),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding
