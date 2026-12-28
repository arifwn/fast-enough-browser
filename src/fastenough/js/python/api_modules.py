"""``js.api`` modules on the reference engine: the handles and the adapter
from the embedder's hooks to the engine's :class:`~.runtime.modules.ModuleHost`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from fastenough.js.api import errors
from fastenough.js.api.modules import ModuleRequest
from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.api.values import Undefined

from .engine import ObjectHandle, _call_host, _HostRealm, _thrown_value, to_engine
from .interpreter.modules import parse_json_module, parse_source_text_module
from .parser import JSSyntaxError
from .runtime.completion import JSThrow
from .runtime.descriptors import PropertyDescriptor
from .runtime.errors import make_error
from .runtime.modules import (
    CyclicModuleRecord,
    ModuleHost,
    ScriptReferrer,
    SyntheticModuleRecord,
    evaluate_module,
    get_module_namespace,
    is_graph_async,
    link,
    load_requested_modules,
)
from .runtime.promises import (
    fulfill_promise,
    new_intrinsic_promise_capability,
    reject_promise,
)

__all__ = ["compile_module", "create_json_module", "create_synthetic_module"]


def _run(
    realm: Any,
    function: Callable[[], Any],
    steps: Any = None,
    progress: Any = None,
    resource: str | None = None,
) -> Any:
    """Run ``function``, or the driver call ``steps``, in a run of the realm's
    agent; what it throws comes out as a ``ThrownError``.
    """
    if steps is None:

        def call() -> Any:
            yield from ()
            return function()

        steps = call()
    agent = realm.agent
    try:
        return agent.run(steps, realm=realm, progress=progress, resource=resource)
    except JSThrow as thrown:
        raise agent.thrown_exception(realm, thrown.value, thrown.frames) from None
    except NotImplementedError as error:
        error.from_engine = True
        raise


def _as_throw(error: BaseException, realm: Any) -> JSThrow:
    """What the script sees for an exception of the host's (ADR 0040,
    "Errors").
    """
    if isinstance(error, errors.ThrowError):
        return JSThrow(_thrown_value(error, realm))
    if isinstance(error, errors.ThrownError):
        thrown = JSThrow(to_engine(error.value, realm.agent))
        thrown.frames = error.frames or None
        return thrown
    realm.agent.report_error(error)
    return JSThrow(make_error("Error", "Host function failed", realm))


class _Host(ModuleHost):
    """The module hooks of an agent."""

    def __init__(self, agent: Any) -> None:
        self.agent = agent

    def supported_attributes(self) -> tuple[str, ...]:
        hook = self.agent.hooks.get_supported_import_attributes
        if hook is None:
            return ()
        return tuple(str(key) for key in hook())

    def load(
        self,
        referrer: Any,
        request: Any,
        host_defined: Any,
        finish: Callable[[Any], None],
    ) -> None:
        hook = self.agent.hooks.load_imported_module
        if hook is None:
            super().load(referrer, request, host_defined, finish)
            return
        realm = referrer.realm
        if referrer.handle is None:  # a script or the realm, for ``import()``
            referrer.handle = _Script(referrer)
        settled = [False]

        def settle(result: Any) -> None:
            """The embedder's ``finish``."""
            if settled[0]:
                return
            if isinstance(result, _Module):
                if result._record.realm.agent is not self.agent:
                    raise TypeError("the module belongs to another agent")
                value: Any = result._record
            elif isinstance(result, Exception):
                value = None
            else:
                raise TypeError("finish() takes a module or an exception")
            settled[0] = True

            def complete() -> None:
                finish(_as_throw(result, realm) if value is None else value)

            _run(realm, complete)

        specifier = from_code_units(request.specifier)
        attributes = {
            from_code_units(key): from_code_units(value)
            for key, value in request.attributes
        }
        try:
            found = hook(referrer.handle, specifier, attributes, host_defined, settle)
        except Exception as error:
            if (
                settled[0]  # it was ``finish`` that raised
                or self.agent.is_stopping(error)
                or getattr(error, "from_engine", False)
            ):
                raise
            settle(error)
            return
        if found is not None:
            settle(found)

    def import_meta(self, module: Any, meta: Any) -> None:
        hooks = self.agent.hooks
        realm = module.realm
        properties = hooks.get_import_meta_properties
        finalize = hooks.finalize_import_meta
        handle = module.handle

        def fill() -> None:
            if properties is not None:
                for key, value in properties(handle).items():
                    meta.properties[to_code_units(key)] = PropertyDescriptor(
                        to_engine(value, realm.agent), True, True, True
                    )
            if finalize is not None:
                finalize(ObjectHandle(meta, realm), handle)

        if properties is not None or finalize is not None:
            _call_host(realm, fill, [])


class _Script:
    """``js.api.Script``: handles of one script are equal."""

    def __init__(self, referrer: ScriptReferrer) -> None:
        self._referrer = referrer

    def __repr__(self) -> str:
        return f"<js.Script {self.url}>"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _Script):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def _key(self) -> tuple[int, int]:
        return id(self._referrer.record), id(self._referrer.realm)

    @property
    def url(self) -> str | None:
        return self._referrer.url

    @property
    def realm(self) -> _HostRealm:
        return _HostRealm(self._referrer.realm)


class _Module:
    """``js.api.Module``."""

    def __init__(self, record: Any) -> None:
        self._record = record
        self._load_error: errors.ThrownError | None = None
        record.handle = self

    def __repr__(self) -> str:
        return f"<js.Module {self.url} {self.status}>"

    @property
    def url(self) -> str | None:
        return self._record.url

    @property
    def requests(self) -> tuple[ModuleRequest, ...]:
        record = self._record
        if not isinstance(record, CyclicModuleRecord):
            return ()
        return tuple(
            ModuleRequest(
                from_code_units(request.specifier),
                {
                    from_code_units(key): from_code_units(value)
                    for key, value in request.attributes
                },
            )
            for request in record.requested_modules
        )

    @property
    def status(self) -> str:
        return self._record.status

    @property
    def error(self) -> errors.ThrownError | None:
        record = self._record
        thrown = record.evaluation_error
        if thrown is None:
            return None
        realm = record.realm
        return realm.agent.thrown_exception(realm, thrown.value, thrown.frames)

    @property
    def load_error(self) -> errors.ThrownError | None:
        return self._load_error

    def load(self, host_value: Any = None) -> ObjectHandle:
        record = self._record
        realm = record.realm
        self._load_error = None
        capability = new_intrinsic_promise_capability(realm)

        def done(thrown: JSThrow | None) -> None:
            if thrown is None:
                fulfill_promise(capability.promise, Undefined)
                return
            self._load_error = realm.agent.thrown_exception(
                realm, thrown.value, thrown.frames
            )
            reject_promise(capability.promise, thrown.value)

        _run(realm, lambda: load_requested_modules(record, host_value, done))
        return ObjectHandle(capability.promise, realm)

    def link(self) -> None:
        record = self._record
        _run(record.realm, lambda: link(record))

    def evaluate(self, progress: Any = None) -> ObjectHandle:
        record = self._record
        promise = _run(
            record.realm, None, evaluate_module(record), progress, record.url
        )
        return ObjectHandle(promise, record.realm)

    @property
    def namespace(self) -> ObjectHandle:
        record = self._record
        if record.status in ("new", "unlinked", "linking") and isinstance(
            record, CyclicModuleRecord
        ):
            raise ValueError("the module is not linked")
        namespace = _run(record.realm, lambda: get_module_namespace(record))
        return ObjectHandle(namespace, record.realm)

    def set_export(self, name: str, value: Any) -> None:
        record = self._record
        if not isinstance(record, SyntheticModuleRecord):
            raise TypeError("not a synthetic module")
        try:
            record.set_export(to_code_units(name), to_engine(value, record.realm.agent))
        except KeyError:
            raise KeyError(name) from None

    def is_graph_async(self) -> bool:
        record = self._record
        if record.status in ("new", "unlinked", "linking"):
            raise ValueError("the module is not linked")
        return is_graph_async(record)


def compile_module(realm: Any, source: str, url: str | None) -> _Module:
    units = to_code_units(source)
    try:
        record = parse_source_text_module(units, realm, url, _Host(realm.agent))
    except JSSyntaxError as error:
        value = make_error("SyntaxError", error.message, realm)
        frame = errors.StackFrame("", url, error.line, error.column + 1)
        raise realm.agent.thrown_exception(realm, value, (frame,)) from None
    return _Module(record)


def create_json_module(realm: Any, source: str, url: str | None) -> _Module:
    units = to_code_units(source)
    record = _run(realm, lambda: parse_json_module(units, realm, url))
    record.host = _Host(realm.agent)
    return _Module(record)


def create_synthetic_module(
    realm: Any,
    export_names: Iterable[str],
    evaluate: Callable[[Any], object] | None,
    url: str | None,
) -> _Module:
    if isinstance(export_names, str | Mapping):
        raise TypeError("export_names must be a list of names")
    names = [to_code_units(name) for name in export_names]

    def steps(record: SyntheticModuleRecord) -> None:
        # Not ``_call_host``, which would drop the frames of a script's error.
        agent = record.realm.agent
        try:
            evaluate(record.handle)
        except Exception as error:
            if agent.is_stopping(error) or getattr(error, "from_engine", False):
                raise
            raise _as_throw(error, record.realm) from None

    record = SyntheticModuleRecord(
        realm, names, None if evaluate is None else steps, url, _Host(realm.agent)
    )
    return _Module(record)
