"""Dynamic ``import()`` (``sec-import-calls``, ``ContinueDynamicImport``).

Owned by the js-import step of JS round 3's second wave.

The referrer is what ``GetActiveScriptOrModule`` gives: the module record of
module code, else the script's record wrapped in a :class:`ScriptReferrer`,
else one for the realm (no script or module is running). A job has the one that
was active when it was queued (``JobContext``). Code from ``eval`` has the
referrer of its caller (:class:`EvalRecord`).
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.errors import make_error
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.modules import (
    ModuleRecord,
    ModuleRequest,
    ScriptReferrer,
    evaluate_module,
    get_module_namespace,
    link,
    load_requested_modules,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.promises import (
    fulfill_promise,
    new_intrinsic_promise_capability,
    perform_promise_then,
    reject_promise,
)
from fastenough.js.python.runtime.surrounding import current_realm

from .agent import JobContext
from .core import ScriptRecord, evaluate

__all__ = ["EvalRecord", "active_script_or_module", "import_call"]


class EvalRecord(ScriptRecord):
    """The Script Record of ``eval`` code, which keeps the script or module
    that was active when ``eval`` was called (``sec-performeval`` gives the
    eval context its caller's ``ScriptOrModule``; the functions it makes keep
    it too).
    """

    __slots__ = ("referrer",)

    def __init__(self, realm: Any, source: str, url: str | None) -> None:
        super().__init__(realm, source, url)
        #: A module record, a ``ScriptRecord`` or ``None``.
        self.referrer = active_script_or_module(realm.agent)


def active_script_or_module(agent: Any) -> Any:
    """``GetActiveScriptOrModule`` (``sec-getactivescriptormodule``): a module
    record, a ``ScriptRecord`` or ``None``.
    """
    for context in reversed(agent.contexts):
        script = context.script
        if script is None:
            if type(context) is JobContext and context.active is not None:
                return context.active
            continue
        kind = type(script)
        if kind is EvalRecord:
            if script.referrer is not None:
                return script.referrer
            continue
        module = getattr(script, "module", None)  # a ``ModuleScript``
        if module is not None:
            return module
        # ``Function`` code (``builtins/function.py`` gives it the URL ""):
        # the specification keeps the script that called ``Function``, which
        # this record does not say, so the caller's is taken.
        if script.url == "":
            continue
        return script
    return None


def _referrer(realm: Any) -> tuple[Any, Any]:
    """The referrer of an ``import()`` run now, and its module host."""
    found = active_script_or_module(realm.agent)
    if isinstance(found, ModuleRecord):
        return found, found.host
    if found is None:
        referrer = ScriptReferrer(realm, None)
    else:
        referrer = ScriptReferrer(found.realm, found.url, found)
    return referrer, realm.agent.module_host()


def import_call(node: Any, cx: Any) -> Any:
    """``EvaluateImportCall`` (``sec-evaluate-import-call``)."""
    specifier = evaluate(node.source, cx)
    if type(specifier) is GeneratorType:
        specifier = yield specifier
    options: Any = Undefined
    if node.options is not None:
        options = evaluate(node.options, cx)
        if type(options) is GeneratorType:
            options = yield options
    realm = cx.realm
    capability = new_intrinsic_promise_capability(realm)
    referrer, host = _referrer(realm)
    failed = None
    try:
        request = yield _module_request(specifier, options, host, realm)
    except JSThrow as thrown:
        failed = thrown
    if failed is not None:
        reject_promise(capability.promise, failed.value)
        return capability.promise

    def finish(result: Any) -> None:
        """``FinishLoadingImportedModule`` for a promise capability."""
        if (
            type(result) is not JSThrow
            and isinstance(referrer, ModuleRecord)
            and referrer.loaded_modules.setdefault(request, result) is not result
        ):
            message = "The host gave two modules for one request"
            result = JSThrow(make_error("Error", message, realm))
        _continue_dynamic_import(capability, result)

    host.load(referrer, request, None, finish)
    return capability.promise


def _type_error(message: str, realm: Any) -> JSThrow:
    return JSThrow(make_error("TypeError", message, realm))


def _module_request(specifier: Any, options: Any, host: Any, realm: Any) -> Any:
    """The steps of ``EvaluateImportCall`` that reject the promise: the
    specifier's string and the import attributes.
    """
    text = yield conversions.to_string(specifier)
    attributes: list[tuple[str, str]] = []
    if options is not Undefined:
        if not isinstance(options, JSObject):
            raise _type_error(
                "The second argument to import() must be an object", realm
            )
        with_ = yield operations.get(options, to_code_units("with"))
        if with_ is not Undefined:
            if not isinstance(with_, JSObject):
                raise _type_error("The 'with' option must be an object", realm)
            entries = []
            for key in (yield with_.own_property_keys()):
                if type(key) is not str:
                    continue
                desc = yield with_.get_own_property(key)
                if desc is not None and desc.enumerable:
                    entries.append((key, (yield operations.get(with_, key))))
            for key, value in entries:
                if type(value) is not str:
                    raise _type_error("Import attribute value must be a string", realm)
                attributes.append((key, value))
            if attributes:
                _check_supported(attributes, host, realm)
    return ModuleRequest(text, tuple(sorted(attributes)))


def _check_supported(attributes: list[tuple[str, str]], host: Any, realm: Any) -> None:
    """``AllImportAttributesSupported`` (``sec-AllImportAttributesSupported``)."""
    agent = realm.agent
    try:
        supported = host.supported_attributes()
    except Exception as error:
        if agent.is_stopping(error) or getattr(error, "from_engine", False):
            raise
        agent.report_error(error)
        raise JSThrow(make_error("Error", "Host function failed", realm)) from None
    for key, _ in attributes:
        name = from_code_units(key)
        if name not in supported:
            raise _type_error(
                f"Import attribute with key '{name}' is not supported", realm
            )


def _continue_dynamic_import(capability: Any, result: Any) -> None:
    """``ContinueDynamicImport`` (``sec-ContinueDynamicImport``); ``result`` is
    a module record or a ``JSThrow``. Runs no JS; needs a run of the agent.
    """
    if type(result) is JSThrow:
        reject_promise(capability.promise, result.value)
        return
    module = result
    realm = current_realm()
    loading = new_intrinsic_promise_capability(realm)

    def loaded(thrown: JSThrow | None) -> None:
        if thrown is None:
            fulfill_promise(loading.promise, Undefined)
        else:
            reject_promise(loading.promise, thrown.value)

    def rejected(this: Any, args: list[Any], new_target: Any) -> Any:
        reject_promise(capability.promise, arg(args, 0))
        return Undefined

    def evaluated(this: Any, args: list[Any], new_target: Any) -> Any:
        namespace = get_module_namespace(module)
        yield operations.call(capability.resolve, Undefined, [namespace])
        return Undefined

    def link_and_evaluate(this: Any, args: list[Any], new_target: Any) -> Any:
        failed = None
        try:
            link(module)
            promise = yield evaluate_module(module)
        except JSThrow as thrown:
            failed = thrown
        if failed is not None:
            reject_promise(capability.promise, failed.value)
            return Undefined
        perform_promise_then(
            promise,
            create_builtin_function(evaluated, 0, "", realm=realm),
            on_rejected,
        )
        return Undefined

    on_rejected = create_builtin_function(rejected, 1, "", realm=realm)
    load_requested_modules(module, None, loaded)
    perform_promise_then(
        loading.promise,
        create_builtin_function(link_and_evaluate, 0, "", realm=realm),
        on_rejected,
    )
