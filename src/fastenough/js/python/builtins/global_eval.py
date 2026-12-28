"""``eval`` (``sec-eval-x``), direct and indirect, and the realm state
evaluation needs.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.interpreter import statements
from fastenough.js.python.interpreter.classes import _ElementFunction
from fastenough.js.python.interpreter.core import as_value, capture_frames
from fastenough.js.python.interpreter.dynamic_import import EvalRecord
from fastenough.js.python.interpreter.functions import (
    ESFunction,
    declare_lexical,
    instantiate_function,
)
from fastenough.js.python.interpreter.references import key_text, this_environment
from fastenough.js.python.interpreter.static import script_scope
from fastenough.js.python.parser import nodes
from fastenough.js.python.parser.errors import JSSyntaxError
from fastenough.js.python.parser.parser import parse_eval
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.environments import (
    CatchEnvironment,
    DeclarativeEnvironment,
    FunctionEnvironment,
    GlobalEnvironment,
    ObjectEnvironment,
)
from fastenough.js.python.runtime.errors import throw_syntax_error, throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import ITERATOR

from ._install import method


def eval_function(this: Any, args: list[Any], new_target: Any) -> Any:
    """``eval`` called any other way than by its name: an indirect eval."""
    value = arg(args, 0)
    if type(value) is not str:
        return value
    return (yield _perform_eval(value, current_realm(), None))


def direct_eval(args: list[Any], cx: Any) -> Any:
    """``eval(...)`` in the code of ``cx``; a generator."""
    value = args[0] if args else Undefined
    if type(value) is not str:
        return value
    return (yield _perform_eval(value, cx.realm, cx))


def _caller_flags(cx: Any) -> dict[str, Any]:
    """What the code around a direct eval allows (``sec-performeval`` steps
    5 to 10).
    """
    flags: dict[str, Any] = {}
    env = this_environment(cx)
    if isinstance(env, FunctionEnvironment):
        function = env.function
        flags["new_target"] = True
        flags["super_property"] = function.home_object is not None
        flags["super_call"] = function.constructor_kind == "derived"
        flags["arguments_forbidden"] = isinstance(function, _ElementFunction) and (
            type(function.node) is nodes.PropertyDefinition
        )
    names: list[str] = []
    private = cx.private_environment
    while private is not None:
        names.extend(private.names)
        private = private.outer
    flags["private_names"] = names
    return flags


def _perform_eval(source: str, realm: Any, caller: Any) -> Any:
    """``PerformEval``; ``caller`` is the context of a direct eval, else
    ``None``.
    """
    flags: dict[str, Any] = {}
    url = ""
    if caller is not None:
        flags = _caller_flags(caller)
        flags["strict"] = caller.strict
        url = caller.script.url
    # Parsing is not interruptible; a long source still costs budget.
    realm.agent.charge(1 + len(source) // 64)
    try:
        program = parse_eval(source, **flags)
    except JSSyntaxError as error:
        raise throw_syntax_error(error.message) from None
    strict = program.strict
    global_env = realm.intrinsics["%GlobalEnv%"]
    if caller is None:
        lexical = DeclarativeEnvironment(global_env)
        variable: Any = global_env
        private = None
    else:
        lexical = DeclarativeEnvironment(caller.lexical_environment)
        variable = caller.variable_environment
        private = caller.private_environment
    if strict:
        variable = lexical
    agent = realm.agent
    cx = agent.push_context(None, realm)
    try:
        cx.lexical_environment = lexical
        cx.variable_environment = variable
        cx.private_environment = private
        cx.script = EvalRecord(realm, source, url)
        cx.strict = strict
        yield _eval_declaration_instantiation(program, variable, lexical, cx)
        return as_value((yield statements.statement_list(program.body, cx)))
    except JSThrow as thrown:
        capture_frames(agent, thrown)
        raise
    finally:  # bookkeeping: must run on termination too
        agent.pop_context()


def _declared_between(name: str, lexical: Any, variable: Any) -> bool:
    """Whether a scope between the eval and its ``var`` scope has ``name``,
    so that a ``var`` could not pass it.
    """
    env = lexical
    while env is not variable:
        if not isinstance(env, ObjectEnvironment | CatchEnvironment) and (
            name in env.bindings
        ):
            return True
        env = env.outer
    return False


def _conflict(name: str) -> Any:
    return throw_syntax_error(
        f"Identifier '{key_text(name)}' has already been declared"
    )


def _eval_declaration_instantiation(
    program: Any, variable: Any, lexical: Any, cx: Any
) -> Any:
    """``sec-evaldeclarationinstantiation``."""
    scope = script_scope(program)
    function_names = {f.id.name for f in scope.functions}
    var_names = [name for name in scope.var_names if name not in function_names]
    is_global = isinstance(variable, GlobalEnvironment)
    if not program.strict:
        for name in [*var_names, *function_names]:
            if is_global and variable.has_lexical_declaration(name):
                raise _conflict(name)
            if _declared_between(name, lexical, variable):
                raise _conflict(name)
    if is_global:
        for declaration in scope.functions:
            name = declaration.id.name
            if not (yield variable.can_declare_global_function(name)):
                raise throw_type_error(f"Cannot redefine property: {key_text(name)}")
        for name in var_names:
            if not (yield variable.can_declare_global_var(name)):
                raise throw_type_error(f"Cannot define property {key_text(name)}")
    declared = function_names.union(var_names)
    enabled = set()
    for declaration in scope.annex_b:  # sec-web-compat-evaldeclarationinstantiation
        name = declaration.id.name
        if _declared_between(name, lexical, variable):
            continue
        if is_global:
            if variable.has_lexical_declaration(name):
                continue
            if not (yield variable.can_declare_global_var(name)):
                continue
        if name not in declared:
            if is_global:
                yield variable.create_global_var_binding(name, True)
            elif name not in variable.bindings:
                variable.create_mutable_binding(name, True)
                variable.initialize_binding(name, Undefined)
            declared.add(name)
        enabled.add(declaration)
    cx.annex_b = enabled
    for declaration in scope.lexical:
        declare_lexical(lexical, declaration)
    functions: list[tuple[str, ESFunction]] = [
        (f.id.name, instantiate_function(f, cx, lexical)) for f in scope.functions
    ]
    for name, function in functions:
        if is_global:
            yield variable.create_global_function_binding(name, function, True)
        elif name in variable.bindings:
            variable.set_mutable_binding(name, function, False)
        else:
            variable.create_mutable_binding(name, True)
            variable.initialize_binding(name, function)
    for name in var_names:
        if is_global:
            yield variable.create_global_var_binding(name, True)
        elif name not in variable.bindings:
            variable.create_mutable_binding(name, True)
            variable.initialize_binding(name, Undefined)


def install(realm: Any) -> None:
    """Installed last: also the global environment and the intrinsics only
    evaluation uses.
    """
    intrinsics = realm.intrinsics
    global_object = realm.global_object
    intrinsics["%GlobalEnv%"] = GlobalEnvironment(global_object, global_object)
    values = intrinsics["%Array.prototype%"].properties[ITERATOR].value
    intrinsics["%Array.prototype.values%"] = values
    intrinsics["%eval%"] = method(realm, global_object, "eval", eval_function, 1)
