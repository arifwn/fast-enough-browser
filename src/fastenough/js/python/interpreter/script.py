"""Scripts: ``ScriptEvaluation`` and ``GlobalDeclarationInstantiation``."""

from __future__ import annotations

from typing import Any

from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.environments import GlobalEnvironment
from fastenough.js.python.runtime.errors import throw_syntax_error, throw_type_error

# The imports fill the dispatch table ``core.EVAL``.
from . import classes, statements  # noqa: F401
from .core import ScriptRecord, as_value, capture_frames
from .functions import instantiate_function
from .references import key_text
from .static import bound_names, script_scope

__all__ = ["script_evaluation"]


def script_evaluation(program: Any, record: ScriptRecord) -> Any:
    """``ScriptEvaluation`` (``sec-runtime-semantics-scriptevaluation``): the
    script's completion value.
    """
    realm = record.realm
    agent = realm.agent
    env = realm.intrinsics["%GlobalEnv%"]
    cx = agent.push_context(None, realm)
    try:
        cx.lexical_environment = cx.variable_environment = env
        cx.script = record
        cx.strict = program.strict
        yield global_declaration_instantiation(program, env, cx)
        return as_value((yield statements.statement_list(program.body, cx)))
    except JSThrow as thrown:
        capture_frames(agent, thrown)
        raise
    finally:  # bookkeeping: must run on termination too
        agent.pop_context()


def _redeclared(name: str) -> Any:
    return throw_syntax_error(
        f"Identifier '{key_text(name)}' has already been declared"
    )


def global_declaration_instantiation(
    program: Any, env: GlobalEnvironment, cx: Any
) -> Any:
    """``sec-globaldeclarationinstantiation``."""
    scope = script_scope(program)
    lexical_names = [
        name for declaration in scope.lexical for name in bound_names(declaration)
    ]
    var_declared = [*scope.var_names, *(f.id.name for f in scope.functions)]
    global_object = env.object_record.binding_object
    for name in lexical_names:
        if env.has_lexical_declaration(name):
            raise _redeclared(name)
        desc = yield global_object.get_own_property(name)
        # ``var`` and function declarations make non-configurable properties.
        if desc is not None and not desc.configurable:
            raise _redeclared(name)
    for name in var_declared:
        if env.has_lexical_declaration(name):
            raise _redeclared(name)
    for declaration in scope.functions:
        name = declaration.id.name
        if not (yield env.can_declare_global_function(name)):
            raise throw_type_error(f"Cannot redefine property: {key_text(name)}")
    function_names = {f.id.name for f in scope.functions}
    declared_vars: list[str] = []
    for name in scope.var_names:
        if name not in function_names:
            if not (yield env.can_declare_global_var(name)):
                raise throw_type_error(f"Cannot define property {key_text(name)}")
            declared_vars.append(name)
    enabled = set()
    for declaration in scope.annex_b:
        name = declaration.id.name
        if env.has_lexical_declaration(name):
            continue
        if (yield env.can_declare_global_var(name)):
            if name not in function_names:
                yield env.create_global_var_binding(name, False)
            enabled.add(declaration)
    cx.annex_b = enabled
    for declaration in scope.lexical:
        for name in bound_names(declaration):
            if getattr(declaration, "kind", None) == "const":
                yield env.create_immutable_binding(name, True)
            else:
                yield env.create_mutable_binding(name)
    functions = [(f.id.name, instantiate_function(f, cx, env)) for f in scope.functions]
    for name, function in functions:
        yield env.create_global_function_binding(name, function, False)
    for name in declared_vars:
        yield env.create_global_var_binding(name, False)
