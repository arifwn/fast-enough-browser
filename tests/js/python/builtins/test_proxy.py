import pytest

from fastenough import js
from fastenough.js.python.engine import ObjectHandle
from fastenough.js.python.runtime.proxy import proxy_create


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

    def proxy(self, target=None, **traps):
        """A proxy of ``target`` with Python functions as traps."""
        handler = self.object(**{k: self.function(v) for k, v in traps.items()})
        return self("Proxy").construct(target or self.object(), handler)

    def define(self, obj, key, **desc):
        self("Object.defineProperty").call(None, obj, key, self.object(**desc))


@pytest.fixture
def s():
    return Script()


def test_shape(s):
    proxy = s("Proxy")
    assert proxy.get("length") == 2
    assert proxy.get("name") == "Proxy"
    assert proxy.get("prototype") is js.Undefined
    assert s("Proxy.revocable").get("length") == 2
    with pytest.raises(js.ThrownError, match="TypeError"):
        proxy.call(None, s.object(), s.object())


@pytest.mark.parametrize(("target", "handler"), [(1.0, {}), ({}, None), ({}, "h")])
def test_non_objects(s, target, handler):
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Proxy").construct(
            s.object() if target == {} else target,
            s.object() if handler == {} else handler,
        )


def test_empty_handler_forwards_every_operation(s):
    target = s.object(a=1.0)
    proxy = s.proxy(target)
    assert proxy.get("a") == 1.0
    proxy.set("b", 2.0)
    assert target.get("b") == 2.0
    assert proxy.has("a")
    assert proxy.delete("a")
    assert target.keys() == ["b"]
    assert proxy.keys() == ["b"]
    assert s("Object.getPrototypeOf").call(None, proxy) == s("Object.prototype")
    assert s("Reflect.isExtensible").call(None, proxy)
    assert s("Reflect.preventExtensions").call(None, proxy)
    assert not s("Reflect.isExtensible").call(None, target)


def test_traps_get_their_arguments(s):
    seen = []
    target = s.object()

    def get(t, key, receiver):
        seen.append(("get", t == target, key, receiver))
        return 5.0

    def set_(t, key, value, receiver):
        seen.append(("set", t == target, key, value, receiver))
        return True

    def has(t, key):
        seen.append(("has", t == target, key))
        return True

    def delete(t, key):
        seen.append(("delete", t == target, key))
        return True

    proxy = s.proxy(target, get=get, set=set_, has=has, deleteProperty=delete)
    assert proxy.get("x") == 5.0
    proxy.set("y", 1.0)
    assert proxy.has("z")
    assert proxy.delete("w")
    assert seen == [
        ("get", True, "x", proxy),
        ("set", True, "y", 1.0, proxy),
        ("has", True, "z"),
        ("delete", True, "w"),
    ]


def test_handler_getter_runs_before_each_trap(s):
    log = []
    handler = s.object()
    s.define(
        handler,
        "get",
        get=s.function(lambda: log.append("lookup") or js.Undefined),
    )
    proxy = s("Proxy").construct(s.object(a=1.0), handler)
    assert proxy.get("a") == 1.0
    assert log == ["lookup"]


def test_trap_that_is_not_a_function(s):
    proxy = s("Proxy").construct(s.object(), s.object(get=1.0))
    with pytest.raises(js.ThrownError, match="TypeError"):
        proxy.get("x")


def test_trap_throw_propagates(s):
    def boom(*args):
        raise js.RangeError("boom")

    proxy = s.proxy(get=boom)
    with pytest.raises(js.ThrownError, match="boom"):
        proxy.get("x")


def _fixed(s):
    """A target with a non-configurable, non-writable ``a`` and ``b``."""
    target = s.object(free=1.0)
    s.define(target, "a", value=1.0)
    s.define(target, "n", get=s.function(lambda: 1.0))
    return target


def _sealed(s):
    target = s.object(free=1.0)
    s("Object.freeze").call(None, target)
    return target


def _closed(s):
    target = s.object(free=1.0)
    s("Reflect.preventExtensions").call(None, target)
    return target


def _reflect(name, *rest):
    def run(s, proxy):
        return s(f"Reflect.{name}").call(None, proxy, *rest)

    return run


@pytest.mark.parametrize(
    ("target", "trap", "result", "operation"),
    [
        (_fixed, "get", lambda *a: 2.0, _reflect("get", "a")),
        (_fixed, "set", lambda *a: True, _reflect("set", "a", 2.0)),
        (_fixed, "has", lambda *a: False, _reflect("has", "a")),
        (_closed, "has", lambda *a: False, _reflect("has", "free")),
        (_fixed, "deleteProperty", lambda *a: True, _reflect("deleteProperty", "a")),
        (
            _closed,
            "deleteProperty",
            lambda *a: True,
            _reflect("deleteProperty", "free"),
        ),
        (_fixed, "ownKeys", lambda *a: [], _reflect("ownKeys")),
        (_closed, "preventExtensions", lambda *a: True, None),
        (_closed, "isExtensible", lambda *a: True, _reflect("isExtensible")),
        (_fixed, "isExtensible", lambda *a: False, _reflect("isExtensible")),
    ],
)
def test_invariants(s, target, trap, result, operation):
    made = target(s)
    if trap == "ownKeys":
        result = lambda *a: s.array()
    if operation is None:
        made = s.object()
        operation = _reflect("preventExtensions")
    proxy = s.proxy(made, **{trap: result})
    with pytest.raises(js.ThrownError, match="TypeError"):
        operation(s, proxy)


@pytest.mark.parametrize(
    "keys",
    [("a", "a"), (1.0,), ("a", "b", "extra")],
    ids=["duplicate", "not a key", "extra on non-extensible"],
)
def test_own_keys_results(s, keys):
    target = s.object(a=1.0, b=2.0)
    s("Reflect.preventExtensions").call(None, target)
    proxy = s.proxy(target, ownKeys=lambda t: s.array(*keys))
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Reflect.ownKeys").call(None, proxy)


def test_own_keys_reordered(s):
    target = s.object(a=1.0, b=2.0)
    proxy = s.proxy(target, ownKeys=lambda t: s.array("b", "a", "c"))
    assert s.items(s("Reflect.ownKeys").call(None, proxy)) == ["b", "a", "c"]


@pytest.mark.parametrize(
    ("result", "target_desc"),
    [
        (None, {"value": 1.0}),  # hiding a non-configurable property
        ({"value": 1.0, "configurable": False}, {"value": 1.0, "configurable": True}),
        ({"value": 2.0}, {"value": 1.0}),
    ],
)
def test_get_own_property_invariants(s, result, target_desc):
    target = s.object()
    s.define(target, "x", **target_desc)
    described = js.Undefined if result is None else s.object(**result)
    proxy = s.proxy(target, getOwnPropertyDescriptor=lambda t, k: described)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Object.getOwnPropertyDescriptor").call(None, proxy, "x")


def test_get_own_property_completes_the_descriptor(s):
    proxy = s.proxy(
        getOwnPropertyDescriptor=lambda t, k: s.object(value=3.0, configurable=True)
    )
    found = s("Object.getOwnPropertyDescriptor").call(None, proxy, "x")
    assert found.get("value") == 3.0
    assert found.get("writable") is False


def test_define_property_invariants(s):
    target = s.object()
    proxy = s.proxy(target, defineProperty=lambda *a: True)
    define = s("Reflect.defineProperty")
    with pytest.raises(js.ThrownError, match="TypeError"):
        define.call(None, proxy, "x", s.object(configurable=False))
    s("Reflect.preventExtensions").call(None, target)
    with pytest.raises(js.ThrownError, match="TypeError"):
        define.call(None, proxy, "x", s.object(value=1.0))


def test_define_property_false(s):
    proxy = s.proxy(defineProperty=lambda *a: False)
    assert not s("Reflect.defineProperty").call(None, proxy, "x", s.object(value=1.0))
    with pytest.raises(js.ThrownError, match="TypeError"):
        s.define(proxy, "x", value=1.0)


def test_prototype_traps(s):
    other = s.object()
    proxy = s.proxy(getPrototypeOf=lambda t: other)
    assert s("Object.getPrototypeOf").call(None, proxy) == other
    proxy = s.proxy(getPrototypeOf=lambda t: 1.0)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Object.getPrototypeOf").call(None, proxy)
    closed = _closed(s)
    for trap, operation in (
        ({"getPrototypeOf": lambda t: other}, _reflect("getPrototypeOf")),
        ({"setPrototypeOf": lambda t, p: True}, _reflect("setPrototypeOf", other)),
    ):
        with pytest.raises(js.ThrownError, match="TypeError"):
            operation(s, s.proxy(closed, **trap))


def test_callable_and_constructor(s):
    function = s.function(lambda x=0.0: x + 1)
    proxy = s("Proxy").construct(function, s.object())
    assert proxy.is_callable
    assert proxy.call(None, 1.0) == 2.0
    assert not s.proxy().is_callable
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Reflect.construct").call(None, proxy, s.array())


def test_apply_and_construct_traps(s):
    seen = []

    def apply(target, this, args):
        seen.append((this, s.items(args)))
        return 7.0

    def construct(target, args, new_target):
        seen.append((s.items(args), new_target))
        return s.object(made=True)

    ctor = s("Proxy").construct(
        s("Array"), s.object(apply=s.function(apply), construct=s.function(construct))
    )
    assert ctor.call("this", 1.0) == 7.0
    assert ctor.construct(2.0).get("made") is True
    assert seen == [("this", [1.0]), ([2.0], ctor)]


def test_construct_trap_must_return_an_object(s):
    ctor = s("Proxy").construct(
        s("Array"), s.object(construct=s.function(lambda *a: 1.0))
    )
    with pytest.raises(js.ThrownError, match="TypeError"):
        ctor.construct()


def test_construct_uses_the_target(s):
    proxy = s("Proxy").construct(s("Array"), s.object())
    assert s.items(proxy.construct(1.0, 2.0)) == [1.0, 2.0]


def test_revocation(s):
    made = s("Proxy.revocable").call(None, s.function(lambda: 1.0), s.object())
    proxy, revoke = made.get("proxy"), made.get("revoke")
    assert revoke.get("name") == ""
    assert revoke.get("length") == 0
    assert proxy.call(None) == 1.0
    assert revoke.call(None) is js.Undefined
    assert revoke.call(None) is js.Undefined
    assert proxy.is_callable
    for operation in (
        lambda: proxy.get("x"),
        lambda: proxy.set("x", 1.0),
        lambda: proxy.has("x"),
        lambda: proxy.delete("x"),
        proxy.keys,
        lambda: proxy.call(None),
        lambda: s("Object.getPrototypeOf").call(None, proxy),
        lambda: s("Array.isArray").call(None, proxy),
    ):
        with pytest.raises(js.ThrownError, match="revoked"):
            operation()


def test_trap_that_revokes_during_its_lookup(s):
    made = s("Proxy.revocable")
    handler = s.object()
    target = s.object(a=1.0)
    revocable = made.call(None, target, handler)

    def lookup():
        revocable.get("revoke").call(None)
        return js.Undefined

    s.define(handler, "get", get=s.function(lookup))
    assert revocable.get("proxy").get("a") == 1.0


def test_is_array_sees_through_proxies(s):
    proxy = s.proxy(s.array(1.0))
    assert s("Array.isArray").call(None, proxy)
    assert s("Array.isArray").call(None, s.proxy(proxy))
    assert not s("Array.isArray").call(None, s.proxy())
    to_string = s("Object.prototype.toString")
    assert to_string.call(proxy) == "[object Array]"
    assert to_string.call(s.proxy()) == "[object Object]"
    assert to_string.call(s.proxy(s("Array"))) == "[object Function]"
    mapped = s("Array.prototype.map").call(proxy, s.function(lambda x, *a: x * 2))
    assert s.items(mapped) == [2.0]


def _chain(s, target, length):
    handler = s.object()._object
    link = target._object
    for _ in range(length):
        link = proxy_create(link, handler)
    return ObjectHandle(link, target._realm)


@pytest.mark.slow
def test_long_chain_of_proxies(s):
    target = s.object(a=1.0)
    proxy = _chain(s, target, 100_000)
    assert proxy.get("a") == 1.0
    proxy.set("b", 2.0)
    assert target.get("b") == 2.0
    assert not s("Array.isArray").call(None, proxy)


def test_long_chain_is_stopped(s):
    s = Script(steps=1000)
    proxy = _chain(s, s.object(), 100_000)
    with pytest.raises(js.Terminated):
        proxy.get("a")
    with pytest.raises(js.Terminated):
        s("Array.isArray").call(None, proxy)


def test_proxy_in_its_own_prototype_chain_is_stopped(s):
    s = Script(steps=10_000)
    target = s.object()
    s("Object.setPrototypeOf").call(
        None, target, s("Proxy").construct(target, s.object())
    )
    with pytest.raises(js.Terminated):
        target.get("missing")


def test_interrupt_in_a_trap_loop(s):
    s = Script()

    def get(*args):
        s.agent.interrupt()
        return 1.0

    proxy = s.proxy(get=get)
    with pytest.raises(js.Terminated):
        proxy.get("x")
