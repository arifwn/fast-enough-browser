"""``AsyncFunction`` and ``%AsyncFunction.prototype%``
(``sec-async-function-objects``).
"""

from __future__ import annotations

from typing import Any

from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from .function import async_function_constructor


def install(realm: Any) -> None:
    """``%AsyncFunction%`` and ``%AsyncFunction.prototype%``; neither is a
    global.
    """
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Function.prototype%"])
    function = create_builtin_function(
        async_function_constructor,
        1,
        "AsyncFunction",
        realm=realm,
        prototype=intrinsics["%Function%"],
        constructor=True,
    )
    function.properties["prototype"] = PropertyDescriptor(
        prototype, False, False, False
    )
    prototype.properties["constructor"] = PropertyDescriptor(
        function, False, False, True
    )
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "AsyncFunction", False, False, True
    )
    intrinsics["%AsyncFunction%"] = function
    intrinsics["%AsyncFunction.prototype%"] = prototype
