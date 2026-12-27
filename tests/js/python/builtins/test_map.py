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


def new_map(s, *pairs):
    return s("Map").construct(s.array(*(s.array(*p) for p in pairs)))


def call(obj, name, *args):
    return obj.get(name).call(obj, *args)


def pairs(s, m):
    return [s.items(entry) for entry in s.drain(call(m, "entries"))]


@pytest.mark.parametrize(
    ("name", "length"),
    [
        ("clear", 0),
        ("delete", 1),
        ("entries", 0),
        ("forEach", 1),
        ("get", 1),
        ("has", 1),
        ("keys", 0),
        ("set", 2),
        ("values", 0),
    ],
)
def test_shape(s, name, length):
    function = s(f"Map.prototype.{name}")
    assert (function.get("name"), function.get("length")) == (name, length)
    with pytest.raises(js.ThrownError, match="TypeError"):
        function.call(s.object(), 1.0)


def test_constructor(s):
    assert s("Map").get("length") == 0
    assert s("Map.groupBy").get("length") == 2
    assert s("Map.prototype").get(s.symbol("iterator")) == s("Map.prototype.entries")
    assert s("Object.prototype.toString").call(new_map(s)) == "[object Map]"
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Map").call(None)
    assert pairs(s, new_map(s, (1.0, "a"), (2.0, "b"), (1.0, "c"))) == [
        [1.0, "c"],
        [2.0, "b"],
    ]


@pytest.mark.parametrize(
    ("stored", "found", "same"),
    [
        (0.0, -0.0, True),
        (float("nan"), float("nan"), True),
        (1.0, True, False),
        (0.0, False, False),
        (1.0, "1", False),
        pytest.param(1.0, js.BigInt(1), False, id="number-bigint"),
        (js.BigInt(1), js.BigInt(1), True),
        (True, js.BigInt(1), False),
        (js.Null, js.Undefined, False),
        ("a", "a", True),
    ],
)
def test_same_value_zero(s, stored, found, same):
    m = new_map(s)
    call(m, "set", stored, "v")
    assert call(m, "has", found) is same
    assert call(m, "get", found) == ("v" if same else js.Undefined)


def test_negative_zero_is_stored_as_zero(s):
    m = new_map(s)
    call(m, "set", -0.0, 1.0)
    (key,) = s.drain(call(m, "keys"))
    assert str(key) == "0.0"


def test_objects_and_symbols_by_identity(s):
    a, b, symbol = s.object(), s.object(), s("Symbol").call(None, "x")
    m = new_map(s, (a, 1.0), (symbol, 2.0))
    assert call(m, "get", a) == 1.0
    assert call(m, "get", b) is js.Undefined
    assert call(m, "get", symbol) == 2.0
    assert call(m, "get", s("Symbol").call(None, "x")) is js.Undefined


def test_delete_clear_and_size(s):
    m = new_map(s, ("a", 1.0), ("b", 2.0))
    assert call(m, "delete", "a") is True
    assert call(m, "delete", "a") is False
    assert m.get("size") == 1.0
    assert call(m, "clear") is js.Undefined
    assert m.get("size") == 0.0


def test_iteration_sees_entries_added_and_skips_deleted(s):
    m = new_map(s, ("a", 1.0), ("b", 2.0), ("c", 3.0))
    keys = call(m, "keys")
    assert keys.get("next").call(keys).get("value") == "a"
    call(m, "delete", "b")
    call(m, "set", "d", 4.0)
    assert s.drain(keys) == ["c", "d"]
    call(m, "set", "e", 5.0)
    assert s.drain(keys) == []  # an exhausted iterator stays so


@pytest.mark.parametrize("live", [1, 5, 40])
def test_iteration_survives_compaction(s, live):
    m = new_map(s)
    for i in range(100):
        call(m, "set", float(i), float(i))
    keys = call(m, "keys")
    for _ in range(50):
        keys.get("next").call(keys)
    for i in range(100 - live):
        call(m, "delete", float(i))
    assert s.drain(keys) == [float(i) for i in range(max(50, 100 - live), 100)]


def test_iteration_after_clear(s):
    m = new_map(s, ("a", 1.0), ("b", 2.0))
    keys = call(m, "keys")
    keys.get("next").call(keys)
    call(m, "clear")
    call(m, "set", "c", 3.0)
    assert s.drain(keys) == ["c"]


def test_a_queue_stays_small(s):
    m = new_map(s)
    for i in range(1000):
        call(m, "set", float(i), 0.0)
        if i >= 5:
            call(m, "delete", float(i - 5))
    assert len(m._object.table.keys) < 40


def test_for_each(s):
    m = new_map(s, ("a", 1.0))
    seen = []

    def visit(value, key, mapping):
        seen.append((key, value, mapping == m))
        if len(seen) < 3:
            call(m, "delete", key)
            call(m, "set", key + "x", value + 1)

    call(m, "forEach", s.function(visit))
    assert seen == [("a", 1.0, True), ("ax", 2.0, True), ("axx", 3.0, True)]
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(m, "forEach", 1.0)


def test_iterator_shape(s):
    iterator = call(new_map(s), "values")
    assert s("Object.prototype.toString").call(iterator) == "[object Map Iterator]"
    with pytest.raises(js.ThrownError, match="TypeError"):
        iterator.get("next").call(s.object())
    assert iterator.get(s.symbol("iterator")).call(iterator) == iterator


@pytest.mark.parametrize("entry", [1.0, "ab"])
def test_a_bad_entry_closes_the_iterator(s, entry):
    closed = []
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Map").construct(s.iterable([entry], closed))
    assert closed == [True]


def test_a_throwing_adder_closes_the_iterator(s):
    closed = []

    def boom(*args):
        raise js.RangeError("boom")

    proto = s("Map.prototype")
    proto.set("set", s.function(boom))
    with pytest.raises(js.ThrownError, match="boom"):
        s("Map").construct(s.iterable([s.array(1.0, 2.0)], closed))
    assert closed == [True]


def test_group_by(s):
    grouped = s("Map.groupBy").call(
        None, s.array(-1.0, 2.0, 3.0, 4.0), s.function(lambda v, k: v % 2 - 0.0)
    )
    assert [
        [s.items(e)[0], s.items(s.items(e)[1])]
        for e in s.drain(call(grouped, "entries"))
    ] == [[1.0, [-1.0, 3.0]], [0.0, [2.0, 4.0]]]
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Map.groupBy").call(None, s.array(), 1.0)


def test_an_endless_iterable_is_stopped():
    s = Script(steps=1000)
    endless = s.object()
    iterator = s.object()
    iterator.set("next", s.function(lambda: s.object(value=s.array(1.0, 2.0))))
    endless.set(s.symbol("iterator"), s.function(lambda: iterator))
    with pytest.raises(js.Terminated):
        s("Map").construct(endless)
    with pytest.raises(js.Terminated):
        s("Map.groupBy").call(None, endless, s.function(lambda *a: 1.0))


def test_for_each_that_keeps_adding_is_stopped():
    s = Script(steps=1000)
    m = s("Map").construct()
    call(m, "set", 0.0, 0.0)

    def grow(value, key, mapping):
        call(m, "set", key + 1, 0.0)

    with pytest.raises(js.Terminated):
        call(m, "forEach", s.function(grow))
