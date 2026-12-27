"""Realms (``sec-code-realms``): a global object and its intrinsics."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined

from .descriptors import PropertyDescriptor
from .exotics import ArrayObject, PrimitiveObject, StringObject
from .functions import BuiltinFunction, set_function_length, set_function_name
from .numbers import INF, NAN
from .objects import ImmutablePrototypeObject, JSObject

__all__ = ["Realm", "create_realm"]


class Realm:
    """A Realm Record.

    ``intrinsics`` is keyed by the specification's names, such as
    ``"%Object.prototype%"``. ``agent`` owns the realm's objects and holds its
    execution contexts.
    """

    __slots__ = ("agent", "global_object", "intrinsics")

    def __init__(self, agent: Any) -> None:
        self.agent = agent
        self.intrinsics: dict[str, Any] = {}
        self.global_object: JSObject


def _empty_behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
    return Undefined


def create_realm(agent: Any) -> Realm:
    """``CreateRealm`` and ``SetRealmGlobalObject`` with the intrinsics there
    are so far.
    """
    from fastenough.js.python import builtins  # they build on the runtime

    realm = Realm(agent)
    intrinsics = realm.intrinsics
    object_prototype = ImmutablePrototypeObject(Null)
    intrinsics["%Object.prototype%"] = object_prototype
    function_prototype = BuiltinFunction(object_prototype, _empty_behaviour, realm)
    set_function_length(function_prototype, 0)
    set_function_name(function_prototype, "")
    intrinsics["%Function.prototype%"] = function_prototype
    intrinsics["%Array.prototype%"] = ArrayObject(object_prototype)
    intrinsics["%String.prototype%"] = StringObject(object_prototype, "")
    intrinsics["%Number.prototype%"] = PrimitiveObject(object_prototype, 0.0, "Number")
    intrinsics["%Boolean.prototype%"] = PrimitiveObject(
        object_prototype, False, "Boolean"
    )
    intrinsics["%Symbol.prototype%"] = JSObject(object_prototype)
    intrinsics["%BigInt.prototype%"] = JSObject(object_prototype)

    realm.global_object = global_object = JSObject(object_prototype)
    global_object.define_hidden("globalThis", global_object)
    for name, value in (("Infinity", INF), ("NaN", NAN), ("undefined", Undefined)):
        global_object.properties[name] = PropertyDescriptor(value, False, False, False)
    builtins.install(realm)
    return realm
