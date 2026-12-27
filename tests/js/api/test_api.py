import dataclasses
import inspect
import math
import subprocess
import sys
import threading

import pytest

from fastenough import js
from fastenough.utils import progress
from fastenough.utils.progress import ProgressCancelled


def test_discovery():
    assert "python" in js.available_engines()
    engine = js.get_engine()
    assert engine.name == "python"
    assert engine.version
    assert isinstance(engine.features, frozenset)
    with pytest.raises(ValueError, match="unknown JavaScript engine"):
        js.get_engine("no-such-engine")


def test_importing_js_loads_no_engine_or_runtime():
    code = (
        "import sys\n"
        "import fastenough.js\n"
        "print('\\n'.join(n for n in sys.modules if n.startswith('fastenough.js')))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    loaded = result.stdout.split()
    assert not [
        name
        for name in loaded
        if name.startswith(("fastenough.js.python", "fastenough.js.node"))
    ]


def test_hooks_and_limits_are_data():
    assert all(value is None for value in dataclasses.asdict(js.HostHooks()).values())
    limits = js.Limits()
    assert (limits.steps, limits.memory) == (None, None)
    assert (limits.call_depth, limits.nested_runs) == (10_000, 32)


def test_protocol_methods_are_annotated():
    for protocol in (js.Engine, js.Agent, js.Realm):
        for name, member in vars(protocol).items():
            if inspect.isfunction(member) and not name.startswith("_"):
                signature = inspect.signature(member)
                assert signature.return_annotation is not inspect.Signature.empty


def test_evaluate_script_gives_the_completion_value(s):
    assert s.realm.evaluate_script("var a = 1; a + 2") == 3.0


def test_evaluate_script_converts_strings_and_objects(s):
    assert s.realm.evaluate_script("'\\u{1F600}'") == "\U0001f600"
    assert s.realm.evaluate_script("({a: 5})").get("a") == 5.0


def test_an_uncaught_throw_has_frames(s):
    source = "function f() {\n  throw new TypeError('no')\n}\nf()"
    with pytest.raises(js.ThrownError) as caught:
        s.realm.evaluate_script(source, url="a.js")
    error = caught.value
    assert (error.name, error.message) == ("TypeError", "no")
    assert [(f.function_name, f.url, f.line, f.column) for f in error.frames] == [
        ("f", "a.js", 2, 3),
        ("", "a.js", 4, 1),
    ]


def test_a_syntax_error_is_a_syntax_error_of_the_realm(s):
    with pytest.raises(js.ThrownError) as caught:
        s.realm.evaluate_script("let a = 1;\nlet a", url="b.js")
    assert caught.value.name == "SyntaxError"
    assert caught.value.value.get("constructor").get("name") == "SyntaxError"
    assert [(f.url, f.line, f.column) for f in caught.value.frames] == [("b.js", 2, 5)]


def test_modules_are_not_supported_yet(s):
    with pytest.raises(NotImplementedError, match="modules"):
        s.realm.compile_module("export default 1")


# Values


def echo(s, value):
    """``value`` passed into JS, to Python, back into JS and out."""
    seen = []
    identity = s.function(lambda x: (seen.append(x), x)[1])
    result = identity.call(None, value)
    assert repr(seen[0]) == repr(result)
    return result


@pytest.mark.parametrize(
    "value",
    [
        js.Undefined,
        js.Null,
        True,
        False,
        0.0,
        -0.0,
        math.inf,
        1.5,
        5e-324,
        "",
        "abc",
        "é",
        "\U0001f600",
        "\ud800",
        "a\udc00\U00010000",
        js.BigInt(2**100),
        js.BigInt(-1),
    ],
)
def test_values_cross_both_ways(s, value):
    result = echo(s, value)
    assert type(result) is type(value)
    assert repr(result) == repr(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, js.Undefined),
        (3, 3.0),
        (10**400, math.inf),
        (-(10**400), -math.inf),
    ],
)
def test_values_converted_on_the_way_in(s, value, expected):
    result = echo(s, value)
    assert type(result) is type(expected)
    assert result == expected


def test_nan(s):
    assert math.isnan(echo(s, math.nan))


def test_strings_are_code_units_inside(s):
    assert s.items(s("Object.keys").call(None, "\U0001f600")) == ["0", "1"]
    assert s("Array.prototype.join").call(s.array("a\ud83d", "\ude00b"), "") == (
        "a\U0001f600b"
    )


def test_unsupported_values_are_refused(s):
    with pytest.raises(TypeError, match="dict"):
        s.realm.global_object.set("x", {})


# Handles


def test_handles_and_identity(s):
    array = s("Array")
    assert array == s("Array")
    assert hash(array) == hash(s("Array"))
    assert array != s("Object")
    assert array != "Array"
    assert len({array, s("Array"), s("Object")}) == 2
    assert isinstance(array, js.Object)
    holder = s.object(a=array)
    assert holder.get("a") == array
    assert s("globalThis") == s.realm.global_object


def test_object_methods(s):
    made = s.object(a=1.0, b=2.0)
    assert made.get("a") == 1.0
    assert made.get("missing") is js.Undefined
    assert made.has("a")
    assert made.has("toString")
    assert made.keys() == ["a", "b"]
    assert made.delete("a")
    assert not made.has("a")
    assert not s.realm.global_object.delete("NaN")
    made.set(5, "five")
    assert made.get("5") == "five"
    assert s("Array").is_callable
    assert not made.is_callable


def test_set_of_a_read_only_property_throws(s):
    with pytest.raises(js.ThrownError) as caught:
        s.realm.global_object.set("undefined", 1.0)
    assert caught.value.name == "TypeError"


def test_call_and_construct(s):
    error = s("TypeError").construct("boom")
    assert error.get("message") == "boom"
    with pytest.raises(js.ThrownError, match="TypeError"):
        s("Array.prototype.push").construct()
    with pytest.raises(js.ThrownError, match="not a function"):
        s.object().call()
    assert s.realm.call(s("isNaN"), None, "x") is True
    with pytest.raises(TypeError):
        s.realm.call("not a handle")


def test_objects_belong_to_their_agent(make):
    one, other = make(), make()
    with pytest.raises(TypeError, match="another agent"):
        other.realm.global_object.set("x", one("Array"))
    with pytest.raises(TypeError, match="another agent"):
        other.realm.call(one("Array"))


def test_realms_of_one_agent_share_objects(s):
    second = s.agent.create_realm()
    array = s.array(1.0)
    second.global_object.set("x", array)
    assert second.global_object.get("x") == array
    assert second.global_object.get("Array") != s("Array")


# Errors


def throwing(s, error):
    def fn():
        raise error

    with pytest.raises(js.ThrownError) as caught:
        s.function(fn).call()
    return caught.value


@pytest.mark.parametrize(
    "error_type",
    [
        js.TypeError,
        js.RangeError,
        js.SyntaxError,
        js.ReferenceError,
        js.EvalError,
        js.URIError,
    ],
)
def test_host_function_throws_native_errors(s, error_type):
    thrown = throwing(s, error_type("bad"))
    assert (thrown.name, thrown.message) == (error_type.__name__, "bad")
    assert str(thrown) == f"{error_type.__name__}: bad"
    assert thrown.frames == ()
    assert s("Object.getPrototypeOf").call(None, thrown.value) == s(
        f"{error_type.__name__}.prototype"
    )
    assert s.errors == []


def test_host_function_throws_aggregate_error(s):
    thrown = throwing(s, js.AggregateError([1, "two"], "several"))
    assert thrown.name == "AggregateError"
    assert s.items(thrown.value.get("errors")) == [1.0, "two"]


@pytest.mark.parametrize("value", [1.0, "text", js.Null, js.Undefined, True])
def test_host_function_throws_any_value(s, value):
    thrown = throwing(s, js.ThrowError(value))
    assert thrown.value == value
    assert thrown.name is None


def test_thrown_messages_of_other_values(s):
    assert str(throwing(s, js.ThrowError(1.5))) == "1.5"
    assert str(throwing(s, js.ThrowError(s.object()))) == "[object Object]"
    assert str(throwing(s, js.ThrowError(s.object(message="m")))) == "m"


def test_thrown_object_keeps_its_identity(s):
    value = s.object()
    assert throwing(s, js.ThrowError(value)).value == value


def test_other_python_exceptions_go_to_the_reporter(s):
    secret = RuntimeError("/home/secret")
    thrown = throwing(s, secret)
    assert (thrown.name, thrown.message) == ("Error", "Host function failed")
    assert "secret" not in str(thrown.value.get("message"))
    assert s.errors == [secret]


def test_an_unconvertible_result_is_reported(s):
    with pytest.raises(js.ThrownError, match="Host function failed"):
        s.function(lambda: object()).call()
    assert isinstance(s.errors[0], TypeError)


def test_the_default_reporter_logs(make, caplog):
    script = make()
    script.agent.set_error_reporter(None)
    with pytest.raises(js.ThrownError):
        script.function(lambda: 1 / 0).call()
    assert caplog.records[0].name == "fastenough.js"
    assert "ZeroDivisionError" in caplog.text


def test_a_failing_reporter_does_not_break_the_engine(s, caplog):
    def reporter(error):
        raise ValueError("reporter")

    s.agent.set_error_reporter(reporter)
    with pytest.raises(js.ThrownError, match="Host function failed"):
        s.function(lambda: 1 / 0).call()
    assert "error reporter failed" in caplog.text


def test_a_js_exception_passes_through_a_host_function(s):
    error = s("RangeError").construct("deep")
    inner = s.function(lambda: throw(error))

    def throw(value):
        raise js.ThrowError(value)

    outer = s.function(lambda: inner.call())
    with pytest.raises(js.ThrownError) as caught:
        outer.call()
    assert caught.value.value == error
    assert s.errors == []


def test_host_function_properties(s):
    def named(a, b):
        return None

    function = s.function(named, length=2)
    assert (function.get("name"), function.get("length")) == ("named", 2.0)
    assert s.function(lambda: None).get("name") == ""
    assert s.function(named, name="other").get("name") == "other"
    assert function.call(None, 1, 2) is js.Undefined
    with pytest.raises(js.ThrownError):
        function.construct()


# Limits


def forever(s):
    """A call that ends only by termination."""
    endless = s.object(length=2.0**52)
    return s("Array.prototype.forEach"), endless, s.function(lambda *a: None)


def test_step_budget(make):
    s = make(steps=10_000)
    for_each, endless, callback = forever(s)
    with pytest.raises(js.Terminated):
        for_each.call(endless, callback)
    assert s("isNaN").call(None, 1.0) is False


def test_interrupt_from_another_thread(s):
    for_each, endless, callback = forever(s)
    timer = threading.Timer(0.05, s.agent.interrupt)
    timer.start()
    try:
        with pytest.raises(js.Terminated):
            for_each.call(endless, callback)
    finally:
        timer.cancel()
    assert s("isNaN").call(None, 1.0) is False


def test_termination_inside_a_callback(s):
    calls = []

    def callback(value, index, array):
        calls.append(value)
        s.agent.interrupt()

    array = s.array(1, 2, 3)
    with pytest.raises(js.Terminated):
        s("Array.prototype.map").call(array, s.function(callback))
    assert calls == [1.0]


def test_terminated_is_not_an_exception_a_host_can_swallow_by_accident(s):
    assert not issubclass(js.Terminated, Exception)

    def callback():
        s.agent.interrupt()
        try:
            s("isNaN").call(None, 1.0)
        except Exception:  # noqa: BLE001, S110 - what a careless host does
            pass

    with pytest.raises(js.Terminated):
        s.function(callback).call()


def test_call_depth_is_a_range_error(make):
    s = make(call_depth=50)
    array = s.array()
    s("Array.prototype.push").call(array, array)
    with pytest.raises(js.ThrownError) as caught:
        s("Array.prototype.join").call(array)
    assert caught.value.name == "RangeError"


def test_nested_runs_limit(make):
    s = make(nested_runs=3)
    depth = []

    def recurse():
        depth.append(1)
        function.call()

    function = s.function(recurse)
    with pytest.raises(js.ThrownError) as caught:
        function.call()
    assert caught.value.name == "RangeError"
    assert len(depth) == 4
    assert s.errors == []


# Microtasks


def test_microtasks(s):
    log = []
    js_job = s.function(lambda: log.append("js"))

    def first():
        log.append("first")
        s.agent.enqueue_microtask(lambda: log.append("queued"))
        s.agent.perform_microtask_checkpoint()
        log.append("first ends")

    s.agent.enqueue_microtask(first)
    s.agent.enqueue_microtask(js_job)
    assert log == []
    s.agent.perform_microtask_checkpoint()
    assert log == ["first", "first ends", "js", "queued"]
    s.agent.perform_microtask_checkpoint()
    assert len(log) == 4


def test_microtask_errors_are_reported(s):
    log = []
    failure = ValueError("python")

    def python_fails():
        raise failure

    def js_fails():
        raise js.RangeError("job")

    s.agent.enqueue_microtask(python_fails)
    s.agent.enqueue_microtask(s.function(js_fails))
    s.agent.enqueue_microtask(lambda: log.append("next"))
    s.agent.perform_microtask_checkpoint()
    assert log == ["next"]
    assert s.errors[0] is failure
    assert isinstance(s.errors[1], js.ThrownError)
    assert s.errors[1].name == "RangeError"


def test_endless_microtasks_are_terminated(make):
    s = make(steps=1000)

    def again():
        s.agent.enqueue_microtask(again)

    s.agent.enqueue_microtask(again)
    with pytest.raises(js.Terminated):
        s.agent.perform_microtask_checkpoint()
    s.agent.perform_microtask_checkpoint()  # the queue was dropped


def test_microtask_must_be_callable(s):
    for value in (1, s.object()):
        with pytest.raises(TypeError):
            s.agent.enqueue_microtask(value)


# Progress


def test_progress_and_cancel(s, monkeypatch):
    monkeypatch.setattr(progress, "_INTERVAL", 0)
    events = []
    array = s("Array").call(None, 3000.0)
    for_each, callback = s("Array.prototype.forEach"), s.function(lambda *a: None)
    s.realm.call(for_each, array, callback, progress=events.append)
    assert {event.work for event in events} == {"script"}
    assert events[0].phase == "start"
    assert events[-1].phase == "end"
    assert any(event.phase == "step" for event in events)

    def cancel(event):
        if event.phase == "step":
            raise ProgressCancelled

    with pytest.raises(ProgressCancelled):
        s.realm.call(for_each, array, callback, progress=cancel)
    assert s("isNaN").call(None, 1.0) is False
