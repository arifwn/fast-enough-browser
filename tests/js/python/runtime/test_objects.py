import pytest

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.exotics import StringObject, array_create
from fastenough.js.python.runtime.functions import (
    bound_function_create,
    create_builtin_function,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import SPECIES, TO_STRING_TAG, Symbol

D = PropertyDescriptor


def new(realm):
    return JSObject(realm.intrinsics["%Object.prototype%"])


def function(realm, behaviour, name="f"):
    return create_builtin_function(behaviour, 0, name, realm=realm)


def test_own_keys_order(realm, run):
    obj = new(realm)
    symbol = Symbol("s")
    for key in ("b", symbol, "10", "01", "2", "-1", "4294967295", "a", "0"):
        run(operations.create_data_property(obj, key, 1.0))
    assert run(obj.own_property_keys()) == [
        "0",
        "2",
        "10",
        "b",
        "01",
        "-1",
        "4294967295",
        "a",
        symbol,
    ]


def test_replacing_a_property_keeps_its_place(realm, run):
    obj = new(realm)
    for key in "abc":
        run(operations.create_data_property(obj, key, 1.0))
    getter = function(realm, lambda t, a, n: 2.0)
    run(obj.define_own_property("a", D(get=getter)))
    assert run(obj.own_property_keys()) == ["a", "b", "c"]


def fields(desc):
    return {
        name: getattr(desc, name)
        for name in ("value", "writable", "enumerable", "configurable", "get", "set")
        if getattr(desc, name) is not None
    }


def test_define_on_a_new_key_fills_defaults(realm, run):
    obj = new(realm)
    assert run(obj.define_own_property("a", D(value=1.0)))
    assert fields(run(obj.get_own_property("a"))) == {
        "value": 1.0,
        "writable": False,
        "enumerable": False,
        "configurable": False,
    }
    assert run(obj.define_own_property("b", D(set=Undefined)))
    assert fields(run(obj.get_own_property("b"))) == {
        "get": Undefined,
        "set": Undefined,
        "enumerable": False,
        "configurable": False,
    }
    assert run(obj.define_own_property("c", D()))
    assert run(obj.get_own_property("c")).value is Undefined


def test_define_on_a_non_extensible_object(realm, run):
    obj = new(realm)
    run(obj.prevent_extensions())
    assert not run(obj.define_own_property("a", D(value=1.0)))


FROZEN = {"value": 1.0, "writable": False, "enumerable": False, "configurable": False}


@pytest.mark.parametrize(
    ("change", "allowed"),
    [
        ({}, True),
        ({"configurable": True}, False),
        ({"configurable": False}, True),
        ({"enumerable": True}, False),
        ({"enumerable": False}, True),
        ({"get": Undefined}, False),
        ({"writable": True}, False),
        ({"writable": False}, True),
        ({"value": 1.0}, True),
        ({"value": 2.0}, False),
    ],
)
def test_frozen_data_property(realm, run, change, allowed):
    obj = new(realm)
    run(obj.define_own_property("a", D(**FROZEN)))
    assert run(obj.define_own_property("a", D(**change))) is allowed
    assert fields(run(obj.get_own_property("a"))) == FROZEN


@pytest.mark.parametrize(
    ("old", "new_value", "allowed"),
    [(float("nan"), float("nan"), True), (0.0, -0.0, False), (-0.0, -0.0, True)],
)
def test_frozen_value_compares_with_same_value(realm, run, old, new_value, allowed):
    obj = new(realm)
    run(obj.define_own_property("a", D(value=old)))
    assert run(obj.define_own_property("a", D(value=new_value))) is allowed


def test_writable_non_configurable_property(realm, run):
    obj = new(realm)
    run(obj.define_own_property("a", D(value=1.0, writable=True)))
    assert run(obj.define_own_property("a", D(value=2.0)))
    assert run(obj.define_own_property("a", D(writable=False)))
    assert not run(obj.define_own_property("a", D(value=3.0)))


def test_frozen_accessor(realm, run):
    obj = new(realm)
    getter = function(realm, lambda t, a, n: 1.0)
    other = function(realm, lambda t, a, n: 1.0)
    run(obj.define_own_property("a", D(get=getter, set=Undefined)))
    assert run(obj.define_own_property("a", D(get=getter, set=Undefined)))
    assert not run(obj.define_own_property("a", D(get=other)))
    assert not run(obj.define_own_property("a", D(set=other)))
    assert not run(obj.define_own_property("a", D(value=1.0)))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"get": Undefined},
            {
                "get": Undefined,
                "set": Undefined,
                "enumerable": True,
                "configurable": True,
            },
        ),
        (
            {"value": 2.0},
            {
                "value": 2.0,
                "writable": True,
                "enumerable": True,
                "configurable": True,
            },
        ),
        (
            {"enumerable": False},
            {
                "value": 1.0,
                "writable": True,
                "enumerable": False,
                "configurable": True,
            },
        ),
    ],
)
def test_configurable_property_changes(realm, run, change, expected):
    obj = new(realm)
    run(operations.create_data_property(obj, "a", 1.0))
    assert run(obj.define_own_property("a", D(**change)))
    assert fields(run(obj.get_own_property("a"))) == expected


def test_accessor_to_data_resets_writable(realm, run):
    obj = new(realm)
    run(obj.define_own_property("a", D(get=Undefined, configurable=True)))
    assert run(obj.define_own_property("a", D(writable=True)))
    prop = run(obj.get_own_property("a"))
    assert prop.value is Undefined
    assert prop.writable is True
    assert prop.configurable is True
    assert prop.enumerable is False


def test_get_own_property_is_a_copy(realm, run):
    obj = new(realm)
    run(operations.create_data_property(obj, "a", 1.0))
    run(obj.get_own_property("a")).value = 2.0
    assert run(obj.get("a", obj)) == 1.0


def test_accessors_run_js_with_the_receiver(realm, run):
    proto = new(realm)
    seen = []

    def getter(this, args, new_target):
        seen.append(this)
        return 5.0

    def setter(this, args, new_target):
        seen.append((this, args[0]))
        return Undefined

    run(
        proto.define_own_property(
            "a", D(get=function(realm, getter), set=function(realm, setter))
        )
    )
    child = JSObject(proto)
    assert run(child.get("a", child)) == 5.0
    assert run(child.set("a", 2.0, child)) is True
    assert seen == [child, (child, 2.0)]
    assert run(child.own_property_keys()) == []


def test_set_follows_the_prototype(realm, run):
    proto = new(realm)
    run(operations.create_data_property(proto, "w", 1.0))
    run(proto.define_own_property("r", D(value=1.0)))
    child = JSObject(proto)
    assert run(child.set("w", 2.0, child)) is True
    assert run(child.get("w", child)) == 2.0
    assert run(proto.get("w", proto)) == 1.0
    assert run(child.set("r", 2.0, child)) is False
    assert run(child.set("x", 2.0, "primitive")) is False
    with pytest.raises(JSThrow):
        run(operations.set(child, "r", 2.0))


def test_has_and_delete(realm, run):
    proto = new(realm)
    run(operations.create_data_property(proto, "a", 1.0))
    child = JSObject(proto)
    assert run(child.has_property("a"))
    assert not run(operations.has_own_property(child, "a"))
    assert run(child.delete("a"))
    assert run(proto.delete("a"))
    assert not run(child.has_property("a"))
    run(proto.define_own_property("b", D(value=1.0)))
    assert not run(proto.delete("b"))


def test_set_prototype_of(realm, run):
    a, b = new(realm), new(realm)
    assert run(a.set_prototype_of(b))
    assert not run(b.set_prototype_of(a))  # a cycle
    assert run(b.set_prototype_of(Null))
    run(b.prevent_extensions())
    assert run(b.set_prototype_of(Null))
    assert not run(b.set_prototype_of(a))
    object_prototype = realm.intrinsics["%Object.prototype%"]
    assert not run(object_prototype.set_prototype_of(a))
    assert run(object_prototype.set_prototype_of(Null))


def lengths(realm, run, *values):
    array = array_create(0)
    for index, value in enumerate(values):
        run(operations.create_data_property(array, str(index), value))
    return array


def test_array_length_grows_and_shrinks(realm, run):
    array = lengths(realm, run, 1.0, 2.0, 3.0)
    assert run(array.get("length", array)) == 3.0
    assert run(operations.create_data_property(array, "9", 4.0))
    assert run(array.get("length", array)) == 10.0
    assert run(array.set("length", 2.0, array))
    assert run(array.own_property_keys()) == ["0", "1", "length"]
    assert run(array.set("length", 4000000000.0, array))
    assert run(array.set("length", 1.0, array))
    assert run(array.own_property_keys()) == ["0", "length"]


@pytest.mark.parametrize("value", [-1.0, 1.5, 4294967296.0, float("nan")])
def test_array_length_range_error(realm, run, value):
    array = lengths(realm, run)
    with pytest.raises(JSThrow):
        run(array.set("length", value, array))


def test_array_length_converts_twice(realm, run):
    calls = []
    obj = new(realm)
    obj.define_hidden(
        "valueOf", function(realm, lambda t, a, n: (calls.append(1), 2.0)[1])
    )
    array = lengths(realm, run, 1.0, 2.0, 3.0)
    assert run(array.define_own_property("length", D(value=obj)))
    assert len(calls) == 2
    assert run(array.get("length", array)) == 2.0


def test_array_length_stops_at_a_non_configurable_index(realm, run):
    array = lengths(realm, run, 1.0, 2.0, 3.0, 4.0)
    run(array.define_own_property("1", D(configurable=False)))
    assert not run(array.define_own_property("length", D(value=0.0, writable=False)))
    assert run(array.own_property_keys()) == ["0", "1", "length"]
    prop = run(array.get_own_property("length"))
    assert (prop.value, prop.writable) == (2.0, False)


def test_read_only_array_length(realm, run):
    array = lengths(realm, run, 1.0)
    run(array.define_own_property("length", D(writable=False)))
    assert not run(operations.create_data_property(array, "1", 2.0))
    assert not run(array.define_own_property("length", D(value=0.0)))
    assert run(operations.create_data_property(array, "0", 2.0))


def test_array_species(realm, run):
    array = lengths(realm, run)
    assert run(operations.array_species_create(array, 2)).builtin_tag == "Array"
    assert (
        run(operations.get(realm.intrinsics["%Array%"], SPECIES))
        is (realm.intrinsics["%Array%"])
    )


def test_string_exotic_object(realm, run):
    string = StringObject(realm.intrinsics["%String.prototype%"], "ab")
    run(operations.create_data_property(string, "5", 1.0))
    run(operations.create_data_property(string, "z", 1.0))
    assert run(string.own_property_keys()) == ["0", "1", "5", "length", "z"]
    assert fields(run(string.get_own_property("0"))) == {
        "value": "a",
        "writable": False,
        "enumerable": True,
        "configurable": False,
    }
    assert not run(string.delete("0"))
    assert not run(string.define_own_property("0", D(value="x")))
    assert run(string.define_own_property("0", D(value="a")))


def test_builtin_function_properties(realm, run):
    f = create_builtin_function(lambda t, a, n: a, 2, Symbol("x"), realm=realm)
    assert run(f.get("name", f)) == "[x]"
    assert run(f.get("length", f)) == 2.0
    assert run(f.call(Undefined, [1.0])) == [1.0]
    assert f.construct is None
    g = create_builtin_function(lambda t, a, n: None, 0, "g", prefix="get", realm=realm)
    assert run(g.get("name", g)) == "get g"


def test_bound_functions(realm, run):
    f = function(realm, lambda this, args, n: [this, *args])
    bound = run(bound_function_create(f, "this", [1.0]))
    assert bound.construct is None
    assert run(bound.call(Undefined, [2.0])) == ["this", 1.0, 2.0]
    error = realm.intrinsics["%Error%"]
    bound_error = run(bound_function_create(error, Undefined, ["message"]))
    made = run(bound_error.construct([], bound_error))
    assert run(made.get("message", made)) == "message"
    assert made.prototype is realm.intrinsics["%Error.prototype%"]


def test_integrity_levels(realm, run):
    obj = new(realm)
    run(operations.create_data_property(obj, "a", 1.0))
    assert not run(operations.test_integrity_level(obj, "sealed"))
    assert run(operations.set_integrity_level(obj, "sealed"))
    assert run(operations.test_integrity_level(obj, "sealed"))
    assert not run(operations.test_integrity_level(obj, "frozen"))
    assert run(operations.set_integrity_level(obj, "frozen"))
    assert run(operations.test_integrity_level(obj, "frozen"))


def test_errors_and_species_constructor(realm, run):
    type_error = realm.intrinsics["%TypeError%"]
    error = run(type_error.construct(["boom"], type_error))
    assert error.prototype is realm.intrinsics["%TypeError.prototype%"]
    assert run(error.get("name", error)) == "TypeError"
    assert run(operations.instanceof_operator(error, realm.intrinsics["%Error%"]))
    options = new(realm)
    run(operations.create_data_property(options, "cause", "why"))
    error = run(type_error.call(Undefined, [Undefined, options]))
    assert run(error.get("cause", error)) == "why"
    assert run(error.own_property_keys()) == ["stack", "cause"]  # as in V8
    obj = new(realm)
    assert run(operations.species_constructor(obj, "default")) == "default"


def test_function_constructor(realm, run):
    function_constructor = realm.intrinsics["%Function%"]
    made = run(function_constructor.construct(["return 1"], function_constructor))
    assert run(made.call(Undefined, [])) == 1.0


def test_array_constructor(realm, run):
    array = realm.intrinsics["%Array%"]
    made = run(array.call(Undefined, [3.0]))
    assert run(made.own_property_keys()) == ["length"]
    assert run(made.get("length", made)) == 3.0
    made = run(array.construct(["x", "y"], array))
    assert run(made.own_property_keys()) == ["0", "1", "length"]
    assert run(array.call(Undefined, ["3"])).properties["0"].value == "3"
    with pytest.raises(JSThrow):
        run(array.call(Undefined, [1.5]))


def test_globals(realm, run):
    g = realm.global_object
    assert run(g.get("globalThis", g)) is g
    assert run(g.get("undefined", g)) is Undefined
    assert not run(g.set("undefined", 1.0, g))


def test_to_string_tag(realm, run):
    object_prototype = realm.intrinsics["%Object.prototype%"]
    to_string = realm.intrinsics["%Object.prototype.toString%"]
    obj = new(realm)
    run(operations.create_data_property(obj, TO_STRING_TAG, "Thing"))
    assert run(to_string.call(obj, [])) == "[object Thing]"
    run(obj.set(TO_STRING_TAG, 1.0, obj))  # not a string: ignored
    assert run(to_string.call(obj, [])) == "[object Object]"
    array = lengths(realm, run)
    values = run(operations.get(array, "values"))
    iterator = run(values.call(array, []))
    assert run(to_string.call(iterator, [])) == "[object Array Iterator]"
    assert iterator.prototype.prototype.prototype is object_prototype


def test_a_species_constructor_makes_the_result(realm, run):
    made = []

    def construct(this, args, new_target):
        made.append(args)
        return new(realm)

    species_holder = new(realm)
    species = create_builtin_function(construct, 1, "S", realm=realm, constructor=True)
    run(operations.create_data_property(species_holder, SPECIES, species))
    array = lengths(realm, run, 1.0, 2.0)
    run(operations.create_data_property(array, "constructor", species_holder))
    identity = function(realm, lambda this, args, new_target: args[0])
    mapped = run(operations.invoke(array, "map", [identity]))
    assert made == [[2.0]]
    assert mapped.builtin_tag == "Object"
    assert run(mapped.own_property_keys()) == ["0", "1"]
