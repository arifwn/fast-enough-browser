"""Proxy objects (``sec-proxy-objects``); the exotic object itself is in
``runtime/proxy.py``.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.proxy import ProxyObject, proxy_create
from fastenough.js.python.runtime.surrounding import current_realm

from ._install import method


def proxy_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-proxy-target-handler``."""
    if new_target is Undefined:
        raise throw_type_error("Constructor Proxy requires 'new'")
    return proxy_create(arg(args, 0), arg(args, 1))


def revocable(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-proxy.revocable``."""
    proxy = proxy_create(arg(args, 0), arg(args, 1))
    held: list[ProxyObject] = [proxy]

    def revoke(this: Any, args: list[Any], new_target: Any) -> Any:
        if held:
            held.pop().revoke()
        return Undefined

    result = JSObject(current_realm().intrinsics["%Object.prototype%"])
    revoker = create_builtin_function(revoke, 0, "")
    yield operations.create_data_property_or_throw(result, "proxy", proxy)
    yield operations.create_data_property_or_throw(result, "revoke", revoker)
    return result


def install(realm: Any) -> None:
    # Not the ``constructor`` helper: ``Proxy`` has no ``prototype``.
    function = create_builtin_function(
        proxy_constructor, 2, "Proxy", realm=realm, constructor=True
    )
    realm.intrinsics["%Proxy%"] = function
    realm.global_object.define_hidden("Proxy", function)
    method(realm, function, "revocable", revocable, 2)
