"""Arguments objects (``sec-arguments-exotic-objects``)."""

from __future__ import annotations

from typing import Any

from .descriptors import PropertyDescriptor
from .objects import Internal, JSObject
from .symbols import ITERATOR

__all__ = [
    "MappedArgumentsObject",
    "create_mapped_arguments_object",
    "create_unmapped_arguments_object",
]


class ArgumentsObject(JSObject):
    __slots__ = ()
    builtin_tag = "Arguments"


def _fill(obj: JSObject, realm: Any, args: list[Any]) -> None:
    properties = obj.properties
    for index, value in enumerate(args):
        properties[str(index)] = PropertyDescriptor(value, True, True, True)
    obj.define_hidden("length", float(len(args)))
    obj.define_hidden(ITERATOR, realm.intrinsics["%Array.prototype.values%"])


def create_unmapped_arguments_object(realm: Any, args: list[Any]) -> JSObject:
    """``CreateUnmappedArgumentsObject`` (``sec-createunmappedargumentsobject``)."""
    obj = ArgumentsObject(realm.intrinsics["%Object.prototype%"])
    _fill(obj, realm, args)
    thrower = realm.intrinsics["%ThrowTypeError%"]
    obj.properties["callee"] = PropertyDescriptor(
        get=thrower, set=thrower, enumerable=False, configurable=False
    )
    return obj


class MappedArgumentsObject(ArgumentsObject):
    """An arguments object whose indices alias the parameters.

    ``parameter_map`` maps an index key to the name of a binding in ``env``.
    """

    __slots__ = ("env", "parameter_map")

    def __init__(self, prototype: Any, env: Any) -> None:
        super().__init__(prototype)
        self.env = env
        self.parameter_map: dict[str, str] = {}

    def _mapped(self, key: Any) -> Any:
        return self.env.bindings[self.parameter_map[key]].value

    def get_own_property(self, key: Any) -> Internal:
        yield from ()
        prop = self.properties.get(key)
        if prop is None:
            return None
        prop = prop.copy()
        if key in self.parameter_map:
            prop.value = self._mapped(key)
        return prop

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        yield from ()
        name = self.parameter_map.get(key)
        stored = desc
        if (
            name is not None
            and desc.value is None
            and desc.writable is False
            and desc.is_data()
        ):
            stored = desc.copy()
            stored.value = self._mapped(key)
        if not self._define(key, stored):
            return False
        if name is not None:
            if desc.is_accessor():
                del self.parameter_map[key]
            else:
                if desc.value is not None:
                    self.env.set_mutable_binding(name, desc.value, False)
                if desc.writable is False:
                    del self.parameter_map[key]
        return True

    def get(self, key: Any, receiver: Any) -> Internal:
        if key in self.parameter_map:
            yield from ()
            return self._mapped(key)
        return (yield super().get(key, receiver))

    def set(self, key: Any, value: Any, receiver: Any) -> Internal:
        if receiver is self and key in self.parameter_map:
            self.env.set_mutable_binding(self.parameter_map[key], value, False)
        return (yield super().set(key, value, receiver))

    def delete(self, key: Any) -> Internal:
        result = yield super().delete(key)
        if result:
            self.parameter_map.pop(key, None)
        return result


def create_mapped_arguments_object(
    function: Any, names: list[str], args: list[Any], env: Any
) -> JSObject:
    """``CreateMappedArgumentsObject`` (``sec-createmappedargumentsobject``);
    ``names`` are the formal parameters, all identifiers.
    """
    realm = function.realm
    obj = MappedArgumentsObject(realm.intrinsics["%Object.prototype%"], env)
    _fill(obj, realm, args)
    seen = set()
    for index in range(len(names) - 1, -1, -1):
        name = names[index]
        if name not in seen:
            seen.add(name)
            if index < len(args):
                obj.parameter_map[str(index)] = name
    obj.define_hidden("callee", function)
    return obj
