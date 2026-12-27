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


def source(s, *values, log=None):
    """An iterator over ``values`` with the iterator helpers, which records
    ``next`` and ``return``.
    """
    log = [] if log is None else log
    rest = list(values)

    def next_step():
        log.append("next")
        done = not rest
        return s.object(done=done, value=js.Undefined if done else rest.pop(0))

    def close():
        log.append("return")
        return s.object()

    made = s("Object.create").call(None, s("Iterator.prototype"))
    made.set("next", s.function(next_step))
    made.set("return", s.function(close))
    return made


def fn(s, function):
    return s.function(function)


@pytest.mark.parametrize(
    ("name", "length"),
    [
        ("drop", 1),
        ("every", 1),
        ("filter", 1),
        ("find", 1),
        ("flatMap", 1),
        ("forEach", 1),
        ("map", 1),
        ("reduce", 1),
        ("some", 1),
        ("take", 1),
        ("toArray", 0),
    ],
)
def test_shape(s, name, length):
    function = s(f"Iterator.prototype.{name}")
    assert (function.get("name"), function.get("length")) == (name, length)
    with pytest.raises(js.ThrownError, match="TypeError"):
        function.call(1.0, s("isNaN"))


def test_constructor(s):
    iterator = s("Iterator")
    assert iterator.get("length") == 0
    for operation in (lambda: iterator.call(None), iterator.construct):
        with pytest.raises(js.ThrownError, match="TypeError"):
            operation()
    subclass = s("Function.prototype.bind").call(iterator, None)
    s("Object.defineProperty").call(
        None, subclass, "prototype", s.object(value=s.object(mark=True))
    )
    made = s("Reflect.construct").call(None, iterator, s.array(), subclass)
    assert made.get("mark") is True
    assert s("Array.prototype.values").call(s.array()).get("map") == s(
        "Iterator.prototype.map"
    )


@pytest.mark.parametrize(
    ("key", "value"), [("constructor", "function"), ("toStringTag", "Iterator")]
)
def test_prototype_accessors(s, key, value):
    prototype = s("Iterator.prototype")
    name = key
    if key == "toStringTag":
        key = s.symbol(key)
    expected = s("Iterator") if value == "function" else value
    assert prototype.get(key) == expected
    described = s("Object.getOwnPropertyDescriptor").call(None, prototype, key)
    getter, setter = described.get("get"), described.get("set")
    assert getter.get("name").startswith("get ")
    assert name in getter.get("name")
    for this in (prototype, 1.0):
        with pytest.raises(js.ThrownError, match="TypeError"):
            setter.call(this, "x")
    other = s("Object.create").call(None, prototype)
    other.set(key, "x")
    assert other.get(key) == "x"
    assert s("Object.prototype.hasOwnProperty").call(other, key)
    other.set(key, "y")
    assert other.get(key) == "y"


def test_from_an_iterable_and_a_string(s):
    array = s.array(1.0, 2.0)
    iterator = s("Iterator.from").call(None, array)
    assert s.items(call(iterator, "toArray")) == [1.0, 2.0]
    strings = s("Object.getPrototypeOf").call(None, "")
    strings.set(
        s.symbol("iterator"), s.function(lambda: array.get("values").call(array))
    )
    assert s.items(call(s("Iterator.from").call(None, "ab"), "toArray")) == [1.0, 2.0]
    for value in (1.0, js.Null):
        with pytest.raises(js.ThrownError, match="TypeError"):
            s("Iterator.from").call(None, value)


def test_from_wraps_a_plain_iterator(s):
    log = []
    plain = source(s, 1.0, log=log)
    s("Object.setPrototypeOf").call(None, plain, s("Object.prototype"))
    wrapper = s("Iterator.from").call(None, plain)
    assert wrapper != plain
    assert call(wrapper, "next").get("value") == 1.0
    call(wrapper, "return")
    assert log == ["next", "return"]
    plain.delete("return")
    assert call(wrapper, "return").get("done") is True
    with pytest.raises(js.ThrownError, match="TypeError"):
        wrapper.get("next").call(plain)


@pytest.mark.parametrize(
    ("name", "argument", "expected"),
    [
        ("map", lambda v, i: v * 10 + i, [10.0, 21.0, 32.0, 43.0]),
        ("filter", lambda v, i: v % 2 == 0, [2.0, 4.0]),
        ("take", 2.0, [1.0, 2.0]),
        ("take", float("inf"), [1.0, 2.0, 3.0, 4.0]),
        ("take", 0.0, []),
        ("drop", 2.5, [3.0, 4.0]),
        ("drop", 10.0, []),
        ("drop", float("inf"), []),
    ],
)
def test_helpers(s, name, argument, expected):
    if callable(argument):
        argument = s.function(argument)
    helper = call(source(s, 1.0, 2.0, 3.0, 4.0), name, argument)
    assert s.items(call(helper, "toArray")) == expected
    assert call(helper, "next").get("done") is True
    assert s("Object.prototype.toString").call(helper) == "[object Iterator Helper]"


def test_flat_map(s):
    mapper = s.function(lambda v, i: s.array(v, v + i))
    helper = call(source(s, 1.0, 2.0), "flatMap", mapper)
    assert s.items(call(helper, "toArray")) == [1.0, 1.0, 2.0, 3.0]
    helper = call(source(s, 1.0), "flatMap", s.function(lambda *a: "ab"))
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(helper, "next")


@pytest.mark.parametrize(
    ("limit", "error"),
    [(-1.0, "RangeError"), (float("nan"), "RangeError"), (2.0**53, "RangeError")],
)
@pytest.mark.parametrize("name", ["take", "drop"])
def test_bad_limits_close_the_iterator(s, name, limit, error):
    log = []
    with pytest.raises(js.ThrownError, match=error):
        call(source(s, log=log), name, limit)
    assert log == ["return"]


@pytest.mark.parametrize(
    "name",
    ["map", "filter", "flatMap", "reduce", "some", "every", "find", "forEach"],
)
def test_a_bad_function_closes_the_iterator(s, name):
    log = []
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(source(s, log=log), name, 1.0)
    assert log == ["return"]


@pytest.mark.parametrize("name", ["map", "filter", "flatMap", "some", "forEach"])
def test_a_throwing_function_closes_the_iterator(s, name):
    log = []

    def boom(*args):
        raise js.RangeError("boom")

    iterator = source(s, 1.0, log=log)

    def run():
        call(call(iterator, name, s.function(boom)), "next")

    with pytest.raises(js.ThrownError, match="boom"):
        run()
    assert log == ["next", "return"]


def test_a_throwing_source_is_not_closed(s):
    log = []
    iterator = source(s, log=log)

    def boom():
        raise js.RangeError("boom")

    iterator.set("next", s.function(boom))
    helper = call(iterator, "map", s("isNaN"))
    with pytest.raises(js.ThrownError, match="boom"):
        call(helper, "next")
    assert call(helper, "next").get("done") is True
    assert log == []


def test_return_before_and_after_next(s):
    for started in (False, True):
        log = []
        helper = call(source(s, 1.0, 2.0, log=log), "map", s.function(lambda v, i: v))
        if started:
            call(helper, "next")
        assert call(helper, "return").get("done") is True
        assert call(helper, "return").get("done") is True
        assert call(helper, "next").get("done") is True
        assert log == (["next"] if started else []) + ["return"]


def test_take_closes_when_the_limit_is_reached(s):
    log = []
    helper = call(source(s, 1.0, 2.0, log=log), "take", 1.0)
    call(helper, "next")
    assert call(helper, "next").get("done") is True
    assert log == ["next", "return"]


def test_flat_map_closes_inner_before_outer(s):
    log, inner_log = [], []

    def mapper(v, i):
        inner = source(s, 1.0, 2.0, log=inner_log)
        inner.set("return", s.function(lambda: log.append("inner") or s.object()))
        return inner

    outer = source(s, 1.0, log=log)
    helper = call(outer, "flatMap", s.function(mapper))
    call(helper, "next")
    call(helper, "return")
    assert log == ["next", "inner", "return"]


def test_a_running_helper_refuses_to_be_resumed(s):
    errors = []

    def mapper(value, index):
        for name in ("next", "return"):
            try:
                call(helper, name)
            except js.ThrownError as error:
                errors.append(error.message)
        return value

    helper = call(source(s, 1.0), "map", s.function(mapper))
    assert call(helper, "next").get("value") == 1.0
    assert errors == ["Iterator Helper is already running"] * 2


def test_consumers(s):
    log = []
    add = s.function(lambda total, v, i: total + v + i)
    assert call(source(s, 1.0, 2.0, 3.0), "reduce", add) == 9.0
    assert call(source(s, 1.0, 2.0), "reduce", add, 10.0) == 14.0
    assert call(source(s), "reduce", add, 7.0) == 7.0
    with pytest.raises(js.ThrownError, match="TypeError"):
        call(source(s), "reduce", add)
    even = s.function(lambda v, i: v % 2 == 0)
    assert call(source(s, 1.0, 2.0, 3.0, log=log), "some", even) is True
    assert log == ["next", "next", "return"]
    assert call(source(s, 1.0, 3.0), "some", even) is False
    assert call(source(s, 2.0, 3.0), "every", even) is False
    assert call(source(s, 2.0), "every", even) is True
    assert call(source(s, 1.0, 2.0), "find", even) == 2.0
    assert call(source(s, 1.0), "find", even) is js.Undefined
    seen = []
    call(source(s, 5.0, 6.0), "forEach", s.function(lambda v, i: seen.append((v, i))))
    assert seen == [(5.0, 0.0), (6.0, 1.0)]


def endless(s):
    made = s("Object.create").call(None, s("Iterator.prototype"))
    made.set("next", s.function(lambda: s.object(done=False, value=1.0)))
    return made


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("toArray", ()),
        ("forEach", ("isNaN",)),
        ("every", ("isFinite",)),
        ("drop", (float("inf"),)),
        ("filter", ("isNaN",)),
    ],
)
def test_an_endless_iterator_is_stopped(name, args):
    s = Script(steps=2000)
    args = [s(a) if isinstance(a, str) else a for a in args]

    def run():
        call(call(endless(s), name, *args), "next")

    with pytest.raises(js.Terminated):
        run()


def test_a_helper_stopped_while_running_is_completed():
    s = Script(steps=2000)
    helper = call(endless(s), "drop", float("inf"))
    with pytest.raises(js.Terminated):
        call(helper, "next")
    assert call(helper, "next").get("done") is True


def test_an_endless_flat_map_of_empty_arrays_is_stopped():
    s = Script(steps=2000)
    helper = call(endless(s), "flatMap", s.function(lambda *a: s.array()))
    with pytest.raises(js.Terminated):
        call(helper, "next")


def test_an_endless_reduce_is_stopped():
    s = Script(steps=2000)
    with pytest.raises(js.Terminated):
        call(endless(s), "reduce", s("isNaN"))
