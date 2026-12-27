import gc

import pytest

from fastenough import js


class Script:
    def __init__(self, **limits):
        self.agent = js.get_engine("python").create_agent(limits=js.Limits(**limits))
        self.realm = self.agent.create_realm()

    def __call__(self, path):
        value = self.realm.global_object
        for name in path.split("."):
            value = value.get(name)
        return value

    def function(self, fn, **kwargs):
        return self.realm.host_function(fn, **kwargs)

    def object(self, **properties):
        made = self("Object.create").call(None, self("Object.prototype"))
        for key, value in properties.items():
            made.set(key, value)
        return made

    def array(self, *items):
        return self("Array.of").call(None, *items)

    def items(self, array):
        return [array.get(i) for i in range(int(array.get("length")))]

    def symbol(self, name):
        return self("Symbol").get(name)

    def drain(self, iterator):
        """The values an iterator gives."""
        found = []
        while not (step := iterator.get("next").call(iterator)).get("done"):
            found.append(step.get("value"))
        return found

    def iterable(self, values, closed=None):
        """An iterable of ``values`` that records its closing in ``closed``."""
        rest = list(values)

        def next_step():
            done = not rest
            value = js.Undefined if done else rest.pop(0)
            return self.object(done=done, value=value)

        def close():
            if closed is not None:
                closed.append(True)
            return self.object()

        iterator = self.object()
        iterator.set("next", self.function(next_step))
        iterator.set("return", self.function(close))
        made = self.object()
        made.set(self.symbol("iterator"), self.function(lambda: iterator))
        return made


@pytest.fixture
def s():
    return Script()


def call(obj, name, *args):
    return obj.get(name).call(obj, *args)


@pytest.mark.parametrize(
    ("path", "name", "length"),
    [
        ("WeakMap", "WeakMap", 0),
        ("WeakSet", "WeakSet", 0),
        ("WeakRef", "WeakRef", 1),
        ("FinalizationRegistry", "FinalizationRegistry", 1),
        ("WeakMap.prototype.set", "set", 2),
        ("WeakMap.prototype.get", "get", 1),
        ("WeakSet.prototype.add", "add", 1),
        ("WeakRef.prototype.deref", "deref", 0),
        ("FinalizationRegistry.prototype.register", "register", 2),
        ("FinalizationRegistry.prototype.unregister", "unregister", 1),
    ],
)
def test_shape(s, path, name, length):
    function = s(path)
    assert (function.get("name"), function.get("length")) == (name, length)


@pytest.mark.parametrize(
    "name", ["WeakMap", "WeakSet", "WeakRef", "FinalizationRegistry"]
)
def test_needs_new_and_has_a_tag(s, name):
    with pytest.raises(js.ThrownError, match="TypeError"):
        s(name).call(None, s.object())
    made = s(name).construct(
        *([s.object()] if name == "WeakRef" else [])
        + ([s("isNaN")] if name == "FinalizationRegistry" else [])
    )
    assert s("Object.prototype.toString").call(made) == f"[object {name}]"


def test_weak_map(s):
    key, symbol = s.object(), s("Symbol").call(None, "k")
    made = s("WeakMap").construct(s.array(s.array(key, 1.0)))
    assert call(made, "get", key) == 1.0
    assert call(made, "set", symbol, 2.0) == made
    assert call(made, "get", symbol) == 2.0
    assert call(made, "has", key)
    assert call(made, "delete", key)
    assert not call(made, "delete", key)
    assert call(made, "get", key) is js.Undefined
    assert not call(made, "has", "a string")
    assert call(made, "get", 1.0) is js.Undefined
    assert not call(made, "delete", js.Null)


def test_weak_set(s):
    value = s.object()
    made = s("WeakSet").construct(s.array(value))
    assert call(made, "has", value)
    assert call(made, "add", value) == made
    assert call(made, "delete", value)
    assert not call(made, "has", value)
    assert not call(made, "has", 1.0)


@pytest.mark.parametrize("value", [1.0, "a", True, js.Null, js.Undefined])
def test_primitives_cannot_be_held_weakly(s, value):
    for operation in (
        lambda: call(s("WeakMap").construct(), "set", value, 1.0),
        lambda: call(s("WeakSet").construct(), "add", value),
        lambda: s("WeakRef").construct(value),
        lambda: call(
            s("FinalizationRegistry").construct(s("isNaN")), "register", value
        ),
    ):
        with pytest.raises(js.ThrownError, match="TypeError"):
            operation()


def test_symbols(s):
    registered = s("Symbol.for").call(None, "r")
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("WeakRef").construct(registered)
    well_known = s("Symbol.iterator")
    assert call(s("WeakRef").construct(well_known), "deref") == well_known


def test_entries_of_collected_keys_are_dropped(s):
    made = s("WeakMap").construct()
    call(made, "set", s.object(), 1.0)
    gc.collect()
    assert len(made._object.table.objects) == 0


def test_weak_ref(s):
    target = s.object()
    assert call(s("WeakRef").construct(target), "deref") == target
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("WeakRef.prototype.deref").call(s.object())


def test_finalization_registry(s):
    registry = s("FinalizationRegistry").construct(s("isNaN"))
    target, token = s.object(), s.object()
    assert call(registry, "register", target, 1.0, token) is js.Undefined
    assert call(registry, "unregister", token) is True
    assert call(registry, "unregister", token) is False
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(registry, "register", target, target)
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(registry, "register", target, 1.0, "token")
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(registry, "unregister", 1.0)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("FinalizationRegistry").construct(1.0)


def test_a_throwing_adder_closes_the_iterator(s):
    closed = []
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("WeakSet").construct(s.iterable([1.0], closed))
    assert closed == [True]


@pytest.mark.parametrize("name", ["WeakMap", "WeakSet"])
def test_an_endless_iterable_is_stopped(name):
    s = Script(steps=1000)
    value = s.array(s.object(), 1.0)
    iterator = s.object()
    iterator.set("next", s.function(lambda: s.object(value=value)))
    endless = s.object()
    endless.set(s.symbol("iterator"), s.function(lambda: iterator))
    with pytest.raises(js.Terminated):
        s(name).construct(endless)
