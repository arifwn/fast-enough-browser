from __future__ import annotations

import math

import pytest

from fastenough import js

U = js.Undefined
HUGE = 2.0**53 - 1


def proto(s, name):
    return s(f"Array.prototype.{name}")


def holey(s, length, **at):
    """An array of ``length`` with only the given indices."""
    array = s("Array").call(None, float(length))
    for key, value in at.items():
        array.set(key.removeprefix("i"), value)
    return array


@pytest.mark.parametrize(
    ("name", "items", "args", "expected"),
    [
        ("at", [1, 2], (-1,), 2.0),
        ("at", [1, 2], (2,), U),
        ("lastIndexOf", [1, 2, 1], (1,), 2.0),
        ("lastIndexOf", [1, 2, 1], (1, -2), 0.0),
        ("lastIndexOf", [1, 2, 1], (1, -4), -1.0),
        ("lastIndexOf", [1, 2, 1], (1, -math.inf), -1.0),
        ("lastIndexOf", [math.nan], (math.nan,), -1.0),
    ],
)
def test_scalar_results(s, name, items, args, expected):
    assert proto(s, name).call(s.array(*items), *args) == expected


@pytest.mark.parametrize(
    ("name", "items", "args", "expected"),
    [
        ("concat", [1], (2, 3), [1, 2, 3]),
        ("copyWithin", [1, 2, 3, 4, 5], (0, 3), [4, 5, 3, 4, 5]),
        ("copyWithin", [1, 2, 3, 4, 5], (2, 0), [1, 2, 1, 2, 3]),
        ("copyWithin", [1, 2, 3, 4, 5], (-2, -3, -1), [1, 2, 3, 3, 4]),
        ("fill", [1, 2, 3], (0,), [0, 0, 0]),
        ("fill", [1, 2, 3], (0, -1), [1, 2, 0]),
        ("fill", [1, 2, 3], (0, 1, 2), [1, 0, 3]),
        ("reverse", [1, 2, 3], (), [3, 2, 1]),
        ("toReversed", [1, 2, 3], (), [3, 2, 1]),
        ("with", [1, 2, 3], (-1, 9), [1, 2, 9]),
        ("toSpliced", [1, 2, 3], (), [1, 2, 3]),
        ("toSpliced", [1, 2, 3], (1,), [1]),
        ("toSpliced", [1, 2, 3], (1, 1, 8, 9), [1, 8, 9, 3]),
    ],
)
def test_array_results(s, name, items, args, expected):
    result = proto(s, name).call(s.array(*items), *args)
    assert s.items(result) == expected


@pytest.mark.parametrize(
    ("args", "removed", "left"),
    [
        ((), [], [1, 2, 3, 4]),
        ((1,), [2, 3, 4], [1]),
        ((-1, 0, 9), [], [1, 2, 3, 9, 4]),
        ((1, 2), [2, 3], [1, 4]),
        ((1, 2, 7), [2, 3], [1, 7, 4]),
        ((1, 1, 7, 8, 9), [2], [1, 7, 8, 9, 3, 4]),
        ((9, 9), [], [1, 2, 3, 4]),
    ],
)
def test_splice(s, args, removed, left):
    array = s.array(1, 2, 3, 4)
    assert s.items(proto(s, "splice").call(array, *args)) == removed
    assert s.items(array) == left


def test_shift_and_unshift_keep_holes(s):
    array = holey(s, 4, i2=3.0)
    assert proto(s, "shift").call(array) is U
    assert array.keys() == ["1"]
    assert proto(s, "unshift").call(array, "a", "b") == 5.0
    assert array.keys() == ["0", "1", "3"]
    empty = s.array()
    assert proto(s, "shift").call(empty) is U
    assert proto(s, "unshift").call(empty) == 0.0


def test_splice_and_concat_keep_holes(s):
    array = holey(s, 3, i1=1.0)
    result = proto(s, "concat").call(array, holey(s, 2, i1=2.0), "x")
    assert result.get("length") == 6.0
    assert result.keys() == ["1", "4", "5"]


def test_concat_spreadable(s):
    like = s.object(length=2.0)
    like.set("0", "a")
    assert proto(s, "concat").call(s.array(), like).get("length") == 1.0
    like.set(s("Symbol.isConcatSpreadable"), True)
    result = proto(s, "concat").call(s.array(), like)
    assert (result.get("length"), result.keys()) == (2.0, ["0"])
    array = s.array(1)
    array.set(s("Symbol.isConcatSpreadable"), False)
    assert proto(s, "concat").call(s.array(), array).get("length") == 1.0
    like.set("length", HUGE)
    with pytest.raises(js.ThrownError, match="TypeError"):
        proto(s, "concat").call(s.array(1), like)


def test_callbacks(s):
    array = s.array(1, 2, 3, 4)
    even = s.function(lambda v, *a: v % 2 == 0)
    assert proto(s, "find").call(array, even) == 2.0
    assert proto(s, "findIndex").call(array, even) == 1.0
    assert proto(s, "findLast").call(array, even) == 4.0
    assert proto(s, "findLastIndex").call(array, even) == 3.0
    never = s.function(lambda *a: False)
    assert proto(s, "find").call(array, never) is U
    assert proto(s, "findLastIndex").call(array, never) == -1.0
    assert proto(s, "some").call(array, even) is True
    assert proto(s, "every").call(array, even) is False
    assert proto(s, "every").call(s.array(), never) is True
    assert proto(s, "some").call(s.array(), even) is False


def test_find_visits_holes_and_some_does_not(s):
    seen = []
    record = s.function(lambda v, i, a: seen.append(i))
    proto(s, "find").call(holey(s, 3, i1=1.0), record)
    proto(s, "some").call(holey(s, 3, i1=1.0), record)
    assert seen == [0.0, 1.0, 2.0, 1.0]


def test_reduce(s):
    join = s.function(lambda acc, v, i, a: f"{acc}{int(v)}")
    assert proto(s, "reduce").call(s.array(1, 2, 3), join, "-") == "-123"
    assert proto(s, "reduceRight").call(s.array(1, 2, 3), join, "-") == "-321"
    add = s.function(lambda acc, v, *a: acc + v)
    assert proto(s, "reduce").call(holey(s, 5, i1=2.0, i3=3.0), add) == 5.0
    assert proto(s, "reduceRight").call(holey(s, 5, i1=2.0, i3=3.0), add) == 5.0
    assert proto(s, "reduce").call(s.array(), add, U) is U
    for array in (s.array(), holey(s, 3)):
        with pytest.raises(js.ThrownError, match="TypeError"):
            proto(s, "reduce").call(array, add)


@pytest.mark.parametrize(
    "name",
    ["every", "some", "find", "findLast", "reduce", "flatMap", "sort", "toSorted"],
)
def test_the_callback_is_checked(s, name):
    with pytest.raises(js.ThrownError, match="TypeError"):
        proto(s, name).call(s.array(1, 2), 1.0)


@pytest.mark.parametrize(
    "name", ["every", "some", "find", "findLast", "reduce", "flatMap", "sort"]
)
def test_a_callback_that_throws(s, name):
    with pytest.raises(js.ThrownError, match="boom"):
        proto(s, name).call(s.array(1, 2), s.throwing())


@pytest.mark.parametrize(
    "name",
    ["shift", "copyWithin", "toReversed", "flat", "join", "lastIndexOf"],
)
def test_a_getter_that_throws(s, name):
    array = s.array(1, 2, 3)
    s.accessor(array, "1", get=s.throwing().call)
    with pytest.raises(js.ThrownError, match="boom"):
        proto(s, name).call(array, 0.0)


def test_flat(s):
    nested = s.array(1, s.array(2, s.array(3, s.array(4))), holey(s, 2, i1=5.0))
    assert proto(s, "flat").call(nested).get("length") == 4.0
    assert s.items(proto(s, "flat").call(nested, math.inf)) == [1, 2, 3, 4, 5]
    assert proto(s, "flat").call(nested, -1.0).get("length") == 3.0
    double = s.function(lambda v, *a: s.array(v, s.array(v)))
    result = proto(s, "flatMap").call(s.array("a"), double)
    assert result.get("length") == 2.0
    assert s("Array.isArray").call(None, result.get("1"))


def test_flat_does_not_recurse(s):
    nested = s.array("end")
    for _ in range(5000):
        nested = s.array(nested)
    assert s.items(proto(s, "flat").call(nested, math.inf)) == ["end"]


def test_flat_of_a_cycle_is_a_range_error(s):
    array = s.array()
    proto(s, "push").call(array, array)
    with pytest.raises(js.ThrownError, match="RangeError"):
        proto(s, "flat").call(array, math.inf)


def test_join_of_a_cycle_is_empty_as_in_v8(s):
    array = s.array(1)
    proto(s, "push").call(array, array, 2)
    assert proto(s, "join").call(array) == "1,,2"
    other = s.array(array)
    proto(s, "push").call(array, other)
    assert proto(s, "join").call(other) == "1,,2,"
    assert proto(s, "toLocaleString").call(array) == "1,,2,"
    # Joining is over, so it joins in full again.
    assert proto(s, "join").call(array) == "1,,2,"


def test_a_terminated_join_forgets_the_array(s):
    array = s.array("a")

    def interrupt(*args):
        s.agent.interrupt()
        return "x"

    element = s.object(toString=s.function(interrupt))
    proto(s, "push").call(array, element)
    with pytest.raises(js.Terminated):
        proto(s, "join").call(array)
    element.set("toString", s.function(lambda: "b"))
    assert proto(s, "join").call(array) == "a,b"


def test_join_of_a_huge_sparse_array_fails_without_memory(make):
    s = make(steps=200_000)
    with pytest.raises(js.ThrownError, match="RangeError"):
        proto(s, "join").call(s.object(length=2.0**40), "x" * 100_000)
    with pytest.raises(js.Terminated):
        proto(s, "join").call(s("Array").call(None, 4e9))


def test_to_locale_string(s):
    item = s.object(toLocaleString=s.function(lambda: "L"))
    array = s.array(item, js.Null, U, 1.5)
    assert proto(s, "toLocaleString").call(array) == "L,,,1.5"


def test_from(s):
    from_ = s("Array.from")
    assert s.items(from_.call(s("Array"), "a\U0001f600")) == ["a", "\U0001f600"]
    like = s.object(length=2.0)
    like.set("1", "b")
    assert s.items(from_.call(s("Array"), like)) == [U, "b"]
    double = s.function(lambda v, i: v * 2 + i)
    assert s.items(from_.call(s("Array"), s.array(1, 2), double)) == [2.0, 5.0]
    assert s.items(from_.call(None, like, s.function(lambda v, i: i))) == [0.0, 1.0]
    assert s.items(from_.call(s("Array"), 5.0)) == []
    for bad in ((js.Null,), (U,), (like, 1.0)):
        with pytest.raises(js.ThrownError, match="TypeError"):
            from_.call(s("Array"), *bad)


def make_iterable(s, log, values):
    """An iterable over ``values`` that records ``return``."""
    state = iter(values)

    def next_(*args):
        value = next(state, None)
        return s.object(done=value is None, value=value)

    def return_(*args):
        log.append("return")
        return s.object()

    iterator = s.object(next=s.function(next_), **{"return": s.function(return_)})
    iterable = s.object()
    iterable.set(s("Symbol.iterator"), s.function(lambda: iterator))
    return iterable


def test_from_closes_the_iterator_when_the_mapper_throws(s):
    log = []
    with pytest.raises(js.ThrownError, match="boom"):
        s("Array.from").call(
            s("Array"), make_iterable(s, log, [1.0, 2.0]), s.throwing()
        )
    assert log == ["return"]
    log.clear()
    made = s("Array.from").call(s("Array"), make_iterable(s, log, [1.0, 2.0]))
    assert s.items(made) == [1.0, 2.0]
    assert log == []


def test_from_an_endless_iterator_can_be_stopped(make):
    s = make(steps=20_000)

    def endless():
        while True:
            yield 1.0

    with pytest.raises(js.Terminated):
        s("Array.from").call(s("Array"), make_iterable(s, [], endless()))


def test_iterator_kinds(s):
    def drain(iterator):
        found = []
        while not (result := iterator.get("next").call(iterator)).get("done"):
            found.append(result.get("value"))
        return found

    array = s.array("a", "b")
    assert drain(proto(s, "keys").call(array)) == [0.0, 1.0]
    entries = drain(proto(s, "entries").call(array))
    assert [s.items(e) for e in entries] == [[0.0, "a"], [1.0, "b"]]


def test_unscopables(s):
    unscopables = s("Array.prototype").get(s("Symbol.unscopables"))
    assert unscopables.get("includes") is True
    assert s("Object.getPrototypeOf").call(None, unscopables) is js.Null


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([10, 9, 1], [1, 10, 9]),
        (["b", U, "a", "\U0001f600", "\uffff"], ["a", "b", "\U0001f600", "\uffff", U]),
        ([True, js.Null, 1], [1, js.Null, True]),
    ],
)
def test_default_sort_compares_code_units(s, items, expected):
    array = s.array(*items)
    assert proto(s, "sort").call(array) == array
    assert s.items(array) == expected


def test_sort_holes_and_undefined_go_last(s):
    array = holey(s, 5, i0=U, i2=2.0, i4=1.0)
    proto(s, "sort").call(array)
    assert array.keys() == ["0", "1", "2"]
    assert s.items(array) == [1.0, 2.0, U, U, U]
    copied = proto(s, "toSorted").call(holey(s, 3, i1=1.0))
    assert copied.keys() == ["0", "1", "2"]
    assert s.items(copied) == [1.0, U, U]


def test_sort_with_a_comparator_is_stable(s):
    pairs = [(1, "a"), (0, "b"), (1, "c"), (0, "d"), (1, "e"), (0, "f"), (0, "g")]
    array = s.array(*[s.array(float(k), v) for k, v in pairs])
    by_key = s.function(lambda a, b: a.get("0") - b.get("0"))
    result = proto(s, "toSorted").call(array, by_key)
    assert [pair.get("1") for pair in s.items(result)] == list("bdfgace")
    assert s.items(array)[0].get("1") == "a"


@pytest.mark.parametrize("answer", [1.0, -1.0, math.nan, "x"])
def test_sort_with_an_inconsistent_comparator_ends(s, answer):
    array = s.array(*range(50))
    proto(s, "sort").call(array, s.function(lambda a, b: answer))
    assert sorted(s.items(array)) == [float(i) for i in range(50)]


def test_sort_of_objects_calls_to_string(s):
    log = []
    array = s.array(
        s.logger(log, "b", "b", "toString"), s.logger(log, "a", "a", "toString")
    )
    second = array.get("1")
    proto(s, "sort").call(array)
    assert array.get("0") == second
    assert sorted(log) == ["a", "b"]


def test_sort_validates_the_comparator_before_this(s):
    with pytest.raises(js.ThrownError, match="comparison"):
        proto(s, "sort").call(U, 1.0)


@pytest.mark.parametrize("name", ["toSorted", "toReversed", "with", "toSpliced"])
def test_copying_a_huge_array_like_is_a_range_error(s, name):
    args = () if name == "toReversed" or name == "toSorted" else (0.0, 0.0)
    with pytest.raises(js.ThrownError, match="RangeError"):
        proto(s, name).call(s.object(length=2.0**32), *args)


@pytest.mark.parametrize(
    "name",
    [
        "copyWithin",
        "every",
        "fill",
        "find",
        "findLast",
        "flat",
        "lastIndexOf",
        "reduce",
        "reduceRight",
        "reverse",
        "shift",
        "some",
        "sort",
        "splice",
        "toReversed",
        "toSorted",
        "toSpliced",
        "unshift",
        "with",
        "concat",
    ],
)
def test_huge_lengths_can_be_stopped(make, name):
    s = make(steps=3000)
    like = s.object(length=2.0**32 - 1)
    keep = s.function(lambda *a: name == "every")
    args = {
        "copyWithin": (0.0, 1.0),
        "fill": (0.0,),
        "lastIndexOf": (1.0,),
        "splice": (0.0, 1.0),
        "toSpliced": (0.0, 1.0),
        "with": (0.0, 0.0),
        "unshift": (0.0,),
        "toReversed": (),
        "sort": (),
        "shift": (),
        "reverse": (),
        "toSorted": (),
        "flat": (),
        "concat": (),
    }.get(name, (keep,))
    if name in ("reduce", "reduceRight"):
        args = (keep, 0.0)
    if name == "concat":
        like.set(s("Symbol.isConcatSpreadable"), True)
    with pytest.raises(js.Terminated):
        proto(s, name).call(like, *args)


def test_a_sort_can_be_interrupted(s):
    array = s.array(*range(100))

    def compare(a, b):
        s.agent.interrupt()
        return 0.0

    with pytest.raises(js.Terminated):
        proto(s, "sort").call(array, s.function(compare))


def test_has_get_set_order(s, logging_object):
    log = []
    obj = logging_object(s, log, {"0": "a", "1": "b", "length": 2.0})
    proto(s, "reverse").call(obj)
    # OrdinaryGet and the others look the property up themselves.
    assert [entry for entry in log if entry[0] != "getOwnProperty"] == [
        ("get", "length"),
        ("has", "0"),
        ("get", "0"),
        ("has", "1"),
        ("get", "1"),
        ("set", "0"),
        ("define", "0"),
        ("set", "1"),
        ("define", "1"),
    ]
