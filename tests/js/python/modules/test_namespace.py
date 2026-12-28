"""The internal methods of module namespace objects."""

from __future__ import annotations

import pytest

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.symbols import TO_STRING_TAG


@pytest.fixture
def setup(make_loader):
    loader = make_loader(
        {"main": "export let b, a; export let z9, _1; export default 1;"}
    )
    module = loader.linked()
    return loader, module, loader.namespace(module)


def call(loader, steps):
    return loader.agent.run(steps, realm=loader.realm)


def initialize(module, name, value):
    module.environment.bindings[name].value = value


def test_keys_are_sorted_and_end_with_the_tag(setup):
    loader, _, ns = setup
    keys = call(loader, ns.own_property_keys())
    assert keys == ["_1", "a", "b", "default", "z9", TO_STRING_TAG]
    assert loader.namespace(setup[1]) is ns


def test_the_tag(setup):
    loader, _, ns = setup
    prop = call(loader, ns.get_own_property(TO_STRING_TAG))
    assert (prop.value, prop.writable, prop.enumerable, prop.configurable) == (
        "Module",
        False,
        False,
        False,
    )


def test_uninitialized_bindings_throw(setup, describe):
    loader, _, ns = setup
    for operation in (ns.get("a", ns), ns.get_own_property("a")):
        with pytest.raises(JSThrow) as caught:
            call(loader, operation)
        assert describe(caught.value) == (
            "ReferenceError: Cannot access 'a' before initialization"
        )
    with pytest.raises(JSThrow) as caught:
        call(loader, ns.get("default", ns))
    assert "Cannot access 'default'" in describe(caught.value)
    assert call(loader, ns.has_property("a")) is True


def test_values_are_live(setup):
    loader, module, ns = setup
    initialize(module, "a", 1.0)
    assert call(loader, ns.get("a", ns)) == 1.0
    initialize(module, "a", 2.0)
    prop = call(loader, ns.get_own_property("a"))
    assert (prop.value, prop.writable, prop.enumerable, prop.configurable) == (
        2.0,
        True,
        True,
        False,
    )
    assert call(loader, ns.get("nothing", ns)) is Undefined


def test_it_cannot_be_changed(setup):
    loader, module, ns = setup
    initialize(module, "a", 1.0)
    assert call(loader, ns.set("a", 2.0, ns)) is False
    assert call(loader, ns.set("new", 2.0, ns)) is False
    assert call(loader, ns.delete("a")) is False
    assert call(loader, ns.delete("nothing")) is True
    assert call(loader, ns.delete(TO_STRING_TAG)) is False
    assert call(loader, ns.get_prototype_of()) is Null
    assert call(loader, ns.set_prototype_of(Null)) is True
    assert call(loader, ns.set_prototype_of(ns)) is False
    assert call(loader, ns.is_extensible()) is False
    assert call(loader, ns.prevent_extensions()) is True


@pytest.mark.parametrize(
    ("desc", "expected"),
    [
        (PropertyDescriptor(1.0), True),
        (PropertyDescriptor(2.0), False),
        (PropertyDescriptor(1.0, True, True, False), True),
        (PropertyDescriptor(writable=False), False),
        (PropertyDescriptor(enumerable=False), False),
        (PropertyDescriptor(configurable=True), False),
        (PropertyDescriptor(get=Undefined), False),
    ],
)
def test_define_own_property(setup, desc, expected):
    loader, module, ns = setup
    initialize(module, "a", 1.0)
    assert call(loader, ns.define_own_property("a", desc)) is expected
    assert call(loader, ns.define_own_property("nothing", desc)) is False
