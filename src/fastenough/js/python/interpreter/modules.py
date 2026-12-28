"""Source Text Module Records and the evaluation of ``import`` and ``export``
declarations (``sec-source-text-module-records``).
"""

from __future__ import annotations

from collections.abc import Generator
from types import GeneratorType
from typing import Any

from fastenough.js.api.strings import to_code_units
from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.parser import nodes, parse_module
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.environments import Binding
from fastenough.js.python.runtime.modules import (
    ALL_BUT_DEFAULT,
    NAMESPACE,
    ExportEntry,
    ImportEntry,
    ModuleEnvironment,
    ModuleHost,
    ModuleRequest,
    ResolvedBinding,
    SourceExports,
    SyntheticModuleRecord,
    get_module_namespace,
    resolution_error,
    resolve_export,
)
from fastenough.js.python.runtime.objects import JSObject

# The imports fill the dispatch table ``core.EVAL``.
from . import classes, statements  # noqa: F401
from .agent import ExecutionContext
from .async_functions import async_block_start
from .classes import class_definition
from .core import EVAL, ScriptRecord, capture_frames, evaluate
from .expressions import evaluate_named
from .functions import instantiate_function
from .static import _var_names, bound_names

__all__ = [
    "ModuleScript",
    "SourceTextModuleRecord",
    "import_meta",
    "parse_json_module",
    "parse_source_text_module",
]

#: The binding name of an anonymous ``export default``.
DEFAULT_BINDING = "*default*"

_DECLARATIONS = (nodes.FunctionDeclaration, nodes.ClassDeclaration)


class ModuleScript(ScriptRecord):
    """What ``cx.script`` is in a module's code: the source and URL that stack
    frames name, the template objects and the module.
    """

    __slots__ = ("module",)

    def __init__(self, realm: Any, source: str, url: str | None, module: Any) -> None:
        super().__init__(realm, source, url)
        self.module = module


def _unwrap(statement: Any) -> Any:
    """The declaration or statement an export statement holds."""
    kind = type(statement)
    if kind is nodes.ExportNamedDeclaration:
        return statement.declaration
    if kind is nodes.ExportDefaultDeclaration:
        return statement.declaration
    return statement


def _request(statement: Any) -> ModuleRequest:
    attributes = []
    for attribute in statement.attributes:
        key = attribute.key
        name = key.name if type(key) is nodes.Identifier else key.value
        attributes.append((name, attribute.value.value))
    return ModuleRequest(statement.source.value, tuple(sorted(attributes)))


def _name(node: Any) -> str:
    return node.name if type(node) is nodes.Identifier else node.value


def _declared_name(declaration: Any) -> str:
    return DEFAULT_BINDING if declaration.id is None else declaration.id.name


def _contains_await(body: list[Any]) -> bool:
    """``body Contains await``: an ``await`` of the module itself, not of a
    function in it. ``for await`` is one too.
    """
    stack: list[Any] = list(body)
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is nodes.AwaitExpression or (
            kind is nodes.ForOfStatement and getattr(node, "await")
        ):
            return True
        if kind in (
            nodes.FunctionDeclaration,
            nodes.FunctionExpression,
            nodes.ArrowFunctionExpression,
        ):
            continue
        for name in node.fields:
            value = getattr(node, name)
            if isinstance(value, nodes.Node):
                stack.append(value)
            elif type(value) is list:
                stack.extend(v for v in value if isinstance(v, nodes.Node))
    return False


class SourceTextModuleRecord(SourceExports):
    """A Source Text Module Record; :func:`parse_source_text_module` makes it
    (``ParseModule``).
    """

    def __init__(
        self,
        realm: Any,
        source: str,
        url: str | None,
        program: Any,
        host: ModuleHost,
    ) -> None:
        super().__init__(realm, url, host)
        self.program = program
        self.script = ModuleScript(realm, source, url, self)
        self.import_entries: list[ImportEntry] = []
        self.import_meta: JSObject | None = None
        self.has_tla = _contains_await(program.body)
        self._collect()

    def _collect(self) -> None:
        """``ModuleRequests``, ``ImportEntries`` and ``ExportEntries``."""
        requests: dict[ModuleRequest, None] = {}
        entries: list[ExportEntry] = []
        for statement in self.program.body:
            kind = type(statement)
            if kind is nodes.ImportDeclaration:
                request = _request(statement)
                requests[request] = None
                for specifier in statement.specifiers:
                    line, column = specifier.loc.start
                    if type(specifier) is nodes.ImportDefaultSpecifier:
                        imported: Any = "default"
                    elif type(specifier) is nodes.ImportNamespaceSpecifier:
                        imported = NAMESPACE
                    else:
                        imported = _name(specifier.imported)
                    self.import_entries.append(
                        ImportEntry(
                            request,
                            imported,
                            specifier.local.name,
                            line,
                            column + 1,
                        )
                    )
            elif kind is nodes.ExportNamedDeclaration:
                declaration = statement.declaration
                if declaration is not None:
                    for name in bound_names(declaration):
                        entries.append(ExportEntry(name, local_name=name))
                    continue
                request = None
                if statement.source is not None:
                    request = _request(statement)
                    requests[request] = None
                for specifier in statement.specifiers:
                    line, column = specifier.loc.start
                    local = _name(specifier.local)
                    exported = _name(specifier.exported)
                    if request is None:
                        entries.append(ExportEntry(exported, local_name=local))
                    else:
                        entries.append(
                            ExportEntry(
                                exported, request, local, None, line, column + 1
                            )
                        )
            elif kind is nodes.ExportDefaultDeclaration:
                declaration = statement.declaration
                local = DEFAULT_BINDING
                if type(declaration) in _DECLARATIONS:
                    local = _declared_name(declaration)
                entries.append(ExportEntry("default", local_name=local))
            elif kind is nodes.ExportAllDeclaration:
                request = _request(statement)
                requests[request] = None
                line, column = statement.loc.start
                if statement.exported is None:
                    self.star_exports.append(
                        ExportEntry(None, request, ALL_BUT_DEFAULT)
                    )
                else:
                    name = _name(statement.exported)
                    entries.append(
                        ExportEntry(name, request, NAMESPACE, None, line, column + 1)
                    )
        self.requested_modules = list(requests)
        imported_names = {entry.local_name: entry for entry in self.import_entries}
        for entry in entries:
            if entry.request is not None:
                self.indirect_exports[entry.export_name] = entry
                continue
            imported = imported_names.get(entry.local_name)
            if imported is None:
                self.local_exports[entry.export_name] = entry
            else:
                # An export of an import is a re-export of the original.
                self.indirect_exports[entry.export_name] = ExportEntry(
                    entry.export_name,
                    imported.request,
                    imported.import_name,
                    None,
                    imported.line,
                    imported.column,
                )

    def initialize_environment(self) -> None:
        """``InitializeEnvironment``."""
        for entry in self.indirect_exports.values():
            circular: list[bool] = []
            resolution = resolve_export(self, entry.export_name, circular)
            if type(resolution) is not ResolvedBinding:
                raise resolution_error(
                    self,
                    entry.request,
                    entry.import_name
                    if type(entry.import_name) is str
                    else entry.export_name,
                    resolution,
                    circular,
                    entry.line,
                    entry.column,
                    self,
                )
        realm = self.realm
        env = ModuleEnvironment(realm.intrinsics["%GlobalEnv%"])
        self.environment = env
        for entry in self.import_entries:
            imported = self.loaded_modules[entry.request]
            if entry.import_name is NAMESPACE:
                self._bind_namespace(env, entry.local_name, imported)
                continue
            circular = []
            resolution = resolve_export(imported, entry.import_name, circular)
            if type(resolution) is not ResolvedBinding:
                raise resolution_error(
                    self,
                    entry.request,
                    entry.import_name,
                    resolution,
                    circular,
                    entry.line,
                    entry.column,
                    self,
                )
            if resolution.binding_name is NAMESPACE:
                self._bind_namespace(env, entry.local_name, resolution.module)
            else:
                env.create_import_binding(
                    entry.local_name, resolution.module, resolution.binding_name
                )
        self._declare(env)

    def _bind_namespace(self, env: ModuleEnvironment, name: str, module: Any) -> None:
        env.bindings[name] = Binding(get_module_namespace(module), False, True)

    def _declare(self, env: ModuleEnvironment) -> None:
        """The declarations of the module's code, functions instantiated."""
        agent = self.realm.agent
        statements_ = [_unwrap(s) for s in self.program.body]
        statements_ = [s for s in statements_ if s is not None]
        cx = agent.push_context(None, self.realm)
        try:
            cx.lexical_environment = cx.variable_environment = env
            cx.script = self.script
            cx.strict = True
            for name in _var_names(statements_):
                env.create_mutable_binding(name)
                env.initialize_binding(name, Undefined)
            functions = []
            for statement in self.program.body:
                declaration = _unwrap(statement)
                agent.charge(1)
                kind = type(declaration)
                if kind is nodes.FunctionDeclaration:
                    name = _declared_name(declaration)
                    env.create_mutable_binding(name)
                    functions.append((name, declaration))
                elif kind is nodes.ClassDeclaration:
                    env.create_mutable_binding(_declared_name(declaration))
                elif kind is nodes.VariableDeclaration:
                    if declaration.kind == "var":
                        continue
                    for name in bound_names(declaration):
                        if declaration.kind == "const":
                            env.create_immutable_binding(name, True)
                        else:
                            env.create_mutable_binding(name)
                elif type(statement) is nodes.ExportDefaultDeclaration:
                    env.create_mutable_binding(DEFAULT_BINDING)
            for name, declaration in functions:
                function = instantiate_function(
                    declaration,
                    cx,
                    env,
                    "default" if declaration.id is None else None,
                )
                env.initialize_binding(name, function)
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()

    def execute_module(self, capability: Any = None) -> Generator[Any, Any, None]:
        """``ExecuteModule``. A module with top-level ``await`` takes a
        ``capability``, which its body settles: it runs as an async slice
        (``AsyncBlockStart``) in an execution context of its own.
        """
        if capability is not None:
            context = ExecutionContext(None, self.realm)
            self._enter(context)
            yield async_block_start(capability, self._async_body(context), context)
            return
        agent = self.realm.agent
        cx = agent.push_context(None, self.realm)
        try:
            self._enter(cx)
            yield statements.statement_list(self.program.body, cx)
        except JSThrow as thrown:
            capture_frames(agent, thrown)
            raise
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()

    def _enter(self, cx: Any) -> None:
        """Set up ``cx`` to run the module's code."""
        cx.lexical_environment = cx.variable_environment = self.environment
        cx.script = self.script
        cx.strict = True

    def _async_body(self, cx: Any) -> Generator[Any, Any, Any]:
        try:
            yield statements.statement_list(self.program.body, cx)
        except JSThrow as thrown:
            capture_frames(self.realm.agent, thrown)
            raise
        return Undefined


def parse_source_text_module(
    source: str, realm: Any, url: str | None, host: ModuleHost
) -> SourceTextModuleRecord:
    """``ParseModule`` of an engine string; ``JSSyntaxError`` if it does not
    parse.
    """
    return SourceTextModuleRecord(realm, source, url, parse_module(source), host)


def parse_json_module(
    source: str, realm: Any, url: str | None = None
) -> SyntheticModuleRecord:
    """``ParseJSONModule``: a ``SyntaxError`` throw for bad JSON. Call it in
    a run of the realm's agent.
    """
    from fastenough.js.python.builtins.json import _Parser

    value = _Parser(source).parse()

    def set_default(module: SyntheticModuleRecord) -> None:
        module.set_export("default", value)

    return SyntheticModuleRecord(realm, ["default"], set_default, url)


def import_meta(cx: Any) -> JSObject:
    """``import.meta`` (``sec-meta-properties-runtime-semantics-evaluation``)."""
    module = cx.script.module
    meta = module.import_meta
    if meta is None:
        meta = JSObject(Null)
        module.host.import_meta(module, meta)
        module.import_meta = meta
    return meta


# Evaluation of the declarations


def _nothing(node: Any, cx: Any) -> Any:
    return None


def _export_named(node: Any, cx: Any) -> Any:
    declaration = node.declaration
    if declaration is None:
        return None
    return EVAL[type(declaration)](declaration, cx)


def _export_default(node: Any, cx: Any) -> Any:
    declaration = node.declaration
    kind = type(declaration)
    if kind is nodes.FunctionDeclaration:
        return None
    if kind is nodes.ClassDeclaration and declaration.id is not None:
        return EVAL[kind](declaration, cx)
    return _initialize_default(declaration, cx)


def _initialize_default(declaration: Any, cx: Any) -> Any:
    if type(declaration) is nodes.ClassDeclaration:
        value = yield class_definition(declaration, cx, None, "default")
        cx.lexical_environment.initialize_binding(DEFAULT_BINDING, value)
        return None
    if type(declaration) is nodes.ClassExpression and declaration.id is not None:
        value = evaluate(declaration, cx)
    else:
        value = evaluate_named(declaration, to_code_units("default"), cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.lexical_environment.initialize_binding(DEFAULT_BINDING, value)
    return None


EVAL.update(
    {
        nodes.ImportDeclaration: _nothing,
        nodes.ExportAllDeclaration: _nothing,
        nodes.ExportNamedDeclaration: _export_named,
        nodes.ExportDefaultDeclaration: _export_default,
    }
)
