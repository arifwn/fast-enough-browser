"""Proxy exotic objects (``sec-proxy-object-internal-methods-and-internal-slots``).

Every internal method calls a trap of the handler, or forwards to the target
when the handler has none. Forwarding is a ``yield`` like any other call, so a
chain of proxies is held on the driver's stack, never on Python's. Each method
reads the target and the handler once, before it looks up the trap: a getter of
the handler, or the trap itself, may revoke the proxy halfway through.

A proxy is callable, or a constructor, when its target was at
``ProxyCreate``, and stays so after revocation, hence the three classes.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined

from . import comparison, conversions, operations
from .descriptors import PropertyDescriptor, validate_and_apply_property_descriptor
from .errors import throw_type_error
from .objects import Internal, JSObject
from .symbols import Symbol

__all__ = ["ProxyObject", "proxy_create"]


class ProxyObject(JSObject):
    """A Proxy exotic object. ``handler`` is ``None`` once revoked."""

    __slots__ = ("handler", "target")

    def __init__(self, target: Any, handler: Any) -> None:
        super().__init__(Null)
        self.target = target
        self.handler = handler

    def revoke(self) -> None:
        self.target = self.handler = None

    def validate(self) -> tuple[Any, Any]:
        """``ValidateNonRevokedProxy`` (``sec-validatenonrevokedproxy``):
        the target and the handler.
        """
        if self.handler is None:
            raise throw_type_error(
                "Cannot perform an operation on a proxy that has been revoked"
            )
        return self.target, self.handler

    def get_prototype_of(self) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "getPrototypeOf")
        if trap is Undefined:
            return (yield target.get_prototype_of())
        prototype = yield trap.call(handler, [target])
        if prototype is not Null and not isinstance(prototype, JSObject):
            raise throw_type_error("'getPrototypeOf' returned neither object nor null")
        if (yield target.is_extensible()):
            return prototype
        if prototype is not (yield target.get_prototype_of()):
            raise throw_type_error(
                "'getPrototypeOf' disagrees with a non-extensible target"
            )
        return prototype

    def set_prototype_of(self, prototype: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "setPrototypeOf")
        if trap is Undefined:
            return (yield target.set_prototype_of(prototype))
        result = yield trap.call(handler, [target, prototype])
        if not conversions.to_boolean(result):
            return False
        if (yield target.is_extensible()):
            return True
        if prototype is not (yield target.get_prototype_of()):
            raise throw_type_error(
                "'setPrototypeOf' disagrees with a non-extensible target"
            )
        return True

    def is_extensible(self) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "isExtensible")
        if trap is Undefined:
            return (yield target.is_extensible())
        result = conversions.to_boolean((yield trap.call(handler, [target])))
        if result is not (yield target.is_extensible()):
            raise throw_type_error("'isExtensible' disagrees with the target")
        return result

    def prevent_extensions(self) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "preventExtensions")
        if trap is Undefined:
            return (yield target.prevent_extensions())
        result = conversions.to_boolean((yield trap.call(handler, [target])))
        if result and (yield target.is_extensible()):
            raise throw_type_error(
                "'preventExtensions' succeeded but the target is extensible"
            )
        return result

    def get_own_property(self, key: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "getOwnPropertyDescriptor")
        if trap is Undefined:
            return (yield target.get_own_property(key))
        found = yield trap.call(handler, [target, key])
        if found is not Undefined and not isinstance(found, JSObject):
            raise throw_type_error(
                "'getOwnPropertyDescriptor' returned neither object nor undefined"
            )
        current = yield target.get_own_property(key)
        if found is Undefined:
            if current is None:
                return None
            if not current.configurable:
                raise throw_type_error("A non-configurable property cannot be hidden")
            if not (yield target.is_extensible()):
                raise throw_type_error(
                    "A property of a non-extensible target cannot be hidden"
                )
            return None
        extensible = yield target.is_extensible()
        desc = yield operations.to_property_descriptor(found)
        desc.complete()
        if not validate_and_apply_property_descriptor(
            None, key, extensible, desc, current
        ):
            raise throw_type_error(
                "'getOwnPropertyDescriptor' is incompatible with the target"
            )
        if not desc.configurable:
            if current is None or current.configurable:
                raise throw_type_error(
                    "A property cannot be reported as non-configurable"
                )
            if desc.writable is False and current.writable:
                raise throw_type_error("A property cannot be reported as non-writable")
        return desc

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "defineProperty")
        if trap is Undefined:
            return (yield target.define_own_property(key, desc))
        described = operations.from_property_descriptor(desc)
        result = yield trap.call(handler, [target, key, described])
        if not conversions.to_boolean(result):
            return False
        current = yield target.get_own_property(key)
        extensible = yield target.is_extensible()
        fixing = desc.configurable is False
        if current is None:
            if not extensible:
                raise throw_type_error(
                    "Cannot add a property to a non-extensible target"
                )
            if fixing:
                raise throw_type_error(
                    "Cannot define a non-configurable property the target lacks"
                )
            return True
        if not validate_and_apply_property_descriptor(
            None, key, extensible, desc, current
        ):
            raise throw_type_error("'defineProperty' is incompatible with the target")
        if fixing and current.configurable:
            raise throw_type_error("Cannot make a property non-configurable")
        if (
            current.is_data()
            and not current.configurable
            and current.writable
            and desc.writable is False
        ):
            raise throw_type_error("Cannot make a property non-writable")
        return True

    def has_property(self, key: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "has")
        if trap is Undefined:
            return (yield target.has_property(key))
        result = conversions.to_boolean((yield trap.call(handler, [target, key])))
        if not result:
            current = yield target.get_own_property(key)
            if current is not None:
                if not current.configurable:
                    raise throw_type_error(
                        "A non-configurable property cannot be hidden"
                    )
                if not (yield target.is_extensible()):
                    raise throw_type_error(
                        "A property of a non-extensible target cannot be hidden"
                    )
        return result

    def get(self, key: Any, receiver: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "get")
        if trap is Undefined:
            return (yield target.get(key, receiver))
        value = yield trap.call(handler, [target, key, receiver])
        current = yield target.get_own_property(key)
        if current is not None and not current.configurable:
            if current.is_data():
                if not current.writable and not comparison.same_value(
                    value, current.value
                ):
                    raise throw_type_error(
                        "'get' differs from a read-only property of the target"
                    )
            elif current.get is Undefined and value is not Undefined:
                raise throw_type_error("'get' of a property without a getter")
        return value

    def set(self, key: Any, value: Any, receiver: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "set")
        if trap is Undefined:
            return (yield target.set(key, value, receiver))
        result = yield trap.call(handler, [target, key, value, receiver])
        if not conversions.to_boolean(result):
            return False
        current = yield target.get_own_property(key)
        if current is not None and not current.configurable:
            if current.is_data():
                if not current.writable and not comparison.same_value(
                    value, current.value
                ):
                    raise throw_type_error(
                        "'set' changed a read-only property of the target"
                    )
            elif current.set is Undefined:
                raise throw_type_error("'set' of a property without a setter")
        return True

    def delete(self, key: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "deleteProperty")
        if trap is Undefined:
            return (yield target.delete(key))
        if not conversions.to_boolean((yield trap.call(handler, [target, key]))):
            return False
        current = yield target.get_own_property(key)
        if current is None:
            return True
        if not current.configurable:
            raise throw_type_error("Cannot delete a non-configurable property")
        if not (yield target.is_extensible()):
            raise throw_type_error(
                "Cannot delete a property of a non-extensible target"
            )
        return True

    def own_property_keys(self) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "ownKeys")
        if trap is Undefined:
            return (yield target.own_property_keys())
        array = yield trap.call(handler, [target])
        keys = yield operations.create_list_from_array_like(array, "property-key")
        unchecked = dict.fromkeys(keys)
        if len(unchecked) != len(keys):
            raise throw_type_error("'ownKeys' returned a key twice")
        extensible = yield target.is_extensible()
        fixed: list[str | Symbol] = []
        loose: list[str | Symbol] = []
        for key in (yield target.own_property_keys()):
            current = yield target.get_own_property(key)
            if current is not None and not current.configurable:
                fixed.append(key)
            else:
                loose.append(key)
        if extensible and not fixed:
            return keys
        for key in fixed if extensible else fixed + loose:
            if key not in unchecked:
                raise throw_type_error("'ownKeys' left out a key of the target")
            del unchecked[key]
        if not extensible and unchecked:
            raise throw_type_error("'ownKeys' added keys to a non-extensible target")
        return keys


class CallableProxy(ProxyObject):
    __slots__ = ()
    builtin_tag = "Function"

    def call(self, this: Any, args: list[Any]) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "apply")
        if trap is Undefined:
            return (yield operations.call(target, this, args))
        array = operations.create_array_from_list(args)
        return (yield trap.call(handler, [target, this, array]))


class ConstructorProxy(CallableProxy):
    __slots__ = ()

    def construct(self, args: list[Any], new_target: Any) -> Internal:
        target, handler = self.validate()
        trap = yield operations.get_method(handler, "construct")
        if trap is Undefined:
            return (yield operations.construct(target, args, new_target))
        array = operations.create_array_from_list(args)
        result = yield trap.call(handler, [target, array, new_target])
        if not isinstance(result, JSObject):
            raise throw_type_error("'construct' must return an object")
        return result


def proxy_create(target: Any, handler: Any) -> ProxyObject:
    """``ProxyCreate`` (``sec-proxycreate``)."""
    if not isinstance(target, JSObject) or not isinstance(handler, JSObject):
        raise throw_type_error("Cannot create a proxy with a non-object")
    if target.construct is not None:
        kind: type[ProxyObject] = ConstructorProxy
    elif target.call is not None:
        kind = CallableProxy
    else:
        kind = ProxyObject
    return kind(target, handler)
