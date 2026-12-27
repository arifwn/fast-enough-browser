from __future__ import annotations

import math

import pytest

from fastenough import js

U = js.Undefined


def obj(s, name):
    return s(f"Object.{name}")


def test_define_properties(s):
    made = s.object()
    spec = s.object(a=s.object(value=1.0, enumerable=True))
    assert obj(s, "defineProperties").call(None, made, spec) == made
    assert made.get("a") == 1.0
    with pytest.raises(js.ThrownError, match="TypeError"):
        obj(s, "defineProperties").call(None, 1.0, spec)
    with pytest.raises(js.ThrownError, match="TypeError"):
        obj(s, "defineProperties").call(None, made, js.Null)


def test_descriptors_and_symbols(s):
    symbol = s("Symbol").call(None, "s")
    made = s.object(a=1.0)
    made.set(symbol, 2.0)
    found = obj(s, "getOwnPropertyDescriptors").call(None, made)
    assert found.get("a").get("value") == 1.0
    assert found.get(symbol).get("writable") is True
    symbols = obj(s, "getOwnPropertySymbols").call(None, made)
    assert s.items(symbols) == [symbol]
    assert s.items(obj(s, "getOwnPropertySymbols").call(None, "ab")) == []


def test_from_entries(s):
    entries = s.array(s.array("a", 1), s.array(2, "b"), s.array("a", 3))
    made = obj(s, "fromEntries").call(None, entries)
    assert made.keys() == ["2", "a"]
    assert (made.get("a"), made.get("2")) == (3.0, "b")
    for bad in (U, js.Null, 1.0, s.array("ab")):
        with pytest.raises(js.ThrownError, match="TypeError"):
            obj(s, "fromEntries").call(None, bad)


def test_from_entries_closes_the_iterator(s):
    log = []
    entry = s.object()
    s.accessor(entry, "0", get=s.throwing().call)

    def return_(*args):
        log.append("return")
        return s.object()

    iterator = s.object(
        next=s.function(lambda: s.object(done=False, value=entry)),
        **{"return": s.function(return_)},
    )
    iterable = s.object()
    iterable.set(s("Symbol.iterator"), s.function(lambda: iterator))
    with pytest.raises(js.ThrownError, match="boom"):
        obj(s, "fromEntries").call(None, iterable)
    assert log == ["return"]


def test_group_by(s):
    parity = s.function(lambda v, i: "odd" if v % 2 else "even")
    made = obj(s, "groupBy").call(None, s.array(1, 2, 3, 4), parity)
    assert s("Object.getPrototypeOf").call(None, made) is js.Null
    assert made.keys() == ["odd", "even"]
    assert s.items(made.get("odd")) == [1.0, 3.0]
    with pytest.raises(js.ThrownError, match="TypeError"):
        obj(s, "groupBy").call(None, U, parity)
    with pytest.raises(js.ThrownError, match="TypeError"):
        obj(s, "groupBy").call(None, s.array(), 1.0)
    with pytest.raises(js.ThrownError, match="boom"):
        obj(s, "groupBy").call(None, s.array(1), s.throwing())


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (math.nan, math.nan, True),
        (0.0, -0.0, False),
        (-0.0, -0.0, True),
        ("a", "a", True),
        (1.0, "1", False),
        (U, js.Null, False),
        (js.BigInt(2), js.BigInt(2), True),
    ],
)
def test_is(s, x, y, expected):
    assert obj(s, "is").call(None, x, y) is expected


def test_has_own(s):
    made = s.object(a=1.0)
    assert obj(s, "hasOwn").call(None, made, "a") is True
    assert obj(s, "hasOwn").call(None, made, "toString") is False
    assert obj(s, "hasOwn").call(None, "ab", 1.0) is True
    log = []
    with pytest.raises(js.ThrownError, match="TypeError"):
        obj(s, "hasOwn").call(None, js.Null, s.logger(log, "key", "a", "toString"))
    assert log == []


def test_integrity(s):
    made = s.object(a=1.0)
    assert obj(s, "isExtensible").call(None, made) is True
    assert obj(s, "isSealed").call(None, made) is False
    assert obj(s, "seal").call(None, made) == made
    assert obj(s, "isSealed").call(None, made) is True
    assert obj(s, "isFrozen").call(None, made) is False
    made.set("a", 2.0)
    with pytest.raises(js.ThrownError, match="TypeError"):
        made.set("b", 1.0)
    other = s.object()
    assert obj(s, "preventExtensions").call(None, other) == other
    assert obj(s, "isExtensible").call(None, other) is False
    for name, expected in (
        ("seal", 1.0),
        ("preventExtensions", 1.0),
        ("isSealed", True),
        ("isExtensible", False),
    ):
        assert obj(s, name).call(None, 1.0) == expected


def test_proto_accessor(s):
    prototype = s("Object.prototype")
    descriptor = obj(s, "getOwnPropertyDescriptor").call(None, prototype, "__proto__")
    get, set_ = descriptor.get("get"), descriptor.get("set")
    base = s.object(x=1.0)
    made = s.object()
    assert set_.call(made, base) is U
    assert get.call(made) == base
    assert made.get("x") == 1.0
    assert set_.call(made, 5.0) is U
    assert get.call(made) == base
    assert set_.call(5.0, base) is U
    assert get.call(5.0) == s("Number.prototype")
    for this in (U, js.Null):
        with pytest.raises(js.ThrownError, match="TypeError"):
            set_.call(this, base)
    with pytest.raises(js.ThrownError, match="TypeError"):
        set_.call(base, made)  # a cycle


def test_define_and_lookup_accessors(s):
    made = s.object()
    getter = s.function(lambda: 1.0)
    setter = s.function(lambda v: None)
    s("Object.prototype.__defineGetter__").call(made, "a", getter)
    s("Object.prototype.__defineSetter__").call(made, "a", setter)
    assert made.get("a") == 1.0
    assert made.keys() == ["a"]
    child = s("Object.create").call(None, made)
    assert s("Object.prototype.__lookupGetter__").call(child, "a") == getter
    assert s("Object.prototype.__lookupSetter__").call(child, "a") == setter
    assert s("Object.prototype.__lookupGetter__").call(child, "b") is U
    child.set("c", 1.0)
    assert s("Object.prototype.__lookupGetter__").call(child, "c") is U
    for name in ("__defineGetter__", "__defineSetter__"):
        log = []
        with pytest.raises(js.ThrownError, match="TypeError"):
            s(f"Object.prototype.{name}").call(
                made, s.logger(log, "key", "a", "toString"), 1.0
            )
        assert log == []


@pytest.mark.parametrize("name", ["fromEntries", "groupBy"])
def test_endless_iteration_can_be_stopped(make, name):
    s = make(steps=20_000)
    entry = s.array("k", "v")
    iterator = s.object(next=s.function(lambda: s.object(done=False, value=entry)))
    iterable = s.object()
    iterable.set(s("Symbol.iterator"), s.function(lambda: iterator))
    with pytest.raises(js.Terminated):
        obj(s, name).call(None, iterable, s.function(lambda *a: "k"))
