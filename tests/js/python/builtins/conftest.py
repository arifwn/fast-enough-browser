"""A realm with shorthands for testing built-ins without evaluation."""

from __future__ import annotations

import pytest

from fastenough import js
from fastenough.js.python.engine import ObjectHandle
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.objects import JSObject


class Script:
    """A realm of the reference engine."""

    def __init__(self, **limits):
        self.agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
        self.errors = []
        self.agent.set_error_reporter(self.errors.append)
        self.realm = self.agent.create_realm()

    def __call__(self, path):
        """The value at a dotted path from the global object."""
        value = self.realm.global_object
        for name in path.split("."):
            value = value.get(name)
        return value

    def do(self, path, this=None, *args):
        """Call the function at ``path``."""
        return self(path).call(this, *args)

    def function(self, fn, **kwargs):
        return self.realm.host_function(fn, **kwargs)

    def array(self, *items):
        return self("Array.of").call(None, *items)

    def object(self, **properties):
        made = self("Object.create").call(None, self("Object.prototype"))
        for key, value in properties.items():
            made.set(key, value)
        return made

    def accessor(self, obj, key, get=None, set=None):
        """Define an accessor from host functions."""
        desc = self.object(configurable=True, enumerable=True)
        if get is not None:
            desc.set("get", self.function(get))
        if set is not None:
            desc.set("set", self.function(set))
        self("Object.defineProperty").call(None, obj, key, desc)

    def logger(self, log, name, value, method="valueOf"):
        """An object whose ``method`` appends ``name`` to ``log``."""

        def run(*args):
            log.append(name)
            return value

        return self.object(**{method: self.function(run)})

    def throwing(self, message="boom"):
        """A function that throws."""

        def run(*args):
            raise js.RangeError(message)

        return self.function(run)

    def items(self, array):
        """The elements of a JS array, as a list."""
        return [array.get(i) for i in range(int(array.get("length")))]


@pytest.fixture
def make():
    return Script


@pytest.fixture
def s():
    return Script()


class LoggingObject(JSObject):
    """An object that records its internal methods, as a Proxy's traps would."""

    __slots__ = ("log",)

    def get_own_property(self, key):
        self.log.append(("getOwnProperty", key))
        return (yield JSObject.get_own_property(self, key))

    def has_property(self, key):
        self.log.append(("has", key))
        return (yield JSObject.has_property(self, key))

    def get(self, key, receiver):
        self.log.append(("get", key))
        return (yield JSObject.get(self, key, receiver))

    def set(self, key, value, receiver):
        self.log.append(("set", key))
        return (yield JSObject.set(self, key, value, receiver))

    def define_own_property(self, key, desc):
        self.log.append(("define", key))
        return (yield JSObject.define_own_property(self, key, desc))

    def delete(self, key):
        self.log.append(("delete", key))
        return (yield JSObject.delete(self, key))


@pytest.fixture
def logging_object():
    """``make(s, log, **properties)``: a handle of a :class:`LoggingObject`."""

    def make(s, log, properties):
        realm = s.realm._realm
        obj = LoggingObject(realm.intrinsics["%Object.prototype%"])
        obj.log = []
        for key, value in properties.items():
            obj.properties[key] = PropertyDescriptor(value, True, True, True)
        obj.log = log
        return ObjectHandle(obj, realm)

    return make
