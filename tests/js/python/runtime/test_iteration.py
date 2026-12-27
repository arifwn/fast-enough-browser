"""The iterator operations (ECMA-262 7.4) and the Symbol built-in."""

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import operations, symbols
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import Symbol


def _plain(realm):
    return JSObject(realm.intrinsics["%Object.prototype%"])


def _iterator(realm, values, log, *, return_behaviour=None):
    """A JS iterator over ``values`` that records ``next`` and ``return``."""
    iterator = _plain(realm)
    remaining = list(values)

    def next_(this, args, new_target):
        log.append("next")
        if remaining:
            return (yield operations.create_iter_result_object(remaining.pop(0), False))
        return (yield operations.create_iter_result_object(Undefined, True))

    def return_(this, args, new_target):
        log.append("return")
        if return_behaviour is not None:
            return return_behaviour()
        return _plain(realm)

    iterator.define_hidden(
        "next", create_builtin_function(next_, 0, "next", realm=realm)
    )
    iterator.define_hidden(
        "return", create_builtin_function(return_, 0, "return", realm=realm)
    )
    return operations.IteratorRecord(iterator, iterator.properties["next"].value)


def test_iterator_step_and_close(realm, run):
    log = []
    record = _iterator(realm, [1.0, 2.0], log)

    def body():
        result = yield operations.iterator_step(record)
        first = yield operations.iterator_value(result)
        yield operations.iterator_close(record)
        return first

    assert run(body()) == 1.0
    assert log == ["next", "return"]


def test_iterator_step_reports_done(realm, run):
    record = _iterator(realm, [], [])
    assert run(operations.iterator_step(record)) is None
    assert record.done


def test_close_with_a_throw_keeps_the_throw(realm, run):
    """``IteratorClose`` with a throw completion drops ``return``'s own error."""
    log = []

    def failing_return():
        raise JSThrow("from return")

    record = _iterator(realm, [1.0], log, return_behaviour=failing_return)
    original = JSThrow("original")

    def body():
        try:
            yield operations.iterator_close(record, original)
        except JSThrow as thrown:
            return thrown.value
        return None

    assert run(body()) == "original"
    assert log == ["return"]


def test_normal_close_raises_return_errors(realm, run):
    def failing_return():
        raise JSThrow("from return")

    record = _iterator(realm, [], [], return_behaviour=failing_return)

    def body():
        try:
            yield operations.iterator_close(record)
        except JSThrow as thrown:
            return thrown.value
        return None

    assert run(body()) == "from return"


def test_normal_close_wants_an_object(realm, run):
    record = _iterator(realm, [], [], return_behaviour=lambda: 1.0)

    def body():
        try:
            yield operations.iterator_close(record)
        except JSThrow as thrown:
            return (yield operations.get(thrown.value, "name"))
        return None

    assert run(body()) == "TypeError"


def test_close_without_return_method(realm, run):
    iterator = _plain(realm)
    record = operations.IteratorRecord(iterator, Undefined)
    assert run(operations.iterator_close(record)) is None


def _symbol(realm, run, *path):
    def body():
        value = realm.global_object
        for key in path:
            value = yield operations.get(value, key)
        return value

    return run(body())


def test_symbol_globals(realm, run):
    assert _symbol(realm, run, "Symbol", "iterator") is symbols.ITERATOR
    assert _symbol(realm, run, "Symbol", "toStringTag") is symbols.TO_STRING_TAG
    constructor = _symbol(realm, run, "Symbol")
    made = run(constructor.call(Undefined, ["d"]))
    assert isinstance(made, Symbol)
    assert made.description_units == "d"
    assert run(constructor.call(Undefined, [])).description_units is None


def test_new_symbol_throws(realm, run):
    constructor = _symbol(realm, run, "Symbol")

    def body():
        try:
            yield constructor.construct([], constructor)
        except JSThrow as thrown:
            return (yield operations.get(thrown.value, "name"))
        return None

    assert run(body()) == "TypeError"


def test_symbol_for_and_key_for(realm, run, agent):
    for_ = _symbol(realm, run, "Symbol", "for")
    key_for = _symbol(realm, run, "Symbol", "keyFor")
    first = run(for_.call(Undefined, ["app"]))
    assert run(for_.call(Undefined, ["app"])) is first
    assert run(key_for.call(Undefined, [first])) == "app"
    assert run(key_for.call(Undefined, [Symbol("app")])) is Undefined
    assert agent.symbol_registry == {"app": first}


def test_symbol_prototype(realm, run):
    prototype = _symbol(realm, run, "Symbol", "prototype")
    sym = Symbol("x")
    to_string = _symbol(realm, run, "Symbol", "prototype", "toString")
    assert run(to_string.call(sym, [])) == "Symbol(x)"
    description = prototype.properties["description"].get
    assert run(description.call(sym, [])) == "x"
    assert run(description.call(Symbol(), [])) is Undefined
    assert prototype.properties[symbols.TO_STRING_TAG].value == "Symbol"
    to_primitive = prototype.properties[symbols.TO_PRIMITIVE]
    assert not to_primitive.writable
    assert run(to_primitive.value.call(sym, [])) is sym
