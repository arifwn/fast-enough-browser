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


def new_set(s, *values):
    return s("Set").construct(s.array(*values))


def call(obj, name, *args):
    return obj.get(name).call(obj, *args)


def values(s, obj):
    return s.drain(call(obj, "values"))


def set_like(s, values, size=None, log=None):
    """A set-like object that records the calls made to it."""
    log = [] if log is None else log
    made = s.object(size=float(len(values)) if size is None else size)
    made.set("has", s.function(lambda v: log.append(("has", v)) or v in values))

    def keys():
        log.append(("keys",))
        return (
            s("Set").construct(s.array(*values)).get("values").call(new_set(s, *values))
        )

    made.set("keys", s.function(keys))
    return made


@pytest.mark.parametrize(
    ("name", "length"),
    [
        ("add", 1),
        ("clear", 0),
        ("delete", 1),
        ("difference", 1),
        ("entries", 0),
        ("forEach", 1),
        ("has", 1),
        ("intersection", 1),
        ("isDisjointFrom", 1),
        ("isSubsetOf", 1),
        ("isSupersetOf", 1),
        ("symmetricDifference", 1),
        ("union", 1),
        ("values", 0),
    ],
)
def test_shape(s, name, length):
    function = s(f"Set.prototype.{name}")
    assert (function.get("name"), function.get("length")) == (name, length)
    with pytest.raises(js.ThrownError, match="TypeError"):
        function.call(s.object(), 1.0)


def test_basics(s):
    proto = s("Set.prototype")
    assert proto.get("keys") == proto.get("values")
    assert proto.get(s.symbol("iterator")) == proto.get("values")
    made = new_set(s, 1.0, -0.0, 1.0, 0.0)
    assert made.get("size") == 2.0
    assert values(s, made) == [1.0, 0.0]
    assert s.items(s.drain(call(made, "entries"))[0]) == [1.0, 1.0]
    assert call(made, "add", 2.0) == made
    assert call(made, "has", 2.0)
    assert call(made, "delete", 2.0)
    seen = []
    call(made, "forEach", s.function(lambda *a: seen.append(a)))
    assert seen == [(1.0, 1.0, made), (0.0, 0.0, made)]
    assert s("Object.prototype.toString").call(made) == "[object Set]"
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Set").call(None)


@pytest.mark.parametrize(
    ("name", "mine", "other", "expected"),
    [
        ("union", [1.0, 2.0], [3.0, 2.0], [1.0, 2.0, 3.0]),
        ("intersection", [1.0, 2.0, 3.0], [3.0, 2.0], [3.0, 2.0]),
        ("intersection", [2.0, 3.0], [4.0, 3.0, 2.0], [2.0, 3.0]),
        ("difference", [1.0, 2.0, 3.0], [2.0], [1.0, 3.0]),
        ("difference", [1.0], [2.0, 1.0], []),
        ("symmetricDifference", [1.0, 2.0], [2.0, 3.0], [1.0, 3.0]),
        ("isSubsetOf", [1.0], [1.0, 2.0], True),
        ("isSubsetOf", [1.0, 3.0], [1.0, 2.0], False),
        ("isSubsetOf", [1.0, 2.0], [1.0], False),
        ("isSupersetOf", [1.0, 2.0], [2.0], True),
        ("isSupersetOf", [1.0, 2.0], [3.0], False),
        ("isDisjointFrom", [1.0], [2.0, 3.0], True),
        ("isDisjointFrom", [1.0, 2.0], [2.0], False),
    ],
)
def test_set_methods(s, name, mine, other, expected):
    made = new_set(s, *mine)
    result = call(made, name, set_like(s, other))
    if isinstance(expected, list):
        assert values(s, result) == expected
    else:
        assert result is expected
    assert values(s, made) == mine


@pytest.mark.parametrize(
    ("name", "mine", "other", "calls"),
    [
        ("union", [1.0], [2.0], ["keys"]),
        ("intersection", [1.0], [2.0, 3.0], ["has"]),
        ("intersection", [1.0, 2.0], [3.0], ["keys"]),
        ("difference", [1.0], [2.0, 3.0], ["has"]),
        ("difference", [1.0, 2.0], [3.0], ["keys"]),
        ("isDisjointFrom", [1.0], [2.0, 3.0], ["has"]),
        ("isSupersetOf", [1.0, 2.0], [1.0], ["keys"]),
    ],
)
def test_order_of_calls(s, name, mine, other, calls):
    log = []
    call(new_set(s, *mine), name, set_like(s, other, log=log))
    assert [entry[0] for entry in log] == calls


def test_set_record_reads_in_order(s):
    log = []
    made = s.object()
    define = s("Object.defineProperty")
    for name, value in (("size", 1.0), ("has", s("isNaN")), ("keys", 1.0)):
        define.call(
            None,
            made,
            name,
            s.object(get=s.function(lambda n=name, v=value: log.append(n) or v)),
        )
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(new_set(s), "union", made)
    assert log == ["size", "has", "keys"]


@pytest.mark.parametrize(
    ("size", "error"),
    [(js.Undefined, "TypeError"), (float("nan"), "TypeError"), (-1.0, "RangeError")],
)
def test_bad_sizes(s, size, error):
    made = set_like(s, [1.0])
    made.set("size", size)
    with pytest.raises(js.ThrownError, match=error):
        call(new_set(s), "union", made)


@pytest.mark.parametrize("name", ["isDisjointFrom", "isSupersetOf"])
def test_early_exit_closes_the_iterator(s, name):
    closed = []
    made = set_like(s, [1.0], size=0.0)
    values_ = [1.0] if name == "isDisjointFrom" else [9.0]
    made.set(
        "keys",
        s.function(
            lambda: s.iterable(values_, closed).get(s.symbol("iterator")).call(None)
        ),
    )
    assert call(new_set(s, 1.0), name, made) is False
    assert closed == [True]


def test_has_that_changes_the_set(s):
    made = new_set(s, 1.0, 2.0)

    def has(value):
        if value == 1.0:
            call(made, "delete", 1.0)
            call(made, "add", 3.0)
        return True

    other = set_like(s, [], size=10.0)
    other.set("has", s.function(has))
    assert values(s, call(made, "intersection", other)) == [1.0, 2.0, 3.0]
    other.set("has", s.function(has))
    assert values(s, call(new_set(s, 1.0), "difference", other)) == []


def test_species_is_not_used(s):
    made = new_set(s, 1.0)
    made.set("constructor", 1.0)
    assert values(s, call(made, "union", set_like(s, []))) == [1.0]


def test_an_endless_keys_iterator_is_stopped():
    s = Script(steps=1000)
    iterator = s.object()
    iterator.set("next", s.function(lambda: s.object(value=1.0)))
    other = set_like(s, [])
    other.set("keys", s.function(lambda: iterator))
    with pytest.raises(js.Terminated):
        call(new_set(s), "union", other)


def test_an_endless_iterable_is_stopped():
    s = Script(steps=1000)
    iterator = s.object()
    iterator.set("next", s.function(lambda: s.object(value=1.0)))
    endless = s.object()
    endless.set(s.symbol("iterator"), s.function(lambda: iterator))
    with pytest.raises(js.Terminated):
        s("Set").construct(endless)


def test_for_each_that_keeps_adding_is_stopped():
    s = Script(steps=1000)
    made = s("Set").construct(s.array(0.0))
    grow = s.function(lambda value, key, owner: call(made, "add", value + 1) and None)
    with pytest.raises(js.Terminated):
        call(made, "forEach", grow)
