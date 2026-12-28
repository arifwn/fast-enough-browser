"""``internalBinding('util')``: what ``util`` and ``console`` cannot learn in
JS: the state of a promise, and a monotonic clock in milliseconds.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    make_pair = realm.evaluate_script("(state, result) => [state, result]")

    def promise_details(value: Any) -> Any:
        if not isinstance(value, js.Object):
            return js.Undefined
        try:
            state = realm.promise_state(value)
        except TypeError:
            return js.Undefined
        result = js.Undefined if state == "pending" else realm.promise_result(value)
        return realm.call(make_pair, None, state, result)

    binding.set(
        "promiseDetails",
        realm.host_function(promise_details, "promiseDetails", 1),
    )
    binding.set(
        "now",
        realm.host_function(lambda: time.monotonic() * 1000, "now"),
    )
    return binding
