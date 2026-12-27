import math

import pytest

from fastenough import js


def data(s, value, **flags):
    """A property descriptor object."""
    return s.object(value=value, **flags)


def descriptor(s, obj, key):
    found = s("Object.getOwnPropertyDescriptor").call(None, obj, key)
    if found is js.Undefined:
        return None
    return {name: found.get(name) for name in found.keys()}  # noqa: SIM118


def test_keys_values_entries(s):
    made = s.object(b=1.0, a=2.0)
    made.set("10", 3.0)
    made.set("2", 4.0)
    assert s.items(s("Object.keys").call(None, made)) == ["2", "10", "b", "a"]
    assert s.items(s("Object.values").call(None, made)) == [4.0, 3.0, 1.0, 2.0]
    entries = s.items(s("Object.entries").call(None, made))
    assert [s.items(e) for e in entries][:2] == [["2", 4.0], ["10", 3.0]]
    assert s.items(s("Object.keys").call(None, "ab")) == ["0", "1"]
    for value in (js.Null, js.Undefined):
        with pytest.raises(js.ThrownError, match="TypeError"):
            s("Object.keys").call(None, value)


def test_prototypes(s):
    base = s.object(shared=1.0)
    child = s("Object.create").call(None, base)
    assert child.get("shared") == 1.0
    assert s("Object.getPrototypeOf").call(None, child) == base
    assert s("Object.prototype.isPrototypeOf").call(base, child)
    assert not s("Object.prototype.isPrototypeOf").call(child, base)
    assert s("Object.setPrototypeOf").call(None, child, js.Null) == child
    assert s("Object.getPrototypeOf").call(None, child) is js.Null
    number_prototype = s("Object.getPrototypeOf").call(None, 1.0)
    assert s("Object.getPrototypeOf").call(None, 2.0) == number_prototype
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Object.setPrototypeOf").call(None, base, s("Object.create").call(None, base))
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Object.create").call(None, 1.0)


def test_create_with_properties(s):
    made = s("Object.create").call(
        None, js.Null, s.object(a=data(s, 1.0, enumerable=True))
    )
    assert made.keys() == ["a"]
    assert made.get("a") == 1.0


def test_define_and_describe(s):
    made = s.object()
    define = s("Object.defineProperty")
    assert define.call(None, made, "x", data(s, 1.0)) == made
    assert descriptor(s, made, "x") == {
        "value": 1.0,
        "writable": False,
        "enumerable": False,
        "configurable": False,
    }
    assert descriptor(s, made, "y") is None
    assert made.keys() == []
    assert s.items(s("Object.getOwnPropertyNames").call(None, made)) == ["x"]
    with pytest.raises(js.ThrownError, match="TypeError"):
        define.call(None, made, "x", data(s, 2.0))
    with pytest.raises(js.ThrownError, match="TypeError"):
        define.call(None, 1.0, "x", data(s, 2.0))
    with pytest.raises(js.ThrownError, match="TypeError"):
        define.call(None, made, "z", s.object(value=1.0, get=s("isNaN")))
    getter = s.function(lambda: 42.0)
    define.call(None, made, "g", s.object(get=getter))
    assert made.get("g") == 42.0
    assert descriptor(s, made, "g")["get"] == getter


def test_freeze(s):
    made = s.object(a=1.0)
    frozen = s("Object.isFrozen")
    assert not frozen.call(None, made)
    assert frozen.call(None, 1.0)
    assert s("Object.freeze").call(None, made) == made
    assert frozen.call(None, made)
    with pytest.raises(js.ThrownError, match="TypeError"):
        made.set("a", 2.0)
    assert s("Object.freeze").call(None, "text") == "text"


def test_assign(s):
    log = []
    target = s.object()
    setter = s.function(lambda value: log.append(value))
    s("Object.defineProperty").call(None, target, "a", s.object(set=setter))
    source = s.object(a=1.0, b=2.0)
    result = s("Object.assign").call(None, target, js.Null, source, "xy")
    assert result == target
    assert log == [1.0]
    assert (target.get("b"), target.get("0"), target.get("1")) == (2.0, "x", "y")


def test_object_prototype(s):
    made = s.object(a=1.0)
    assert s("Object.prototype.hasOwnProperty").call(made, "a")
    assert not s("Object.prototype.hasOwnProperty").call(made, "toString")
    assert s("Object.prototype.propertyIsEnumerable").call(made, "a")
    assert not s("Object.prototype.propertyIsEnumerable").call(made, "b")
    assert s("Object.prototype.valueOf").call(made) == made
    assert s("Object.prototype.toLocaleString").call(made) == "[object Object]"


@pytest.mark.parametrize(
    ("path", "tag"),
    [
        ("Object", "Function"),
        ("Array.prototype", "Array"),
        ("Error.prototype", "Object"),
    ],
)
def test_to_string_tags(s, path, tag):
    to_string = s("Object.prototype.toString")
    assert to_string.call(s(path)) == f"[object {tag}]"


@pytest.mark.parametrize(
    ("value", "tag"),
    [
        (js.Undefined, "Undefined"),
        (js.Null, "Null"),
        (1.0, "Number"),
        ("s", "String"),
        (True, "Boolean"),
        (js.BigInt(1), "Object"),
    ],
)
def test_to_string_of_primitives(s, value, tag):
    assert s("Object.prototype.toString").call(value) == f"[object {tag}]"


def test_to_string_of_errors(s):
    error = s("Error").construct()
    assert s("Object.prototype.toString").call(error) == "[object Error]"


def test_function_call_and_apply(s):
    seen = []
    function = s.function(lambda *args: seen.append(args))
    s("Function.prototype.call").call(function, js.Null, 1.0, 2.0)
    s("Function.prototype.apply").call(function, js.Null, s.array(3.0, 4.0))
    s("Function.prototype.apply").call(function, js.Null)
    assert seen == [(1.0, 2.0), (3.0, 4.0), ()]
    for path in ("call", "apply", "bind"):
        with pytest.raises(js.ThrownError, match="TypeError"):
            s(f"Function.prototype.{path}").call(s.object())
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Function.prototype.apply").call(function, js.Null, 1.0)
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("Function.prototype.apply").call(function, js.Null, s.object(length=1e9))


def test_bind(s):
    seen = []

    def target(a, b, c):
        seen.append((a, b, c))

    function = s.function(target, length=3)
    bound = s("Function.prototype.bind").call(function, js.Null, "a")
    assert (bound.get("name"), bound.get("length")) == ("bound target", 2.0)
    bound.call(None, "b", "c")
    assert seen == [("a", "b", "c")]
    again = s("Function.prototype.bind").call(bound, js.Null, "b", "c", "d")
    assert (again.get("name"), again.get("length")) == ("bound bound target", 0.0)
    error = s("Function.prototype.bind").call(s("Error"), js.Null, "msg")
    assert error.construct().get("message") == "msg"


def test_is_array_and_of(s):
    assert s("Array.isArray").call(None, s.array())
    assert s("Array.isArray").call(None, s("Array.prototype"))
    assert not s("Array.isArray").call(None, s.object(length=0.0))
    assert s.items(s.array(1.0, 2.0)) == [1.0, 2.0]


def test_array_constructor(s):
    assert s("Array").call(None, 2.0).get("length") == 2.0
    assert s.items(s("Array").construct("a", "b")) == ["a", "b"]
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("Array").call(None, -1.0)


def test_push_and_pop(s):
    array = s.array()
    assert s("Array.prototype.push").call(array, 1.0, 2.0) == 2.0
    assert s("Array.prototype.pop").call(array) == 2.0
    assert s.items(array) == [1.0]
    s("Array.prototype.pop").call(array)
    assert s("Array.prototype.pop").call(array) is js.Undefined
    like = s.object()
    assert s("Array.prototype.push").call(like, "x") == 1.0
    assert (like.get("0"), like.get("length")) == ("x", 1.0)
    like.set("length", 2.0**53 - 1)
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Array.prototype.push").call(like, "y")


def test_map_and_for_each(s):
    array = s("Array").call(None, 3.0)
    array.set(0, 1.0)
    array.set(2, 3.0)
    seen = []

    def double(value, index, of):
        seen.append((value, index, of == array))
        return value * 2

    result = s("Array.prototype.map").call(array, s.function(double))
    assert result.keys() == ["0", "2"]
    assert result.get("length") == 3.0
    assert seen == [(1.0, 0.0, True), (3.0, 2.0, True)]
    s("Array.prototype.forEach").call(array, s.function(double))
    assert len(seen) == 4
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Array.prototype.map").call(array, 1.0)


def test_this_argument_reaches_js_functions(s):
    # A bound function sees the ``this`` it was bound with, not map's.
    seen = []
    function = s.function(lambda *a: seen.append(a[0]))
    bound = s("Function.prototype.bind").call(function, js.Null)
    s("Array.prototype.forEach").call(s.array("x"), bound, "this")
    assert seen == ["x"]


def test_a_callback_that_throws(s):
    def callback(value, index, array):
        if index == 1:
            raise js.RangeError("stop")
        return value

    calls = s.function(callback)
    with pytest.raises(js.ThrownError, match="RangeError: stop"):
        s("Array.prototype.map").call(s.array(1.0, 2.0, 3.0), calls)


def test_a_getter_that_throws_during_map(s):
    array = s.array(1.0, 2.0)

    def getter():
        raise js.TypeError("from the getter")

    s("Object.defineProperty").call(None, array, "1", s.object(get=s.function(getter)))
    seen = []
    with pytest.raises(js.ThrownError, match="from the getter"):
        s("Array.prototype.map").call(array, s.function(lambda *a: seen.append(a[0])))
    assert seen == [1.0]


def test_filter_index_of_includes(s):
    array = s.array(1.0, 2.0, math.nan, 2.0)
    even = s.function(lambda value, *rest: value == 2.0)
    assert s.items(s("Array.prototype.filter").call(array, even)) == [2.0, 2.0]
    index_of = s("Array.prototype.indexOf")
    assert index_of.call(array, 2.0) == 1.0
    assert index_of.call(array, 2.0, 2.0) == 3.0
    assert index_of.call(array, 2.0, -1.0) == 3.0
    assert index_of.call(array, math.nan) == -1.0
    assert index_of.call(array, 1.0, math.inf) == -1.0
    includes = s("Array.prototype.includes")
    assert includes.call(array, math.nan)
    assert not includes.call(array, 1.0, 1.0)
    assert not includes.call(s.array(), js.Undefined)
    assert includes.call(s("Array").call(None, 1.0), js.Undefined)


def test_join_and_to_string(s):
    array = s.array(1.0, js.Null, "x", js.Undefined, s.array(2.0, 3.0))
    assert s("Array.prototype.join").call(array) == "1,,x,,2,3"
    assert s("Array.prototype.join").call(array, "-") == "1--x--2,3"
    assert s("Array.prototype.toString").call(s.array(1.0, 2.0)) == "1,2"
    assert s("Array.prototype.toString").call(s.object()) == "[object Object]"
    with pytest.raises(js.ThrownError, match="RangeError"):
        s("Array.prototype.join").call(s.object(length=2.0**40), "x" * 100_000)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((), [0, 1, 2, 3]),
        ((1.0,), [1, 2, 3]),
        ((-2.0,), [2, 3]),
        ((1.0, -1.0), [1, 2]),
        ((3.0, 1.0), []),
        ((0.0, js.Undefined), [0, 1, 2, 3]),
    ],
)
def test_slice(s, args, expected):
    array = s.array(0, 1, 2, 3)
    assert s.items(s("Array.prototype.slice").call(array, *args)) == expected


def test_species(s):
    made = []

    def species(*args):
        made.append(args)

    array = s.array(1.0)
    array.set("constructor", 1.0)
    # A constructor that is not an object is refused.
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Array.prototype.map").call(array, s.function(species))
    array.set("constructor", js.Undefined)
    result = s("Array.prototype.slice").call(array)
    assert s("Array.isArray").call(None, result)
    assert made == []


def test_array_iteration_and_aggregate_error(s):
    iterator = s("Array.prototype.values").call(s.array("a", "b"))
    step = s("Array.prototype.values").call(s.array()).get("next")
    results = []
    while not (result := iterator.get("next").call(iterator)).get("done"):
        results.append(result.get("value"))
    assert results == ["a", "b"]
    assert iterator.get("next").call(iterator).get("done")
    with pytest.raises(js.ThrownError, match="TypeError"):
        step.call(s.object())
    aggregate = s("AggregateError").construct(s.array(1.0, 2.0), "all failed")
    assert aggregate.get("message") == "all failed"
    assert s.items(aggregate.get("errors")) == [1.0, 2.0]
    assert "errors" not in aggregate.keys()  # noqa: SIM118
    with pytest.raises(js.ThrownError, match="not iterable"):
        s("AggregateError").construct(s.object())


@pytest.mark.parametrize(
    "name",
    [
        "Error",
        "EvalError",
        "RangeError",
        "ReferenceError",
        "SyntaxError",
        "TypeError",
        "URIError",
    ],
)
def test_error_constructors(s, name):
    constructor = s(name)
    for made in (
        constructor.construct("m", s.object(cause="why")),
        constructor.call(None, "m", s.object(cause="why")),
    ):
        assert made.get("message") == "m"
        assert made.get("cause") == "why"
        assert made.get("name") == name
        assert made.keys() == []
        assert s("Error.prototype.toString").call(made) == f"{name}: m"
        assert s("Object.getPrototypeOf").call(None, made) == s(f"{name}.prototype")
    bare = constructor.construct()
    assert not s("Object.prototype.hasOwnProperty").call(bare, "cause")
    assert s("Error.prototype.toString").call(bare) == name


@pytest.mark.parametrize(
    ("name", "message", "expected"),
    [
        (js.Undefined, js.Undefined, "Error"),
        ("", "m", "m"),
        ("N", "", "N"),
        ("", "", ""),
    ],
)
def test_error_to_string(s, name, message, expected):
    made = s.object(name=name, message=message)
    assert s("Error.prototype.toString").call(made) == expected
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Error.prototype.toString").call(1.0)


@pytest.mark.parametrize(
    ("function", "args", "expected"),
    [
        ("isNaN", ("x",), True),
        ("isNaN", ("1",), False),
        ("isFinite", (math.inf,), False),
        ("isFinite", ("12",), True),
        ("parseInt", ("ff", 16.0), 255.0),
        ("parseInt", ("0x1F",), 31.0),
        ("parseInt", (" -12px",), -12.0),
        ("parseFloat", ("3.5e2abc",), 350.0),
    ],
)
def test_global_functions(s, function, args, expected):
    result = s(function).call(None, *args)
    assert result == expected
    assert type(result) is type(expected)


def test_function_constructor_throws(s):
    with pytest.raises(js.ThrownError, match="EvalError"):
        s("Function").call(None, "return 1")


def test_map_of_another_realms_array_stays_in_its_own_realm(s):
    other = s.agent.create_realm()
    foreign = other.global_object.get("Array").get("of").call(None, 1.0)
    identity = s.function(lambda value, *rest: value)
    result = s("Array.prototype.map").call(foreign, identity)
    assert s("Object.getPrototypeOf").call(None, result) == s("Array.prototype")
