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


@pytest.fixture
def s():
    return Script()


LENGTHS = {
    "apply": 3,
    "construct": 2,
    "defineProperty": 3,
    "deleteProperty": 2,
    "get": 2,
    "getOwnPropertyDescriptor": 2,
    "getPrototypeOf": 1,
    "has": 2,
    "isExtensible": 1,
    "ownKeys": 1,
    "preventExtensions": 1,
    "set": 3,
    "setPrototypeOf": 2,
}


@pytest.mark.parametrize(("name", "length"), LENGTHS.items())
def test_shape(s, name, length):
    function = s(f"Reflect.{name}")
    assert function.get("length") == length
    assert function.get("name") == name
    with pytest.raises(js.ThrownError, match="TypeError"):
        function.call(None, 1.0, "x")


def test_to_string_tag(s):
    assert s("Object.prototype.toString").call(s("Reflect")) == "[object Reflect]"


def test_apply(s):
    function = s.function(lambda a, b: a - b)
    assert s("Reflect.apply").call(None, function, None, s.array(5.0, 2.0)) == 3.0
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Reflect.apply").call(None, function, None, js.Undefined)


def test_construct(s):
    construct = s("Reflect.construct")
    made = construct.call(None, s("Array"), s.array(1.0, 2.0))
    assert s.items(made) == [1.0, 2.0]
    other = s.function(lambda: None)
    with pytest.raises(js.ThrownError, match="TypeError"):
        construct.call(None, s("Array"), s.array(), other)
    with pytest.raises(js.ThrownError, match="TypeError"):
        construct.call(None, s("Array"), s.array(), js.Undefined)


def test_construct_new_target_gives_the_prototype(s):
    proto = s.object(marker=1.0)
    new_target = s("Function.prototype.bind").call(s("Array"), None)
    s("Object.defineProperty").call(
        None, new_target, "prototype", s.object(value=proto)
    )
    made = s("Reflect.construct").call(None, s("Array"), s.array(), new_target)
    assert made.get("marker") == 1.0


def test_get_and_set_with_a_receiver(s):
    target = s.object()
    other = s.object()
    define = s("Object.defineProperty")
    seen = []

    def setter(value):
        seen.append(value)

    getter = s.function(lambda: 1.0)
    define.call(None, target, "x", s.object(get=getter, set=s.function(setter)))
    assert s("Reflect.get").call(None, target, "x", other) == 1.0
    assert s("Reflect.set").call(None, target, "x", 2.0, other)
    assert seen == [2.0]
    assert s("Reflect.set").call(None, target, "y", 3.0, other)
    assert other.get("y") == 3.0
    assert not target.has("y")
    assert not s("Reflect.set").call(None, target, "y", 3.0, 1.0)


def test_set_on_read_only_returns_false(s):
    target = s.object()
    s("Object.defineProperty").call(None, target, "x", s.object(value=1.0))
    assert not s("Reflect.set").call(None, target, "x", 2.0)
    assert not s("Reflect.deleteProperty").call(None, target, "x")


def test_define_and_describe(s):
    target = s.object()
    assert s("Reflect.defineProperty").call(
        None, target, "x", s.object(value=1.0, enumerable=True)
    )
    found = s("Reflect.getOwnPropertyDescriptor").call(None, target, "x")
    assert found.get("value") == 1.0
    assert s("Reflect.getOwnPropertyDescriptor").call(None, target, "y") is js.Undefined
    assert s.items(s("Reflect.ownKeys").call(None, target)) == ["x"]


def test_has_and_prototypes(s):
    base = s.object(shared=1.0)
    target = s.object()
    assert s("Reflect.setPrototypeOf").call(None, target, base)
    assert s("Reflect.getPrototypeOf").call(None, target) == base
    assert s("Reflect.has").call(None, target, "shared")
    assert not s("Reflect.setPrototypeOf").call(None, base, target)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Reflect.setPrototypeOf").call(None, target, js.Undefined)


def test_own_keys_of_a_long_list_is_stopped():
    s = Script(steps=500)
    get = s.function(lambda t, k, r: 100_000.0 if k == "length" else k)
    listed = s("Proxy").construct(s.object(), s.object(get=get))
    proxy = s("Proxy").construct(
        s.object(), s.object(ownKeys=s.function(lambda t: listed))
    )
    with pytest.raises(js.Terminated):
        s("Reflect.ownKeys").call(None, proxy)
