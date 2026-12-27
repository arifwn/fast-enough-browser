"""A realm with shorthands for testing built-ins without evaluation."""

from __future__ import annotations

import pytest

from fastenough import js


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
