"""The reference engine behind ``js.api``: values crossing, handles, host
functions and errors.

A handle is made each time an object comes out; two handles of one object are
equal and hash alike. Objects of one agent are refused by another.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from typing import Any

from fastenough import __version__
from fastenough.js.api import HostHooks, Limits, errors
from fastenough.js.api import values as api_values
from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.utils.progress import ProgressEvent

from .interpreter.agent import Agent
from .interpreter.core import ScriptRecord
from .interpreter.script import script_evaluation
from .parser import JSSyntaxError, parse_script
from .runtime import conversions, operations
from .runtime.completion import JSThrow
from .runtime.errors import make_error, throw_error
from .runtime.functions import create_builtin_function
from .runtime.objects import JSObject
from .runtime.realm import Realm, create_realm
from .runtime.symbols import Symbol

__all__ = ["PythonEngine"]


def to_engine(value: Any, agent: Agent) -> Any:
    """An API value as an engine value of ``agent``."""
    kind = type(value)
    if value is None or value is Undefined:
        return Undefined
    if value is Null or kind is bool or kind is float:
        return value
    if isinstance(value, BigInt):
        return value
    if kind is str:
        return to_code_units(value)
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            return float("inf") if value > 0 else float("-inf")
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return to_code_units(str.__str__(value))
    if isinstance(value, ObjectHandle):
        if value._realm.agent is not agent:
            raise TypeError("the object belongs to another agent")
        return value._object
    if isinstance(value, Symbol):
        return value
    raise TypeError(f"cannot pass a {kind.__name__} to JavaScript")


def to_api(value: Any, realm: Realm) -> Any:
    """An engine value as it leaves the engine."""
    if type(value) is str:
        return from_code_units(value)
    if isinstance(value, JSObject):
        return ObjectHandle(value, realm)
    return value


def _data_property(obj: Any, key: str) -> Any:
    """A data property found on ``obj`` or its prototypes without running
    JS, or ``None``.
    """
    while isinstance(obj, JSObject):
        prop = obj.properties.get(key)
        if prop is not None:
            return prop.value
        obj = obj.prototype
    return None


def _describe(value: Any) -> tuple[str | None, str]:
    """The ``name`` and message of a thrown value, without running JS."""
    if isinstance(value, JSObject):
        name = _data_property(value, "name")
        message = _data_property(value, "message")
        if type(name) is str or type(message) is str:
            return (
                from_code_units(name) if type(name) is str else None,
                from_code_units(message) if type(message) is str else "",
            )
        return None, f"[object {value.builtin_tag}]"
    if isinstance(value, Symbol):
        return None, from_code_units(value.descriptive_string())
    if type(value) is str:
        return None, from_code_units(value)
    # The conversions of the other primitives run no JS and never yield.
    generator = conversions.to_string(value)
    try:
        next(generator)
    except StopIteration as stop:
        return None, stop.value
    raise AssertionError("a primitive conversion yielded")


class ObjectHandle(api_values.Object):
    """A JS object outside the engine."""

    __slots__ = ("_object", "_realm")

    def __init__(self, obj: Any, realm: Realm) -> None:
        self._object = obj
        self._realm = realm

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ObjectHandle):
            return NotImplemented
        return self._object is other._object

    def __hash__(self) -> int:
        return id(self._object)

    def __repr__(self) -> str:
        return f"<js.Object {self._object.builtin_tag}>"

    def _run(
        self,
        generator: Generator[Any, Any, Any],
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> Any:
        agent = self._realm.agent
        try:
            result = agent.run(generator, realm=self._realm, progress=progress)
        except JSThrow as thrown:
            raise agent.thrown_exception(
                self._realm, thrown.value, thrown.frames
            ) from None
        except NotImplementedError as error:
            error.from_engine = True  # a host function lets it pass
            raise
        return to_api(result, self._realm)

    def _value(self, value: Any) -> Any:
        return to_engine(value, self._realm.agent)

    def get(self, key: Any) -> Any:
        return self._run(_get(self._object, self._value(key)))

    def set(self, key: Any, value: Any) -> None:
        self._run(_set(self._object, self._value(key), self._value(value)))

    def has(self, key: Any) -> bool:
        return self._run(_has(self._object, self._value(key)))

    def delete(self, key: Any) -> bool:
        return self._run(_delete(self._object, self._value(key)))

    def keys(self) -> list[str]:
        obj = self._object
        agent = self._realm.agent
        try:
            found = agent.run(
                operations.enumerable_own_properties(obj, "key"), realm=self._realm
            )
        except JSThrow as thrown:
            raise agent.thrown_exception(
                self._realm, thrown.value, thrown.frames
            ) from None
        return [from_code_units(key) for key in found]

    def call(self, this: Any = None, *args: Any) -> Any:
        return self._call(this, args, None)

    def _call(
        self,
        this: Any,
        args: tuple[Any, ...],
        progress: Callable[[ProgressEvent], object] | None,
    ) -> Any:
        values = [self._value(a) for a in args]
        return self._run(_call(self._object, self._value(this), values), progress)

    def construct(self, *args: Any) -> Any:
        return self._run(_construct(self._object, [self._value(a) for a in args]))

    @property
    def is_callable(self) -> bool:
        return self._object.call is not None


# The operations of a handle, each a generator, so that what they throw is
# thrown inside the run.


def _get(obj: Any, key: Any) -> Generator[Any, Any, Any]:
    key = yield conversions.to_property_key(key)
    return (yield operations.get(obj, key))


def _set(obj: Any, key: Any, value: Any) -> Generator[Any, Any, None]:
    key = yield conversions.to_property_key(key)
    yield operations.set(obj, key, value)


def _has(obj: Any, key: Any) -> Generator[Any, Any, bool]:
    key = yield conversions.to_property_key(key)
    return (yield operations.has_property(obj, key))


def _delete(obj: Any, key: Any) -> Generator[Any, Any, bool]:
    key = yield conversions.to_property_key(key)
    return (yield obj.delete(key))


def _call(obj: Any, this: Any, args: list[Any]) -> Generator[Any, Any, Any]:
    return (yield operations.call(obj, this, args))


def _construct(obj: Any, args: list[Any]) -> Generator[Any, Any, Any]:
    if obj.construct is None:
        raise throw_error("TypeError", "Value is not a constructor")
    return (yield operations.construct(obj, args))


#: Parsed scripts by source text, for embedders (and the test262 runner) that
#: run the same files in many realms. Trees are not changed by evaluation.
_CACHE_UNITS = 4 << 20
_cache: dict[str, Any] = {}
_cached_units = 0


def _parse(source: str) -> Any:
    global _cached_units
    program = _cache.pop(source, None)
    if program is None:
        program = parse_script(source)
        if len(source) > _CACHE_UNITS // 4:
            return program
        _cached_units += len(source)
        while _cached_units > _CACHE_UNITS and _cache:
            oldest = next(iter(_cache))
            _cached_units -= len(oldest)
            del _cache[oldest]
    _cache[source] = program  # the most recently used is last
    return program


class _HostRealm:
    """A realm as ``js.api.Realm``."""

    def __init__(self, realm: Realm) -> None:
        self._realm = realm

    @property
    def global_object(self) -> api_values.Object:
        return ObjectHandle(self._realm.global_object, self._realm)

    def evaluate_script(
        self,
        source: str,
        *,
        url: str | None = None,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> Any:
        realm = self._realm
        agent = realm.agent
        record = ScriptRecord(realm, to_code_units(source), url)
        try:
            program = _parse(record.source)
        except JSSyntaxError as error:
            value = make_error("SyntaxError", error.message, realm)
            frame = errors.StackFrame("", url, error.line, error.column + 1)
            raise agent.thrown_exception(realm, value, (frame,)) from None
        try:
            result = agent.run(
                script_evaluation(program, record),
                realm=realm,
                progress=progress,
                resource=url,
            )
        except JSThrow as thrown:
            raise agent.thrown_exception(realm, thrown.value, thrown.frames) from None
        except NotImplementedError as error:
            error.from_engine = True
            raise
        return to_api(result, realm)

    def compile_module(self, source: str, *, url: str | None = None) -> Any:
        from .api_modules import compile_module

        return compile_module(self._realm, source, url)

    def host_function(
        self, fn: Callable[..., Any], name: str | None = None, length: int = 0
    ) -> api_values.Object:
        if name is None:
            name = getattr(fn, "__name__", "")
            name = name if name.isidentifier() else ""
        realm = self._realm

        def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
            return _call_host(realm, fn, args)

        function = create_builtin_function(
            behaviour, length, to_code_units(name), realm=realm
        )
        return ObjectHandle(function, realm)

    def call(
        self,
        function: api_values.Object,
        this: Any = None,
        *args: Any,
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> Any:
        if not isinstance(function, ObjectHandle):
            raise TypeError("function must be a js.Object")
        if function._realm.agent is not self._realm.agent:
            raise TypeError("the function belongs to another agent")
        return function._call(this, args, progress)

    # Promises (JS round 3, js-promises step): add below, never above.

    def create_promise(
        self,
    ) -> tuple[api_values.Object, Callable[..., None], Callable[..., None]]:
        from .runtime.promises import new_intrinsic_promise_capability

        realm = self._realm
        capability = new_intrinsic_promise_capability(realm)
        resolver = ObjectHandle(capability.resolve, realm)
        rejecter = ObjectHandle(capability.reject, realm)

        def resolve(value: Any = None) -> None:
            resolver.call(None, value)

        def reject(reason: Any = None) -> None:
            if isinstance(reason, errors.ThrowError):
                reason = to_api(_thrown_value(reason, realm), realm)
            elif isinstance(reason, errors.ThrownError):
                reason = reason.value
            rejecter.call(None, reason)

        return ObjectHandle(capability.promise, realm), resolve, reject

    def _promise(self, handle: api_values.Object) -> Any:
        from .runtime.promises import is_promise

        if (
            not isinstance(handle, ObjectHandle)
            or handle._realm.agent is not self._realm.agent
            or not is_promise(handle._object)
        ):
            raise TypeError("not a promise of this agent")
        return handle._object

    def promise_state(self, promise: api_values.Object) -> str:
        return self._promise(promise).state

    def promise_result(self, promise: api_values.Object) -> Any:
        return to_api(self._promise(promise).result, self._realm)

    # Modules (JS round 3, js-modules step): add below, never above.

    def create_json_module(self, source: str, *, url: str | None = None) -> Any:
        from .api_modules import create_json_module

        return create_json_module(self._realm, source, url)

    def create_synthetic_module(
        self,
        export_names: Any,
        evaluate: Callable[[Any], object] | None = None,
        *,
        url: str | None = None,
    ) -> Any:
        from .api_modules import create_synthetic_module

        return create_synthetic_module(self._realm, export_names, evaluate, url)

    # Binary data (JS round 3 wave 2, js-typed-arrays step): add below, never above.

    def create_array_buffer(
        self, data: Any = b"", *, max_byte_length: int | None = None
    ) -> api_values.Object:
        from .runtime.buffers import allocate_array_buffer

        content = memoryview(data).tobytes()
        if max_byte_length is not None and len(content) > max_byte_length:
            raise ValueError("data is longer than max_byte_length")
        realm = self._realm
        prototype = realm.intrinsics["%ArrayBuffer.prototype%"]
        try:
            buffer = allocate_array_buffer(
                realm, prototype, len(content), max_byte_length, charge=False
            )
        except JSThrow as thrown:
            raise realm.agent.thrown_exception(realm, thrown.value) from None
        buffer.view[: len(content)] = content
        return ObjectHandle(buffer, realm)

    def _binary(self, handle: api_values.Object) -> Any:
        if (
            not isinstance(handle, ObjectHandle)
            or handle._realm.agent is not self._realm.agent
        ):
            raise TypeError("not an object of this agent")
        return handle._object

    def _array_buffer(self, handle: api_values.Object) -> Any:
        from .runtime.buffers import ArrayBufferObject

        buffer = self._binary(handle)
        if not isinstance(buffer, ArrayBufferObject):
            raise TypeError("not an ArrayBuffer")
        return buffer

    def buffer_view(self, value: api_values.Object) -> memoryview:
        from .runtime.buffers import ArrayBufferObject, DataViewObject
        from .runtime.typed_arrays import TypedArrayObject

        obj = self._binary(value)
        if isinstance(obj, ArrayBufferObject):
            buffer, start, length = obj, 0, obj.byte_length
        elif isinstance(obj, TypedArrayObject):
            buffer, start = obj.buffer, obj.byte_offset
            count = obj.length()
            length = None if count is None else count * obj.element.size
        elif isinstance(obj, DataViewObject):
            buffer, start, length = obj.buffer, obj.byte_offset, obj.length()
        else:
            raise TypeError("not an ArrayBuffer, typed array or DataView")
        if buffer.view is None or length is None:
            raise TypeError("the ArrayBuffer is detached or out of bounds")
        return buffer.view[start : start + length]

    def detach_array_buffer(self, buffer: api_values.Object) -> None:
        from .runtime.buffers import detach_array_buffer

        obj = self._array_buffer(buffer)
        if obj.data is not None:
            detach_array_buffer(obj)

    def is_detached_buffer(self, buffer: api_values.Object) -> bool:
        return self._array_buffer(buffer).data is None

    # Compiled functions (JS round 4 wave 2, js-node-interop step).

    def compile_function(
        self,
        parameters: Sequence[str],
        body: str,
        *,
        url: str | None = None,
    ) -> api_values.Object:
        """``body`` as the *FunctionBody* of a function, parsed by itself
        (``js.api.Realm.compile_function``).
        """
        from .builtins.function import compile_function

        realm = self._realm
        try:
            function = compile_function(
                realm,
                [to_code_units(name) for name in parameters],
                to_code_units(body),
                url,
            )
        except JSSyntaxError as error:
            value = make_error("SyntaxError", error.message, realm)
            frame = errors.StackFrame("", url, error.line, error.column + 1)
            raise realm.agent.thrown_exception(realm, value, (frame,)) from None
        return ObjectHandle(function, realm)


def _thrown_value(error: errors.ThrowError, realm: Realm) -> Any:
    """The value a host function's ``ThrowError`` throws."""
    name = getattr(type(error), "name", None)
    if name is None:
        return to_engine(error.value, realm.agent)
    native = make_error(name, error.message, realm)  # type: ignore[attr-defined]
    if isinstance(error, errors.AggregateError):
        values = [to_engine(value, realm.agent) for value in error.errors]
        native.define_hidden("errors", operations.create_array_from_list(values, realm))
    return native


def _call_host(realm: Realm, fn: Callable[..., Any], args: list[Any]) -> Any:
    """Call a host function and turn what it does into JS (ADR 0040,
    "Errors"). ``BaseException``, which ``Terminated`` and
    ``ProgressCancelled`` are, passes through.
    """
    agent = realm.agent
    arguments = [to_api(value, realm) for value in args]
    try:
        try:
            return to_engine(fn(*arguments), agent)
        except errors.ThrowError as error:
            value = _thrown_value(error, realm)
        except errors.ThrownError as error:
            # A JS exception the host function let through goes on as it was.
            value = to_engine(error.value, agent)
    except Exception as error:
        # A script the host function ran may use what is not written yet.
        if agent.is_stopping(error) or getattr(error, "from_engine", False):
            raise
        agent.report_error(error)
        raise throw_error("Error", "Host function failed", realm) from None
    raise JSThrow(value)


class _HostAgent(Agent):
    """An agent as ``js.api.Agent``."""

    def __init__(
        self, limits: Limits | None, hooks: HostHooks | None, can_block: bool
    ) -> None:
        super().__init__(limits)
        self.hooks = HostHooks() if hooks is None else hooks
        self.can_block = can_block
        self._first_realm: Realm | None = None

    def create_realm(self) -> _HostRealm:
        realm = create_realm(self)
        if self._first_realm is None:
            self._first_realm = realm
        return _HostRealm(realm)

    def thrown_exception(
        self, realm: Any, value: Any, frames: Any = None
    ) -> BaseException:
        name, message = _describe(value)
        return errors.ThrownError(to_api(value, realm), message, frames or (), name)

    def enqueue_microtask(
        self, callback: Callable[[], Any] | api_values.Object
    ) -> None:
        if isinstance(callback, ObjectHandle):
            function = to_engine(callback, self)
            if function.call is None:
                raise TypeError("the microtask is not a function")
            self.enqueue_job(lambda: function.call(Undefined, []), callback._realm)
            return
        if not callable(callback):
            raise TypeError("the microtask is not callable")

        def job() -> Generator[Any, Any, None]:
            yield from ()
            try:
                callback()
            except Exception as error:
                if self.is_stopping(error):
                    raise
                self.report_error(error)

        self.enqueue_job(job, self._first_realm)

    # Promises (JS round 3, js-promises step): add below, never above.

    def make_job_callback(self, callback: Any) -> Any:
        hook = self.hooks.make_job_callback
        if hook is None:
            return None
        from .runtime.surrounding import current_realm

        try:
            return hook(ObjectHandle(callback, current_realm()))
        except Exception as error:
            if self.is_stopping(error):
                raise
            self.report_error(error)
            return None

    def call_job_callback(
        self, host_defined: Any, callback: Any, this: Any, args: list[Any]
    ) -> Generator[Any, Any, Any]:
        hook = self.hooks.call_job_callback
        if hook is None:
            return super().call_job_callback(host_defined, callback, this, args)
        return self._call_job_hook(hook, host_defined, callback, this, args)

    def _call_job_hook(
        self,
        hook: Callable[..., Any],
        host_defined: Any,
        callback: Any,
        this: Any,
        args: list[Any],
    ) -> Generator[Any, Any, Any]:
        from functools import partial

        from .runtime.surrounding import current_realm

        yield from ()
        realm = current_realm()
        bound = partial(hook, host_defined, ObjectHandle(callback, realm))
        return _call_host(realm, bound, [this, *args])

    def track_promise_rejection(self, promise: Any, operation: str) -> None:
        hook = self.hooks.promise_rejection_tracker
        if hook is None:
            return
        from .runtime.surrounding import current_realm

        try:
            hook(ObjectHandle(promise, current_realm()), operation)
        except Exception as error:
            if self.is_stopping(error):
                raise
            self.report_error(error)

    # Modules (JS round 3 wave 2, js-import step): the host of ``import()``.

    def module_host(self) -> Any:
        from .api_modules import _Host

        return _Host(self)


class PythonEngine:
    """The pure Python reference engine."""

    name = "python"
    version = __version__
    features: frozenset[str] = frozenset()

    def create_agent(
        self,
        *,
        limits: Limits | None = None,
        hooks: HostHooks | None = None,
        can_block: bool = False,
    ) -> _HostAgent:
        return _HostAgent(limits, hooks, can_block)
