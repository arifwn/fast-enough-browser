"""``Error`` and the native errors (``sec-error-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.functions import active_function, arg
from fastenough.js.python.runtime.objects import ErrorObject, JSObject

from ._install import constructor

NATIVE_ERRORS = (
    "EvalError",
    "RangeError",
    "ReferenceError",
    "SyntaxError",
    "TypeError",
    "URIError",
)


def install_error_cause(obj: Any, options: Any) -> Any:
    """``InstallErrorCause`` (``sec-installerrorcause``)."""
    if isinstance(options, JSObject) and (yield options.has_property("cause")):
        cause = yield operations.get(options, "cause")
        yield operations.create_non_enumerable_data_property_or_throw(
            obj, "cause", cause
        )


def _create(new_target: Any, message: Any, options: Any, name: str) -> Any:
    if new_target is Undefined:
        new_target = active_function()
    error = yield operations.ordinary_create_from_constructor(
        new_target, f"%{name}.prototype%", ErrorObject
    )
    if message is not Undefined:
        error.define_hidden("message", (yield conversions.to_string(message)))
    yield install_error_cause(error, options)
    return error


def _error_behaviour(name: str) -> Any:
    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        return _create(new_target, arg(args, 0), arg(args, 1), name)

    return behaviour


def _add(realm: Any, name: str, parent: Any, parent_prototype: Any) -> Any:
    prototype = JSObject(parent_prototype)
    realm.intrinsics[f"%{name}.prototype%"] = prototype
    prototype.define_hidden("name", name)
    prototype.define_hidden("message", "")
    return constructor(realm, name, _error_behaviour(name), 1, prototype, parent=parent)


def install(realm: Any) -> None:
    object_prototype = realm.intrinsics["%Object.prototype%"]
    error = _add(realm, "Error", None, object_prototype)
    error_prototype = realm.intrinsics["%Error.prototype%"]
    for name in NATIVE_ERRORS:
        _add(realm, name, error, error_prototype)
