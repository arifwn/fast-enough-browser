"""Evaluation of statements (ECMA-262 14). See ``core`` for completions.

A loop counts a step in every turn (``agent.charge``), since a body whose
evaluation runs nothing through the driver would otherwise never be stopped.
"""

from __future__ import annotations

from itertools import islice
from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions
from fastenough.js.python.runtime.comparison import is_strictly_equal
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.environments import (
    Binding,
    CatchEnvironment,
    DeclarativeEnvironment,
    ObjectEnvironment,
)

from .async_functions import await_value
from .core import (
    BREAK,
    CONTINUE,
    EVAL,
    RETURN,
    Abrupt,
    capture_frames,
    evaluate,
    update_empty,
)
from .expressions import evaluate_named
from .functions import block_instantiation, declare_lexical
from .patterns import bind
from .quick import MISS, condition
from .references import put_binding, resolve
from .static import (
    block_declarations,
    bound_names,
    creates_closures,
    switch_declarations,
)

__all__ = ["LOOPS", "block_environment", "loop_completion", "statement_list"]

#: Iteration statements and ``switch``: class -> ``fn(node, cx, labels)``.
LOOPS: dict[type, Any] = {}


def statement_list(statements: list[Any], cx: Any) -> Any:
    """``sec-block-runtime-semantics-evaluation`` of a StatementList."""
    value: Any = None
    for statement in statements:
        result = EVAL[type(statement)](statement, cx)
        if type(result) is GeneratorType:
            result = yield result
        if type(result) is Abrupt:
            return update_empty(result, value)
        if result is not None:
            value = result
    return value


def _program(node: Any, cx: Any) -> Any:
    return statement_list(node.body, cx)


def _empty(node: Any, cx: Any) -> Any:
    return None


def _expression(node: Any, cx: Any) -> Any:
    expression = node.expression
    return EVAL[type(expression)](expression, cx)


def block_environment(declarations: tuple[Any, ...], cx: Any) -> DeclarativeEnvironment:
    env = DeclarativeEnvironment(cx.lexical_environment)
    block_instantiation(declarations, cx, env)
    return env


def _block(node: Any, cx: Any) -> Any:
    declarations = block_declarations(node)
    if not declarations:
        return statement_list(node.body, cx)
    return _scoped(node.body, declarations, cx)


def _scoped(body: list[Any], declarations: tuple[Any, ...], cx: Any) -> Any:
    outer = cx.lexical_environment
    cx.lexical_environment = block_environment(declarations, cx)
    try:
        return (yield statement_list(body, cx))
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer


def _lexical_environment_of(name: str, cx: Any) -> Any:
    env = cx.lexical_environment
    while name not in env.bindings:
        env = env.outer
    return env


def _variable(node: Any, cx: Any) -> Any:
    """``sec-let-and-const-declarations-runtime-semantics-evaluation`` and
    ``sec-variable-statement-runtime-semantics-evaluation``: at once while the
    names are in declarative records and nothing runs JS, then a generator for
    the rest.
    """
    var = node.kind == "var"
    for index, declaration in enumerate(node.declarations):
        target = declaration.id
        if type(target) is not nodes.Identifier:
            return _variable_from(node, cx, index)
        name = target.name
        init = declaration.init
        if var:
            if init is None:
                continue
            env = resolve(name, cx)
            if env is None or type(env) is GeneratorType:
                return _variable_from(node, cx, index)
        else:
            env = _lexical_environment_of(name, cx)
        if env.runs_js:
            return _variable_from(node, cx, index)
        value = Undefined if init is None else condition(init, cx)
        if value is MISS:
            return _variable_from(node, cx, index)
        if var:
            env.set_mutable_binding(name, value, cx.strict)
        else:
            env.initialize_binding(name, value)
    return None


def _variable_from(node: Any, cx: Any, first: int) -> Any:
    var = node.kind == "var"
    for declaration in node.declarations[first:]:
        target = declaration.id
        init = declaration.init
        if type(target) is nodes.Identifier:
            name = target.name
            if var:
                if init is None:
                    continue
                env = resolve(name, cx)
                if type(env) is GeneratorType:
                    env = yield env
            elif init is None:
                _lexical_environment_of(name, cx).bindings[name].value = Undefined
                continue
            value = evaluate_named(init, name, cx)
            if type(value) is GeneratorType:
                value = yield value
            if var:
                pending = put_binding(env, name, value, cx)
                if pending is not None:
                    yield pending
            else:
                env = _lexical_environment_of(name, cx)
                pending = env.initialize_binding(name, value)
                if pending is not None:
                    yield pending
        else:
            value = evaluate(init, cx)
            if type(value) is GeneratorType:
                value = yield value
            cx.node = declaration
            yield bind(target, value, cx, None if var else cx.lexical_environment)
    return None


def _function_declaration(node: Any, cx: Any) -> Any:
    if node not in cx.annex_b:
        return None
    return _annex_b(node, cx)


def _annex_b(node: Any, cx: Any) -> Any:
    """``sec-web-compat-functiondeclarationinstantiation``: copy the block's
    function to the ``var`` binding when the declaration is reached.
    """
    name = node.id.name
    env = cx.lexical_environment
    while name not in env.bindings:
        env = env.outer
    value = env.get_binding_value(name, False)
    pending = cx.variable_environment.set_mutable_binding(name, value, False)
    if pending is not None:
        yield pending
    return None


def _if_clause(node: Any, cx: Any) -> Any:
    if type(node) is nodes.FunctionDeclaration:  # Annex B.3.3: as in a block.
        return _scoped([node], (node,), cx)
    return EVAL[type(node)](node, cx)


#: Statements that evaluate no other statement, so that ``if`` may run one
#: without a generator of its own.
_ONE_STATEMENT = frozenset(
    {
        nodes.BreakStatement,
        nodes.ContinueStatement,
        nodes.ExpressionStatement,
        nodes.ReturnStatement,
        nodes.ThrowStatement,
    }
)


#: The same of a block without declarations.
_IN_BLOCK = _ONE_STATEMENT | {nodes.EmptyStatement, nodes.VariableDeclaration}

#: How many ``if`` in blocks of each other run on the Python stack.
_MAX_NESTED_IF = 4


def _if(node: Any, cx: Any, depth: int = 0) -> Any:
    """At once while nothing needs a generator, blocks too, then a generator
    for the rest.
    """
    while True:
        test = condition(node.test, cx)
        if test is MISS:
            return _if_of(node, None, cx)
        if type(test) is not bool:
            test = conversions.to_boolean(test)
        branch = node.consequent if test else node.alternate
        if branch is None:
            return Undefined
        kind = type(branch)
        if kind is not nodes.IfStatement:
            break
        node = branch  # ``else if``, in this loop: a chain can be long
    if kind in _ONE_STATEMENT:
        result = EVAL[kind](branch, cx)
        if type(result) is GeneratorType:
            return _if_result(result)
        return update_empty(result, Undefined)
    if kind is not nodes.BlockStatement or block_declarations(branch):
        return _if_of(node, branch, cx)
    value: Any = Undefined
    body = branch.body
    for index, statement in enumerate(body):
        kind = type(statement)
        if kind in _IN_BLOCK:
            result = EVAL[kind](statement, cx)
        elif kind is nodes.IfStatement and depth < _MAX_NESTED_IF:
            result = _if(statement, cx, depth + 1)
        else:
            return _block_from(None, body, index, value, cx)
        if type(result) is GeneratorType:
            return _block_from(result, body, index + 1, value, cx)
        if type(result) is Abrupt:
            return update_empty(result, value)
        if result is not None:
            value = result
    return value


def _block_from(pending: Any, body: list[Any], index: int, value: Any, cx: Any) -> Any:
    """The rest of a block: ``pending`` if one of its statements has started,
    then those from ``index``. ``value`` is the completion value so far.
    """
    if pending is not None:
        result = yield pending
        if type(result) is Abrupt:
            return update_empty(result, value)
        if result is not None:
            value = result
    for statement in islice(body, index, None):
        result = EVAL[type(statement)](statement, cx)
        if type(result) is GeneratorType:
            result = yield result
        if type(result) is Abrupt:
            return update_empty(result, value)
        if result is not None:
            value = result
    return value


def _if_of(node: Any, branch: Any, cx: Any) -> Any:
    """``branch`` is ``None`` while the test is still to be evaluated."""
    if branch is None:
        test = evaluate(node.test, cx)
        if type(test) is GeneratorType:
            test = yield test
        branch = node.consequent if conversions.to_boolean(test) else node.alternate
        if branch is None:
            return Undefined
    if type(branch) is nodes.BlockStatement and not block_declarations(branch):
        # ``statement_list`` here, not as a generator of its own.
        value: Any = Undefined
        for statement in branch.body:
            result = EVAL[type(statement)](statement, cx)
            if type(result) is GeneratorType:
                result = yield result
            if type(result) is Abrupt:
                return update_empty(result, value)
            if result is not None:
                value = result
        return value
    result = _if_clause(branch, cx)
    if type(result) is GeneratorType:
        result = yield result
    return update_empty(result, Undefined)


def _if_result(pending: Any) -> Any:
    return update_empty((yield pending), Undefined)


def _return(node: Any, cx: Any) -> Any:
    argument = node.argument
    if argument is None:
        return Abrupt(RETURN, Undefined)
    value = evaluate(argument, cx)
    if cx.function.async_generator:
        return _return_awaited(value, cx, node)
    if type(value) is GeneratorType:
        return _return_after(value)
    return Abrupt(RETURN, value)


def _return_awaited(value: Any, cx: Any, node: Any) -> Any:
    """``return`` with a value in an async generator awaits it first."""
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    return Abrupt(RETURN, (yield await_value(value)))


def _return_after(pending: Any) -> Any:
    return Abrupt(RETURN, (yield pending))


def _break(node: Any, cx: Any) -> Any:
    return Abrupt(BREAK, None, node.label.name if node.label else None)


def _continue(node: Any, cx: Any) -> Any:
    return Abrupt(CONTINUE, None, node.label.name if node.label else None)


def _throw(node: Any, cx: Any) -> Any:
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    raise JSThrow(value)


def _try(node: Any, cx: Any) -> Any:
    """``sec-try-statement-runtime-semantics-evaluation``."""
    env = cx.lexical_environment
    agent = cx.realm.agent
    thrown = None
    result = None
    try:
        result = yield _run(node.block, cx)
    except JSThrow as error:
        thrown = error
    except GeneratorReturn as signal:  # ``return`` through a ``yield``
        cx.lexical_environment = env
        result = Abrupt(RETURN, signal.value)
    handler = node.handler
    finalizer = node.finalizer
    if thrown is not None:
        cx.lexical_environment = env
        if handler is not None:
            value = thrown.value
            thrown = None
            try:
                result = yield _catch(handler, value, cx)
            except JSThrow as error:
                thrown = error
            except GeneratorReturn as signal:
                result = Abrupt(RETURN, signal.value)
            cx.lexical_environment = env
    if finalizer is not None:
        if thrown is not None:
            capture_frames(agent, thrown)
        final = yield _run(finalizer, cx)
        if type(final) is Abrupt:
            return update_empty(final, Undefined)
    if thrown is not None:
        raise thrown
    return update_empty(result, Undefined)


def _run(node: Any, cx: Any) -> Any:
    """Evaluate ``node`` as a generator."""
    result = EVAL[type(node)](node, cx)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _catch(handler: Any, value: Any, cx: Any) -> Any:
    """``CatchClauseEvaluation`` (``sec-runtime-semantics-catchclauseevaluation``)."""
    param = handler.param
    if param is None:
        return (yield _run(handler.body, cx))
    outer = cx.lexical_environment
    simple = type(param) is nodes.Identifier
    env = CatchEnvironment(outer) if simple else DeclarativeEnvironment(outer)
    for name in bound_names(param):
        env.create_mutable_binding(name)
    cx.lexical_environment = env
    try:
        if type(param) is nodes.Identifier:
            env.initialize_binding(param.name, value)
        else:
            yield bind(param, value, cx, env)
        return (yield _run(handler.body, cx))
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer


def _with(node: Any, cx: Any) -> Any:
    value = evaluate(node.object, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    obj = conversions.to_object(value)
    outer = cx.lexical_environment
    cx.lexical_environment = ObjectEnvironment(obj, True, outer)
    try:
        result = yield _run(node.body, cx)
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer
    return update_empty(result, Undefined)


# Labels and loops


def _continues(completion: Abrupt, labels: frozenset[str]) -> bool:
    """``LoopContinues`` (``sec-loopcontinues``)."""
    return completion.kind is CONTINUE and (
        completion.target is None or completion.target in labels
    )


def loop_completion(completion: Abrupt, value: Any) -> Any:
    """What a loop or ``switch`` gives for a completion that ends it;
    ``BreakableStatement`` takes the unlabelled ``break``.
    """
    if completion.kind is BREAK and completion.target is None:
        return value if completion.value is None else completion.value
    return update_empty(completion, value)


def _labelled(node: Any, cx: Any) -> Any:
    """``sec-labelled-statements-runtime-semantics-labelledevaluation``."""
    names = []
    while type(node) is nodes.LabeledStatement:
        names.append(node.label.name)
        node = node.body
    labels = frozenset(names)
    loop = LOOPS.get(type(node))
    result = loop(node, cx, labels) if loop else EVAL[type(node)](node, cx)
    if type(result) is GeneratorType:
        result = yield result
    if type(result) is Abrupt and result.kind is BREAK and result.target in labels:
        return result.value
    return result


def _while(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    agent = cx.realm.agent
    test, body = node.test, node.body
    value: Any = Undefined
    while True:
        agent.charge(1)
        result = evaluate(test, cx)
        if type(result) is GeneratorType:
            result = yield result
        if not conversions.to_boolean(result):
            return value
        result = EVAL[type(body)](body, cx)
        if type(result) is GeneratorType:
            result = yield result
        if type(result) is Abrupt:
            if not _continues(result, labels):
                return loop_completion(result, value)
            result = result.value
        if result is not None:
            value = result


def _do_while(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    agent = cx.realm.agent
    test, body = node.test, node.body
    value: Any = Undefined
    while True:
        agent.charge(1)
        result = EVAL[type(body)](body, cx)
        if type(result) is GeneratorType:
            result = yield result
        if type(result) is Abrupt:
            if not _continues(result, labels):
                return loop_completion(result, value)
            result = result.value
        if result is not None:
            value = result
        result = evaluate(test, cx)
        if type(result) is GeneratorType:
            result = yield result
        if not conversions.to_boolean(result):
            return value


def _copy_environment(env: DeclarativeEnvironment) -> DeclarativeEnvironment:
    """``CreatePerIterationEnvironment``."""
    new = DeclarativeEnvironment(env.outer)
    new.bindings = {
        name: Binding(b.value, b.mutable, b.strict, b.deletable)
        for name, b in env.bindings.items()
    }
    return new


def _for(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    """``sec-for-statement-runtime-semantics-forloopevaluation``."""
    init = node.init
    outer = cx.lexical_environment
    per_iteration = False
    try:
        if init is not None:
            if type(init) is nodes.VariableDeclaration:
                if init.kind != "var":
                    env = DeclarativeEnvironment(outer)
                    declare_lexical(env, init)
                    cx.lexical_environment = env
                    if init.kind == "let":
                        # A copy each turn is only visible to a closure.
                        if node.info is None:
                            node.info = creates_closures(node)
                        per_iteration = node.info
                pending = _variable(init, cx)
                if pending is not None:
                    yield pending
            else:
                result = evaluate(init, cx)
                if type(result) is GeneratorType:
                    yield result
        agent = cx.realm.agent
        test, update, body = node.test, node.update, node.body
        value: Any = Undefined
        if per_iteration:
            cx.lexical_environment = _copy_environment(cx.lexical_environment)
        while True:
            agent.charge(1)
            if test is not None:
                result = evaluate(test, cx)
                if type(result) is GeneratorType:
                    result = yield result
                if not conversions.to_boolean(result):
                    return value
            result = EVAL[type(body)](body, cx)
            if type(result) is GeneratorType:
                result = yield result
            if type(result) is Abrupt:
                if not _continues(result, labels):
                    return loop_completion(result, value)
                result = result.value
            if result is not None:
                value = result
            if per_iteration:
                cx.lexical_environment = _copy_environment(cx.lexical_environment)
            if update is not None:
                result = evaluate(update, cx)
                if type(result) is GeneratorType:
                    yield result
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer


def _switch(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    """``sec-switch-statement-runtime-semantics-evaluation``."""
    value = evaluate(node.discriminant, cx)
    if type(value) is GeneratorType:
        value = yield value
    outer = cx.lexical_environment
    declarations = switch_declarations(node)
    if declarations:
        cx.lexical_environment = block_environment(declarations, cx)
    try:
        return (yield _case_block(node.cases, value, cx))
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer


def _case_block(cases: list[Any], value: Any, cx: Any) -> Any:
    """``CaseBlockEvaluation`` (``sec-runtime-semantics-caseblockevaluation``)."""
    agent = cx.realm.agent
    start = default = None
    for index, case in enumerate(cases):
        if case.test is None:
            default = index
            continue
        agent.charge(1)
        selector = evaluate(case.test, cx)
        if type(selector) is GeneratorType:
            selector = yield selector
        if is_strictly_equal(value, selector):
            start = index
            break
    if start is None:
        start = default
    result_value: Any = Undefined
    if start is None:
        return result_value
    for case in cases[start:]:
        result = yield statement_list(case.consequent, cx)
        if type(result) is Abrupt:
            return loop_completion(result, result_value)
        if result is not None:
            result_value = result
    return result_value


def _for_in_of(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    from .iteration import for_in_of

    return for_in_of(node, cx, labels)


def _register_loop(kind: type, loop: Any) -> None:
    LOOPS[kind] = loop

    def evaluate_loop(node: Any, cx: Any) -> Any:
        return loop(node, cx, frozenset())

    EVAL[kind] = evaluate_loop


_register_loop(nodes.WhileStatement, _while)
_register_loop(nodes.DoWhileStatement, _do_while)
_register_loop(nodes.ForStatement, _for)
_register_loop(nodes.SwitchStatement, _switch)
_register_loop(nodes.ForInStatement, _for_in_of)
_register_loop(nodes.ForOfStatement, _for_in_of)


def _class_declaration(node: Any, cx: Any) -> Any:
    from .classes import class_declaration

    return class_declaration(node, cx)


EVAL.update(
    {
        nodes.Program: _program,
        nodes.EmptyStatement: _empty,
        nodes.DebuggerStatement: _empty,
        nodes.ExpressionStatement: _expression,
        nodes.BlockStatement: _block,
        nodes.VariableDeclaration: _variable,
        nodes.FunctionDeclaration: _function_declaration,
        nodes.ClassDeclaration: _class_declaration,
        nodes.IfStatement: _if,
        nodes.ReturnStatement: _return,
        nodes.BreakStatement: _break,
        nodes.ContinueStatement: _continue,
        nodes.ThrowStatement: _throw,
        nodes.TryStatement: _try,
        nodes.WithStatement: _with,
        nodes.LabeledStatement: _labelled,
    }
)
