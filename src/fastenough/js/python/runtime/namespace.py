"""Module namespace exotic objects (``sec-module-namespace-exotic-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined

from .comparison import same_value
from .descriptors import PropertyDescriptor
from .objects import Internal, JSObject
from .symbols import TO_STRING_TAG

__all__ = ["ModuleNamespace"]


class ModuleNamespace(JSObject):
    """``exports`` maps each exported name, in code unit order, to the module
    and binding name ``ResolveExport`` gave for it (the binding name may be
    ``modules.NAMESPACE``). Keeping the resolution instead of resolving again
    at each ``[[Get]]`` is allowed: ResolveExport is side-effect free.
    """

    __slots__ = ("exports",)
    builtin_tag = "Object"

    def __init__(self, exports: dict[str, tuple[Any, Any]]) -> None:
        super().__init__(Null)
        self.exports = exports
        self.extensible = False
        self.properties[TO_STRING_TAG] = PropertyDescriptor(
            "Module", False, False, False
        )

    def _value(self, key: str) -> Any:
        """The value of the export ``key``: may throw a ``ReferenceError``."""
        from .modules import binding_value

        module, binding = self.exports[key]
        return binding_value(module, binding)

    def get_own_property(self, key: Any) -> Internal:
        yield from ()
        if type(key) is not str:
            prop = self.properties.get(key)
            return None if prop is None else prop.copy()
        if key not in self.exports:
            return None
        return PropertyDescriptor(self._value(key), True, True, False)

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        yield from ()
        if type(key) is not str:
            return self._define(key, desc)
        if key not in self.exports:
            return False
        value = self._value(key)
        if desc.configurable or desc.enumerable is False or desc.is_accessor():
            return False
        if desc.writable is False:
            return False
        if desc.value is not None:
            return same_value(desc.value, value)
        return True

    def has_property(self, key: Any) -> Internal:
        yield from ()
        if type(key) is not str:
            return key in self.properties
        return key in self.exports

    def get(self, key: Any, receiver: Any) -> Internal:
        yield from ()
        if type(key) is not str:
            prop = self.properties.get(key)
            return Undefined if prop is None else prop.value
        if key not in self.exports:
            return Undefined
        return self._value(key)

    def set(self, key: Any, value: Any, receiver: Any) -> Internal:
        yield from ()
        return False

    def delete(self, key: Any) -> Internal:
        yield from ()
        if type(key) is not str:
            prop = self.properties.get(key)
            return prop is None or prop.configurable
        return key not in self.exports

    def own_property_keys(self) -> Internal:
        yield from ()
        return [*self.exports, *self.properties]
