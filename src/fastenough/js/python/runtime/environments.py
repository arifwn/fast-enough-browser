"""Environment Records (``sec-environment-records``).

The methods of a declarative (and a function) record never run JS and are
plain functions. Those of an object record, and so of the global record, can
reach a proxy or an accessor and are generators; ``runs_js`` tells which kind
a record is. A binding that is not initialized holds ``None``, which is never
an engine value.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import Undefined

from . import conversions, operations
from .descriptors import PropertyDescriptor
from .errors import throw_reference_error, throw_type_error
from .objects import JSObject
from .symbols import UNSCOPABLES

__all__ = [
    "Binding",
    "DeclarativeEnvironment",
    "Environment",
    "FunctionEnvironment",
    "GlobalEnvironment",
    "ObjectEnvironment",
    "not_defined",
    "uninitialized",
]


def not_defined(name: str) -> Any:
    return throw_reference_error(f"{from_code_units(name)} is not defined")


def uninitialized(name: str) -> Any:
    return throw_reference_error(
        f"Cannot access '{from_code_units(name)}' before initialization"
    )


class Binding:
    """One binding of a declarative record."""

    __slots__ = ("deletable", "mutable", "strict", "value")

    def __init__(
        self,
        value: Any = None,
        mutable: bool = True,
        strict: bool = False,
        deletable: bool = False,
    ) -> None:
        self.value = value
        self.mutable = mutable
        self.strict = strict
        self.deletable = deletable


class Environment:
    __slots__ = ("outer",)
    runs_js = False
    #: Whether this is a ``with`` environment.
    is_with = False

    def __init__(self, outer: Environment | None) -> None:
        self.outer = outer

    def has_this_binding(self) -> bool:
        return False

    def has_super_binding(self) -> bool:
        return False

    def with_base_object(self) -> Any:
        return Undefined


class DeclarativeEnvironment(Environment):
    """``sec-declarative-environment-records``."""

    __slots__ = ("bindings",)

    def __init__(self, outer: Environment | None) -> None:
        self.outer = outer
        self.bindings: dict[str, Binding] = {}

    def has_binding(self, name: str) -> bool:
        return name in self.bindings

    def create_mutable_binding(self, name: str, deletable: bool = False) -> None:
        self.bindings[name] = Binding(None, True, False, deletable)

    def create_immutable_binding(self, name: str, strict: bool = True) -> None:
        self.bindings[name] = Binding(None, False, strict)

    def initialize_binding(self, name: str, value: Any) -> None:
        self.bindings[name].value = value

    def set_mutable_binding(self, name: str, value: Any, strict: bool) -> None:
        binding = self.bindings.get(name)
        if binding is None:
            # A binding a direct eval made and ``delete`` then removed.
            if strict:
                raise not_defined(name)
            self.bindings[name] = Binding(value, True, False, True)
            return
        if binding.strict:
            strict = True
        if binding.value is None:
            raise uninitialized(name)
        if binding.mutable:
            binding.value = value
        elif strict:
            raise throw_type_error("Assignment to constant variable.")

    def get_binding_value(self, name: str, strict: bool) -> Any:
        binding = self.bindings[name]
        if binding.value is None:
            raise uninitialized(name)
        return binding.value

    def delete_binding(self, name: str) -> bool:
        binding = self.bindings.get(name)
        if binding is not None and not binding.deletable:
            return False
        self.bindings.pop(name, None)
        return True


class CatchEnvironment(DeclarativeEnvironment):
    """The scope of a ``catch`` parameter that is a plain identifier, which
    ``var`` in an ``eval`` may name again (``sec-variablestatements-in-catch-
    blocks``).
    """

    __slots__ = ()


class ObjectEnvironment(Environment):
    """``sec-object-environment-records``."""

    __slots__ = ("binding_object", "is_with")
    runs_js = True

    def __init__(self, obj: JSObject, is_with: bool, outer: Environment | None) -> None:
        self.outer = outer
        self.binding_object = obj
        self.is_with = is_with

    def with_base_object(self) -> Any:
        return self.binding_object if self.is_with else Undefined

    def has_binding(self, name: str) -> Any:
        obj = self.binding_object
        if not (yield obj.has_property(name)):
            return False
        if not self.is_with:
            return True
        unscopables = yield operations.get(obj, UNSCOPABLES)
        if isinstance(unscopables, JSObject):
            blocked = yield operations.get(unscopables, name)
            if conversions.to_boolean(blocked):
                return False
        return True

    def create_mutable_binding(self, name: str, deletable: bool) -> Any:
        desc = PropertyDescriptor(Undefined, True, True, deletable)
        return operations.define_property_or_throw(self.binding_object, name, desc)

    def set_mutable_binding(self, name: str, value: Any, strict: bool) -> Any:
        obj = self.binding_object
        exists = yield obj.has_property(name)
        if not exists and strict:
            raise not_defined(name)
        yield operations.set(obj, name, value, strict)

    def get_binding_value(self, name: str, strict: bool) -> Any:
        obj = self.binding_object
        if not (yield obj.has_property(name)):
            if strict:
                raise not_defined(name)
            return Undefined
        return (yield operations.get(obj, name))

    def delete_binding(self, name: str) -> Any:
        return self.binding_object.delete(name)


class FunctionEnvironment(DeclarativeEnvironment):
    """``sec-function-environment-records``."""

    __slots__ = ("function", "new_target", "this_status", "this_value")

    def __init__(self, function: Any, new_target: Any) -> None:
        self.outer = function.environment
        self.bindings = {}
        self.function = function
        self.new_target = new_target
        #: ``"lexical"``, ``"initialized"`` or ``"uninitialized"``.
        self.this_status = (
            "lexical" if function.this_mode == "lexical" else "uninitialized"
        )
        self.this_value: Any = None

    def bind_this_value(self, value: Any) -> Any:
        if self.this_status == "initialized":
            raise throw_reference_error("Super constructor may only be called once")
        self.this_value = value
        self.this_status = "initialized"
        return value

    def has_this_binding(self) -> bool:
        return self.this_status != "lexical"

    def has_super_binding(self) -> bool:
        return self.this_status != "lexical" and self.function.home_object is not None

    def get_this_binding(self) -> Any:
        if self.this_status == "uninitialized":
            raise throw_reference_error(
                "Must call super constructor in derived class before accessing "
                "'this' or returning from derived constructor"
            )
        return self.this_value

    def get_super_base(self) -> Any:
        return self.function.home_object.get_prototype_of()


class GlobalEnvironment(Environment):
    """``sec-global-environment-records``: a declarative record (its
    ``bindings``, read directly by identifier lookup) over an object record.
    """

    __slots__ = ("bindings", "global_this", "object_record")
    runs_js = True

    def __init__(self, global_object: JSObject, this_value: Any) -> None:
        self.outer = None
        self.object_record = ObjectEnvironment(global_object, False, None)
        self.global_this = this_value
        self.bindings: dict[str, Binding] = {}

    def has_this_binding(self) -> bool:
        return True

    def get_this_binding(self) -> Any:
        return self.global_this

    def own_data_property(self, name: str) -> PropertyDescriptor | None:
        """The global object's own data property ``name``, the usual case of a
        global lookup: reading or writing it runs no JS, so no script can
        tell it from the object record's ``[[HasProperty]]``, ``[[Get]]`` and
        ``[[Set]]``. ``None`` for anything else (an accessor, an inherited
        property, an exotic global object).
        """
        obj = self.object_record.binding_object
        if type(obj) is not JSObject:
            return None
        prop = obj.properties.get(name)
        return None if prop is None or prop.value is None else prop

    def has_binding(self, name: str) -> Any:
        if name in self.bindings or self.own_data_property(name) is not None:
            yield from ()
            return True
        return (yield self.object_record.has_binding(name))

    def _lexical(self) -> DeclarativeEnvironment:
        record = DeclarativeEnvironment(None)
        record.bindings = self.bindings
        return record

    def create_mutable_binding(self, name: str, deletable: bool = False) -> Any:
        yield from ()
        if name in self.bindings:
            raise throw_type_error("Binding already exists")
        self.bindings[name] = Binding(None, True, False, deletable)

    def create_immutable_binding(self, name: str, strict: bool = True) -> Any:
        yield from ()
        if name in self.bindings:
            raise throw_type_error("Binding already exists")
        self.bindings[name] = Binding(None, False, strict)

    def initialize_binding(self, name: str, value: Any) -> Any:
        if name in self.bindings:
            self.bindings[name].value = value
            return
        yield self.object_record.set_mutable_binding(name, value, False)

    def set_mutable_binding(self, name: str, value: Any, strict: bool) -> Any:
        if name in self.bindings:
            self._lexical().set_mutable_binding(name, value, strict)
            return
        prop = self.own_data_property(name)
        if prop is not None and prop.writable:
            prop.value = value
            return
        yield self.object_record.set_mutable_binding(name, value, strict)

    def get_binding_value(self, name: str, strict: bool) -> Any:
        if name in self.bindings:
            return self._lexical().get_binding_value(name, strict)
        prop = self.own_data_property(name)
        if prop is not None:
            return prop.value
        return (yield self.object_record.get_binding_value(name, strict))

    def delete_binding(self, name: str) -> Any:
        if name in self.bindings:
            return self._lexical().delete_binding(name)
        obj = self.object_record.binding_object
        if (yield operations.has_own_property(obj, name)):
            return (yield self.object_record.delete_binding(name))
        return True

    def has_lexical_declaration(self, name: str) -> bool:
        return name in self.bindings

    def has_restricted_global_property(self, name: str) -> Any:
        """``sec-hasrestrictedglobalproperty``."""
        desc = yield self.object_record.binding_object.get_own_property(name)
        return desc is not None and not desc.configurable

    def can_declare_global_var(self, name: str) -> Any:
        """``sec-candeclareglobalvar``."""
        obj = self.object_record.binding_object
        if (yield operations.has_own_property(obj, name)):
            return True
        return (yield obj.is_extensible())

    def can_declare_global_function(self, name: str) -> Any:
        """``sec-candeclareglobalfunction``."""
        obj = self.object_record.binding_object
        desc = yield obj.get_own_property(name)
        if desc is None:
            return (yield obj.is_extensible())
        if desc.configurable:
            return True
        return desc.is_data() and bool(desc.writable) and bool(desc.enumerable)

    def create_global_var_binding(self, name: str, deletable: bool) -> Any:
        """``sec-createglobalvarbinding``."""
        obj = self.object_record.binding_object
        has = yield operations.has_own_property(obj, name)
        extensible = yield obj.is_extensible()
        if not has and extensible:
            yield self.object_record.create_mutable_binding(name, deletable)
            yield self.object_record.set_mutable_binding(name, Undefined, False)

    def create_global_function_binding(
        self, name: str, value: Any, deletable: bool
    ) -> Any:
        """``sec-createglobalfunctionbinding``."""
        obj = self.object_record.binding_object
        existing = yield obj.get_own_property(name)
        if existing is None or existing.configurable:
            desc = PropertyDescriptor(value, True, True, deletable)
        else:
            desc = PropertyDescriptor(value)
        yield operations.define_property_or_throw(obj, name, desc)
        yield operations.set(obj, name, value, False)
