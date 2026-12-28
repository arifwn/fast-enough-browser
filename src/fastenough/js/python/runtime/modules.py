"""Module records, loading, linking and evaluation
(``sec-abstract-module-records``, ``sec-cyclic-module-records``,
``sec-synthetic-module-records``).

Source Text Module Records, which need the evaluator, are in
``interpreter.modules``. Every walk over a module graph has a stack of its
own: the graph is a script's data, so nothing here recurses on it.

``[[RequestedModules]]``, ``[[LoadedModules]]`` and the import and export
entries hold engine strings. ``status`` is one of the specification's words.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Generator
from dataclasses import dataclass
from typing import Any

from fastenough.js.api.errors import StackFrame
from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import Undefined

from .completion import JSThrow
from .environments import Binding, DeclarativeEnvironment, uninitialized
from .errors import (
    throw_error,
    throw_reference_error,
    throw_syntax_error,
    throw_type_error,
)
from .functions import arg, create_builtin_function
from .namespace import ModuleNamespace
from .promises import (
    fulfill_promise,
    new_intrinsic_promise_capability,
    perform_promise_then,
    reject_promise,
)

__all__ = [
    "ALL_BUT_DEFAULT",
    "AMBIGUOUS",
    "NAMESPACE",
    "CyclicModuleRecord",
    "ExportEntry",
    "ImportBinding",
    "ImportEntry",
    "ModuleEnvironment",
    "ModuleHost",
    "ModuleRecord",
    "ModuleRequest",
    "ResolvedBinding",
    "ScriptReferrer",
    "SyntheticModuleRecord",
    "binding_value",
    "evaluate_module",
    "get_imported_module",
    "get_module_namespace",
    "is_graph_async",
    "link",
    "load_requested_modules",
]


class _Sentinel:
    """A value of an entry field that no export name can be equal to."""

    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


#: An ``[[ImportName]]`` or binding name standing for a whole namespace.
NAMESPACE = _Sentinel("namespace")
#: The ``[[ImportName]]`` of ``export * from``.
ALL_BUT_DEFAULT = _Sentinel("all-but-default")
#: The result of ``ResolveExport`` for conflicting ``export *``.
AMBIGUOUS = _Sentinel("ambiguous")
#: An ``[[AsyncEvaluationOrder]]`` of an asynchronous evaluation that is over.
DONE = _Sentinel("done")

#: ``IncrementModuleAsyncEvaluationCount``: only the order within one agent
#: matters, so one counter serves them all.
_async_order = itertools.count()


@dataclass(frozen=True, slots=True)
class ModuleRequest:
    """A ModuleRequest Record: the specifier and the attributes, sorted by
    key so that equal requests are equal (``sec-modulerequestsequal``).
    """

    specifier: str
    attributes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ImportEntry:
    """An ImportEntry Record. ``line`` and ``column`` are only for errors."""

    request: ModuleRequest
    import_name: Any
    local_name: str
    line: int = 0
    column: int = 0


@dataclass(frozen=True, slots=True)
class ExportEntry:
    """An ExportEntry Record; ``None`` fields are the specification's null."""

    export_name: str | None
    request: ModuleRequest | None = None
    import_name: Any = None
    local_name: str | None = None
    line: int = 0
    column: int = 0


@dataclass(frozen=True, slots=True)
class ResolvedBinding:
    module: Any
    binding_name: Any


class ModuleHost:
    """What a module asks of its host. The default loads nothing and supports
    no import attributes (the specification's default).
    """

    def supported_attributes(self) -> tuple[str, ...]:
        return ()

    def load(
        self,
        referrer: Any,
        request: ModuleRequest,
        host_defined: Any,
        finish: Callable[[Any], None],
    ) -> None:
        """``HostLoadImportedModule``: call ``finish`` with a module record or
        a ``JSThrow``, now or later.
        """
        # Node's words for a module that cannot be found, and why.
        importer = f" imported from {referrer.url}" if referrer.url else ""
        finish(
            JSThrow(
                _type_error_value(
                    referrer.realm,
                    f"Cannot find module '{from_code_units(request.specifier)}'"
                    f"{importer} (there is no module loader)",
                )
            )
        )

    def import_meta(self, module: Any, meta: Any) -> None:
        """``HostGetImportMetaProperties`` and ``HostFinalizeImportMeta``."""


def _type_error_value(realm: Any, message: str) -> Any:
    return throw_type_error(message, realm).value


def binding_value(module: Any, binding_name: Any) -> Any:
    """The value behind a resolved binding, a ``ReferenceError`` while it is
    not initialized.
    """
    if binding_name is NAMESPACE:
        return get_module_namespace(module)
    env = module.environment
    if env is None:
        raise throw_reference_error("Cannot access a module before it is linked")
    value = env.bindings[binding_name].value
    if value is None:
        raise uninitialized(_public_name(binding_name))
    return value


def _public_name(name: str) -> str:
    # V8 names the binding of ``export default <expression>`` "default".
    return "default" if name == "*default*" else name


class ImportBinding(Binding):
    """An indirect binding made by ``CreateImportBinding``. It looks the
    target up on each read, since in a cycle the target's environment may not
    exist yet when the binding is made. It is never writable.
    """

    __slots__ = ("module", "name")

    def __init__(self, module: Any, name: str) -> None:
        self.module = module
        self.name = name
        self.mutable = False
        self.strict = True
        self.deletable = False

    @property
    def value(self) -> Any:
        env = self.module.environment
        if env is None:
            return None
        binding = env.bindings.get(self.name)
        return None if binding is None else binding.value


class ModuleEnvironment(DeclarativeEnvironment):
    """``sec-module-environment-records``."""

    __slots__ = ()

    def has_this_binding(self) -> bool:
        return True

    def get_this_binding(self) -> Any:
        return Undefined

    def create_import_binding(self, name: str, module: Any, target: str) -> None:
        """``CreateImportBinding``."""
        self.bindings[name] = ImportBinding(module, target)

    def set_mutable_binding(self, name: str, value: Any, strict: bool) -> None:
        if type(self.bindings.get(name)) is ImportBinding:
            raise throw_type_error("Assignment to constant variable.")
        super().set_mutable_binding(name, value, strict)


class ScriptReferrer:
    """The referrer of an ``import()`` that is not in module code: a script
    (``record`` is its ``ScriptRecord``) or, when no script or module is
    active, the realm. ``handle`` is the API layer's.
    """

    __slots__ = ("handle", "realm", "record", "url")

    def __init__(self, realm: Any, url: str | None, record: Any = None) -> None:
        self.realm = realm
        self.url = url
        self.record = record
        self.handle: Any = None


class ModuleRecord:
    """An Abstract Module Record. ``url`` is the host's name for it, ``host``
    the :class:`ModuleHost` of the module and ``handle`` whatever the API
    layer keeps with it.
    """

    #: Whether it is a Cyclic Module Record.
    cyclic = False

    def __init__(self, realm: Any, url: str | None, host: ModuleHost) -> None:
        self.realm = realm
        self.url = url
        self.host = host
        self.handle: Any = None
        self.environment: ModuleEnvironment | None = None
        self.namespace: ModuleNamespace | None = None
        self.status = "new"
        #: The ``JSThrow`` of a failed evaluation.
        self.evaluation_error: JSThrow | None = None

    # ``GetExportedNames`` and ``ResolveExport`` are given as steps: a
    # generator that yields the steps of another module for each recursive
    # call, run by ``_trampoline``.

    def exported_names_steps(self, star_set: set[Any]) -> Generator[Any, Any, Any]:
        raise NotImplementedError

    def resolve_export_steps(
        self, name: str, resolve_set: set[Any], circular: list[bool]
    ) -> Generator[Any, Any, Any]:
        raise NotImplementedError


def _trampoline(agent: Any, steps: Generator[Any, Any, Any]) -> Any:
    stack = [steps]
    value: Any = None
    while True:
        agent.charge(1)
        try:
            request = stack[-1].send(value)
        except StopIteration as stop:
            stack.pop()
            if not stack:
                return stop.value
            value = stop.value
        else:
            stack.append(request)
            value = None


def get_exported_names(module: ModuleRecord) -> list[str]:
    """``GetExportedNames``."""
    agent = module.realm.agent
    return list(_trampoline(agent, module.exported_names_steps(set())))


def resolve_export(
    module: ModuleRecord, name: str, circular: list[bool] | None = None
) -> Any:
    """``ResolveExport``: a :class:`ResolvedBinding`, ``None`` or
    ``AMBIGUOUS``. ``circular`` gets ``True`` appended if an import cycle was
    met.
    """
    agent = module.realm.agent
    circular = [] if circular is None else circular
    return _trampoline(agent, module.resolve_export_steps(name, set(), circular))


def get_imported_module(module: Any, request: ModuleRequest) -> ModuleRecord:
    """``GetImportedModule``."""
    return module.loaded_modules[request]


def get_module_namespace(module: ModuleRecord) -> ModuleNamespace:
    """``GetModuleNamespace``."""
    namespace = module.namespace
    if namespace is None:
        exports = {}
        for name in sorted(get_exported_names(module)):
            resolution = resolve_export(module, name)
            if type(resolution) is ResolvedBinding:
                exports[name] = (resolution.module, resolution.binding_name)
        namespace = module.namespace = ModuleNamespace(exports)
    return namespace


# Synthetic modules


class SyntheticModuleRecord(ModuleRecord):
    """``sec-synthetic-module-records``. ``steps(module)`` is the
    ``[[EvaluationSteps]]``, a plain function run once. The environment is
    made at once, with every export ``undefined``, so that the host may set
    exports at any time; no script can see it before ``Link``.
    """

    def __init__(
        self,
        realm: Any,
        export_names: list[str],
        steps: Callable[[SyntheticModuleRecord], None] | None,
        url: str | None = None,
        host: ModuleHost | None = None,
    ) -> None:
        super().__init__(realm, url, host or ModuleHost())
        self.export_names = list(dict.fromkeys(export_names))
        self.evaluation_steps = steps
        self.environment = env = ModuleEnvironment(realm.intrinsics["%GlobalEnv%"])
        for name in self.export_names:
            env.create_mutable_binding(name)
            env.initialize_binding(name, Undefined)
        #: Whether the evaluation steps have run, and with what result.
        self.evaluated = False
        self.status = "unlinked"

    def set_export(self, name: str, value: Any) -> None:
        """``SetSyntheticModuleExport``."""
        if name not in self.export_names:
            raise KeyError(from_code_units(name))
        self.environment.bindings[name].value = value

    def exported_names_steps(self, star_set: set[Any]) -> Generator[Any, Any, Any]:
        yield from ()
        return list(self.export_names)

    def resolve_export_steps(
        self, name: str, resolve_set: set[Any], circular: list[bool]
    ) -> Generator[Any, Any, Any]:
        yield from ()
        if name in self.export_names:
            return ResolvedBinding(self, name)
        return None


# Cyclic modules


class CyclicModuleRecord(ModuleRecord):
    """``sec-cyclic-module-records``. A subclass gives the export entries and
    ``initialize_environment`` and ``execute_module(capability=None)`` (a
    driver call; with a capability, for a module with top-level ``await``).
    """

    cyclic = True

    def __init__(self, realm: Any, url: str | None, host: ModuleHost) -> None:
        super().__init__(realm, url, host)
        self.requested_modules: list[ModuleRequest] = []
        self.loaded_modules: dict[ModuleRequest, ModuleRecord] = {}
        self.dfs_ancestor_index = 0
        self.cycle_root: CyclicModuleRecord | None = None
        self.has_tla = False
        #: ``[[AsyncEvaluationOrder]]``: ``None`` for unset, an ``int``, or
        #: :data:`DONE`.
        self.async_evaluation_order: Any = None
        self.pending_async_dependencies = 0
        self.async_parent_modules: list[CyclicModuleRecord] = []
        self.top_level_capability: Any = None

    def initialize_environment(self) -> None:
        raise NotImplementedError

    def execute_module(self, capability: Any = None) -> Generator[Any, Any, None]:
        raise NotImplementedError


class SourceExports(CyclicModuleRecord):
    """``GetExportedNames`` and ``ResolveExport`` of a Source Text Module
    Record, over its export entries.
    """

    def __init__(self, realm: Any, url: str | None, host: ModuleHost) -> None:
        super().__init__(realm, url, host)
        self.local_exports: dict[str, ExportEntry] = {}
        self.indirect_exports: dict[str, ExportEntry] = {}
        self.star_exports: list[ExportEntry] = []
        #: Resolutions reached through local and indirect entries only, which
        #: no resolve set can change, so that a long chain of re-exports is
        #: walked once.
        self.resolved: dict[str, ResolvedBinding] = {}

    def exported_names_steps(self, star_set: set[Any]) -> Generator[Any, Any, Any]:
        """``sec-getexportednames``; the names are the keys of a dict."""
        if self in star_set:
            return {}
        star_set.add(self)
        names = dict.fromkeys(self.local_exports)
        names.update(dict.fromkeys(self.indirect_exports))
        for entry in self.star_exports:
            module = self.loaded_modules[entry.request]
            for name in (yield module.exported_names_steps(star_set)):
                self.realm.agent.charge(1)
                if name != "default":
                    names[name] = None
        return names

    def resolve_export_steps(
        self, name: str, resolve_set: set[Any], circular: list[bool]
    ) -> Generator[Any, Any, Any]:
        """``sec-resolveexport``."""
        known = self.resolved.get(name)
        if known is not None:
            return known
        if (self, name) in resolve_set:
            circular.append(True)
            return None
        resolve_set.add((self, name))
        entry = self.local_exports.get(name)
        if entry is not None:
            found = self.resolved[name] = ResolvedBinding(self, entry.local_name)
            return found
        entry = self.indirect_exports.get(name)
        if entry is not None:
            imported = self.loaded_modules[entry.request]
            if entry.import_name is NAMESPACE:
                found = self.resolved[name] = ResolvedBinding(imported, NAMESPACE)
                return found
            result = yield imported.resolve_export_steps(
                entry.import_name, resolve_set, circular
            )
            known = getattr(imported, "resolved", {}).get(entry.import_name)
            if result is not None and known is result:
                self.resolved[name] = result
            return result
        if name == "default":
            return None
        star: ResolvedBinding | None = None
        for entry in self.star_exports:
            imported = self.loaded_modules[entry.request]
            # Meeting a module again here is a diamond or a cycle of stars,
            # which are not the "cycle" of an error message.
            resolution = yield imported.resolve_export_steps(name, resolve_set, [])
            if resolution is AMBIGUOUS:
                return AMBIGUOUS
            if resolution is not None:
                if star is None:
                    star = resolution
                elif (
                    resolution.module is not star.module
                    or resolution.binding_name != star.binding_name
                ):
                    return AMBIGUOUS
        return star


def resolution_error(
    module: ModuleRecord,
    request: ModuleRequest,
    name: str,
    resolution: Any,
    circular: list[bool],
    line: int,
    column: int,
    referrer: ModuleRecord,
) -> JSThrow:
    """The ``SyntaxError`` of a missing or ambiguous export, with V8's words."""
    specifier = from_code_units(request.specifier)
    text = from_code_units(name)
    if resolution is AMBIGUOUS:
        message = (
            f"The requested module '{specifier}' contains conflicting star "
            f"exports for name '{text}'"
        )
    elif circular:
        message = f"Detected cycle while resolving name '{text}' in '{specifier}'"
    else:
        message = (
            f"The requested module '{specifier}' does not provide an export "
            f"named '{text}'"
        )
    error = throw_syntax_error(message, referrer.realm)
    error.frames = (StackFrame("", referrer.url, line, column),)
    return error


# Loading


class GraphLoadingState:
    """A GraphLoadingState Record, with a plain completion callback where the
    specification has a promise (the caller makes one if it needs it).

    ``InnerModuleLoading`` is done with a stack of ``(module, requests)``
    frames: a host that finishes a load at once only pushes a frame, which
    keeps the specification's depth-first order without recursion.
    """

    def __init__(
        self, host_defined: Any, on_done: Callable[[JSThrow | None], None]
    ) -> None:
        self.is_loading = True
        self.pending = 1
        self.visited: dict[CyclicModuleRecord, None] = {}
        self.host_defined = host_defined
        self.on_done = on_done
        self.frames: list[tuple[CyclicModuleRecord, Any]] = []
        self.running = False

    def enter(self, module: ModuleRecord) -> None:
        if (
            isinstance(module, CyclicModuleRecord)
            and module.status == "new"
            and module not in self.visited
        ):
            self.visited[module] = None
            self.pending += len(module.requested_modules)
            self.frames.append((module, iter(module.requested_modules)))
        else:
            self.leave()

    def leave(self) -> None:
        """The last steps of ``InnerModuleLoading``."""
        if not self.is_loading:
            return
        self.pending -= 1
        if self.pending:
            return
        self.is_loading = False
        for module in self.visited:
            if module.status == "new":
                module.status = "unlinked"
        self.on_done(None)

    def fail(self, error: JSThrow) -> None:
        if not self.is_loading:
            return
        self.is_loading = False
        self.frames.clear()
        self.on_done(error)

    def drive(self) -> None:
        if self.running:
            return
        self.running = True
        try:
            while self.frames and self.is_loading:
                module, requests = self.frames[-1]
                request = next(requests, None)
                module.realm.agent.charge(1)
                if request is None:
                    self.frames.pop()
                    self.leave()
                    continue
                supported = module.host.supported_attributes()
                unsupported = [
                    key
                    for key, _ in request.attributes
                    if from_code_units(key) not in supported
                ]
                if unsupported:
                    error = throw_syntax_error(
                        "Import attribute with key "
                        f"'{from_code_units(unsupported[0])}' is not supported",
                        module.realm,
                    )
                    self.fail(error)
                elif request in module.loaded_modules:
                    self.enter(module.loaded_modules[request])
                else:
                    self.load(module, request)
        finally:  # bookkeeping: an engine error must leave the state usable
            self.running = False

    def load(self, referrer: CyclicModuleRecord, request: ModuleRequest) -> None:
        def finish(result: Any) -> None:
            finish_loading_imported_module(referrer, request, self, result)

        referrer.host.load(referrer, request, self.host_defined, finish)


def finish_loading_imported_module(
    referrer: Any, request: ModuleRequest, state: GraphLoadingState, result: Any
) -> None:
    """``FinishLoadingImportedModule``; ``result`` is a module record or a
    ``JSThrow``.
    """
    if type(result) is not JSThrow:
        known = referrer.loaded_modules.setdefault(request, result)
        if known is not result:
            raise ValueError("the host gave two modules for one request")
    # ``ContinueModuleLoading``
    if not state.is_loading:
        return
    if type(result) is JSThrow:
        state.fail(result)
        return
    state.enter(result)
    state.drive()


def load_requested_modules(
    module: ModuleRecord,
    host_defined: Any,
    on_done: Callable[[JSThrow | None], None],
) -> None:
    """``LoadRequestedModules``: ``on_done(None)`` when the whole graph is
    loaded, or ``on_done(error)``.
    """
    if not isinstance(module, CyclicModuleRecord):
        on_done(None)
        return
    state = GraphLoadingState(host_defined, on_done)
    state.enter(module)
    state.drive()


# Linking


def link(module: ModuleRecord) -> None:
    """``Link`` (``sec-moduledeclarationlinking``), with
    ``InnerModuleLinking`` on an explicit stack.
    """
    if not isinstance(module, CyclicModuleRecord):
        _link_other(module)
        return
    if module.status == "new":
        raise throw_type_error("The module's imports have not been loaded")
    if module.status in ("linking", "evaluating"):
        raise throw_type_error("The module is already being linked or evaluated")
    agent = module.realm.agent
    stack: list[CyclicModuleRecord] = []
    frames: list[tuple[CyclicModuleRecord, int, Any]] = []
    index = 0
    ok = False

    def enter(found: ModuleRecord) -> bool:
        nonlocal index
        if not isinstance(found, CyclicModuleRecord):
            _link_other(found)
            return False
        # "evaluating": linked from inside an evaluation, as require() does.
        if found.status in (
            "linking",
            "linked",
            "evaluating",
            "evaluating-async",
            "evaluated",
        ):
            return False
        found.status = "linking"
        found.dfs_ancestor_index = index
        frames.append((found, index, iter(found.requested_modules)))
        index += 1
        stack.append(found)
        return True

    try:
        enter(module)
        while frames:
            agent.charge(1)
            current, current_index, requests = frames[-1]
            request = next(requests, None)
            if request is None:
                frames.pop()
                current.initialize_environment()
                if current.dfs_ancestor_index == current_index:
                    while True:
                        done = stack.pop()
                        done.status = "linked"
                        if done is current:
                            break
                if frames:
                    _lower_ancestor(frames[-1][0], current)
                continue
            required = current.loaded_modules[request]
            if not enter(required):
                _lower_ancestor(current, required)
        ok = True
    finally:  # bookkeeping: must run on termination too
        if not ok:
            for unfinished in stack:
                unfinished.status = "unlinked"
                unfinished.environment = None


def _lower_ancestor(module: CyclicModuleRecord, required: ModuleRecord) -> None:
    if isinstance(required, CyclicModuleRecord) and required.status == "linking":
        module.dfs_ancestor_index = min(
            module.dfs_ancestor_index, required.dfs_ancestor_index
        )


def _link_other(module: ModuleRecord) -> None:
    """``Link`` of a Synthetic Module Record: its environment exists."""
    if module.status == "unlinked":
        module.status = "linked"


def is_graph_async(module: ModuleRecord) -> bool:
    """V8's ``Module::IsGraphAsync``: whether ``[[HasTLA]]`` is true of a
    linked module or of any module in the graph it requests. It only reads.
    """
    seen = {module}
    pending = [module]
    while pending:
        current = pending.pop()
        if not isinstance(current, CyclicModuleRecord):
            continue
        if current.has_tla:
            return True
        for request in current.requested_modules:
            required = current.loaded_modules[request]
            if required not in seen:
                seen.add(required)
                pending.append(required)
    return False


# Evaluation


def _evaluate_synthetic(module: ModuleRecord) -> None:
    """``EvaluateModuleSync`` of a Synthetic Module Record. The specification
    runs the steps once for each importer; running them once and keeping the
    result is the same for the steps the specification has, and is what a
    host's module (a CommonJS file) needs.
    """
    assert isinstance(module, SyntheticModuleRecord)
    if module.evaluated:
        if module.evaluation_error is not None:
            raise module.evaluation_error
        return
    module.evaluated = True
    ok = False
    try:
        if module.evaluation_steps is not None:
            module.evaluation_steps(module)
        ok = True
    except JSThrow as thrown:
        module.evaluation_error = thrown
        ok = True
        raise
    finally:  # bookkeeping: must run on termination too
        module.status = "evaluated"
        if not ok:
            module.evaluation_error = _unfinished(module)


def _unfinished(module: ModuleRecord) -> JSThrow:
    """The error of a module whose evaluation was cut short."""
    return throw_error("Error", "The module's evaluation did not finish", module.realm)


def evaluate_module(module: ModuleRecord) -> Generator[Any, Any, Any]:
    """``Evaluate`` (``sec-moduleevaluation``): a driver call that gives the
    promise of the module's evaluation. ``NotImplementedError`` and
    termination are not rejections; they leave the modules being evaluated
    failed.
    """
    yield from ()
    if isinstance(module, CyclicModuleRecord):
        if module.status not in ("linked", "evaluating-async", "evaluated"):
            raise throw_type_error(f"Cannot evaluate a module that is {module.status}")
        if module.status != "linked" and module.cycle_root is not None:
            module = module.cycle_root
        if module.top_level_capability is not None:
            return module.top_level_capability.promise
        capability = new_intrinsic_promise_capability(module.realm)
        module.top_level_capability = capability
        stack: list[CyclicModuleRecord] = []
        failed = None
        finished = False
        try:
            yield _inner_module_evaluation(module, stack)
            finished = True
        except JSThrow as thrown:
            failed = thrown
            finished = True
        finally:  # bookkeeping: must run on termination too
            if not finished:
                module.top_level_capability = None
                _fail(stack, _unfinished(module))
        if failed is not None:
            _fail(stack, failed)
            if module.status != "evaluated" or module.evaluation_error is None:
                module.status = "evaluated"
                module.evaluation_error = failed
            reject_promise(capability.promise, failed.value)
        elif module.status == "evaluated":
            fulfill_promise(capability.promise, Undefined)
        return capability.promise
    capability = new_intrinsic_promise_capability(module.realm)
    try:
        _evaluate_synthetic(module)
    except JSThrow as thrown:
        reject_promise(capability.promise, thrown.value)
    else:
        fulfill_promise(capability.promise, Undefined)
    return capability.promise


def _fail(stack: list[CyclicModuleRecord], error: JSThrow) -> None:
    for required in stack:
        required.status = "evaluated"
        required.evaluation_error = error
    stack.clear()


def _inner_module_evaluation(
    module: CyclicModuleRecord, stack: list[CyclicModuleRecord]
) -> Generator[Any, Any, None]:
    """``InnerModuleEvaluation`` with a stack of its own. ``stack`` is the
    specification's, which ``Evaluate`` reads after a throw.
    """
    agent = module.realm.agent
    frames: list[tuple[CyclicModuleRecord, int, Any]] = []
    index = 0
    entered: set[CyclicModuleRecord] = set()

    def enter(found: CyclicModuleRecord) -> bool:
        nonlocal index
        if found.status in ("evaluating-async", "evaluated"):
            if found.evaluation_error is not None:
                raise found.evaluation_error
            return False
        if found.status == "evaluating":
            if found not in entered:
                # An Evaluate inside an Evaluate reached a module of the
                # outer one (a require() cycle), which the spec never does.
                raise throw_error(
                    "Error",
                    f"Cannot require the module {found.url}, which is being "
                    "evaluated, in a cycle",
                    found.realm,
                )
            return False
        assert found.status == "linked"
        found.status = "evaluating"
        found.dfs_ancestor_index = index
        found.pending_async_dependencies = 0
        frames.append((found, index, iter(found.requested_modules)))
        index += 1
        stack.append(found)
        entered.add(found)
        return True

    enter(module)
    while frames:
        agent.charge(1)
        current, current_index, requests = frames[-1]
        request = next(requests, None)
        if request is None:
            frames.pop()
            if current.has_tla or current.pending_async_dependencies:
                current.async_evaluation_order = next(_async_order)
                if not current.pending_async_dependencies:
                    yield _execute_async_module(current)
            else:
                yield current.execute_module()
            if current.dfs_ancestor_index == current_index:
                while True:
                    done = stack.pop()
                    done.status = (
                        "evaluated"
                        if done.async_evaluation_order is None
                        else "evaluating-async"
                    )
                    done.cycle_root = current
                    if done is current:
                        break
            if frames:
                _required_evaluated(frames[-1][0], current)
            continue
        required = current.loaded_modules[request]
        if not isinstance(required, CyclicModuleRecord):
            _evaluate_synthetic(required)
        elif not enter(required):
            _required_evaluated(current, required)


def _required_evaluated(
    module: CyclicModuleRecord, required: CyclicModuleRecord
) -> None:
    """The steps after a required module's evaluation."""
    if required.status == "evaluating":
        module.dfs_ancestor_index = min(
            module.dfs_ancestor_index, required.dfs_ancestor_index
        )
    else:
        required = required.cycle_root or required
        if required.evaluation_error is not None:
            raise required.evaluation_error
    if type(required.async_evaluation_order) is int:
        module.pending_async_dependencies += 1
        required.async_parent_modules.append(module)


# Asynchronous evaluation (modules with top-level ``await``)


def _execute_async_module(module: CyclicModuleRecord) -> Generator[Any, Any, None]:
    """``ExecuteAsyncModule`` (``sec-execute-async-module``)."""
    realm = module.realm
    capability = new_intrinsic_promise_capability(realm)

    def fulfilled(this: Any, args: list[Any], new_target: Any) -> Any:
        yield _async_module_execution_fulfilled(module)
        return Undefined

    def rejected(this: Any, args: list[Any], new_target: Any) -> Any:
        _async_module_execution_rejected(module, arg(args, 0))
        return Undefined

    perform_promise_then(
        capability.promise,
        create_builtin_function(fulfilled, 0, "", realm=realm),
        create_builtin_function(rejected, 0, "", realm=realm),
    )
    yield module.execute_module(capability)


def _gather_available_ancestors(
    module: CyclicModuleRecord,
) -> list[CyclicModuleRecord]:
    """``GatherAvailableAncestors`` (``sec-gather-available-ancestors``): the
    importers that can run now that ``module`` has, with a list of its own for
    the recursion. The order does not matter: the caller sorts them.
    """
    agent = module.realm.agent
    found: dict[CyclicModuleRecord, None] = {}
    pending = [module]
    while pending:
        for ancestor in pending.pop().async_parent_modules:
            agent.charge(1)
            root = ancestor.cycle_root or ancestor
            if ancestor in found or root.evaluation_error is not None:
                continue
            ancestor.pending_async_dependencies -= 1
            if not ancestor.pending_async_dependencies:
                found[ancestor] = None
                if not ancestor.has_tla:
                    pending.append(ancestor)
    return list(found)


def _evaluated_asynchronously(module: CyclicModuleRecord) -> None:
    module.async_evaluation_order = DONE
    module.status = "evaluated"
    if module.top_level_capability is not None:
        fulfill_promise(module.top_level_capability.promise, Undefined)


def _async_module_execution_fulfilled(
    module: CyclicModuleRecord,
) -> Generator[Any, Any, None]:
    """``AsyncModuleExecutionFulfilled``
    (``sec-async-module-execution-fulfilled``).
    """
    if module.status == "evaluated":  # it failed
        return
    _evaluated_asynchronously(module)
    agent = module.realm.agent
    ancestors = _gather_available_ancestors(module)
    for ancestor in sorted(ancestors, key=lambda m: m.async_evaluation_order):
        agent.charge(1)
        if ancestor.status == "evaluated":
            continue
        if ancestor.has_tla:
            yield _execute_async_module(ancestor)
            continue
        failed = None
        try:
            yield ancestor.execute_module()
        except JSThrow as thrown:
            failed = thrown
        if failed is None:
            _evaluated_asynchronously(ancestor)
        else:
            _async_module_execution_rejected(ancestor, failed.value)


def _async_module_execution_rejected(module: CyclicModuleRecord, error: Any) -> None:
    """``AsyncModuleExecutionRejected``
    (``sec-async-module-execution-rejected``): the module, then its importers,
    depth first, with a stack of its own.
    """
    agent = module.realm.agent
    stack = [iter((module,))]
    while stack:
        current = next(stack[-1], None)
        if current is None:
            stack.pop()
            continue
        agent.charge(1)
        if current.status == "evaluated":  # it has failed already
            continue
        current.evaluation_error = JSThrow(error)
        current.status = "evaluated"
        current.async_evaluation_order = DONE
        if current.top_level_capability is not None:
            reject_promise(current.top_level_capability.promise, error)
        stack.append(iter(current.async_parent_modules))
