"""The static semantics evaluation needs, computed from the tree when first
asked for and cached in ``node.info`` (the only thing evaluation writes to a
node, and the same for every realm).

Every walk keeps a stack of its own: chains such as ``a + a + ...`` and
``else if`` make trees far deeper than Python's recursion limit.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.python.parser import nodes

__all__ = [
    "FunctionInfo",
    "ScopeInfo",
    "block_declarations",
    "bound_names",
    "creates_closures",
    "function_info",
    "script_scope",
    "switch_declarations",
]

_FUNCTIONS = (nodes.FunctionDeclaration, nodes.FunctionExpression)


def bound_names(pattern: Any) -> list[str]:
    """``BoundNames`` of a binding pattern or a declaration, in source order."""
    names: list[str] = []
    stack = [pattern]
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is nodes.Identifier:
            names.append(node.name)
        elif kind is nodes.VariableDeclaration:
            stack.extend(d.id for d in reversed(node.declarations))
        elif kind is nodes.ObjectPattern:
            stack.extend(
                p.argument if type(p) is nodes.RestElement else p.value
                for p in reversed(node.properties)
            )
        elif kind is nodes.ArrayPattern:
            stack.extend(e for e in reversed(node.elements) if e is not None)
        elif kind is nodes.RestElement:
            stack.append(node.argument)
        elif kind is nodes.AssignmentPattern:
            stack.append(node.left)
        elif node is not None and node.__class__ in (
            nodes.FunctionDeclaration,
            nodes.ClassDeclaration,
        ):
            stack.append(node.id)
    return names


def _children(node: Any) -> list[Any]:
    found = []
    for name in node.fields:
        value = getattr(node, name)
        if isinstance(value, nodes.Node):
            found.append(value)
        elif type(value) is list:
            found.extend(v for v in value if isinstance(v, nodes.Node))
    return found


def creates_closures(node: Any) -> bool:
    """Whether running ``node`` can capture an environment: it holds a
    function, a class or a call of ``eval``.
    """
    stack = [node]
    while stack:
        current = stack.pop()
        kind = type(current)
        if kind in _FUNCTIONS or kind in (
            nodes.ArrowFunctionExpression,
            nodes.ClassDeclaration,
            nodes.ClassExpression,
        ):
            return True
        if kind is nodes.CallExpression:
            callee = current.callee
            if type(callee) is nodes.Identifier and callee.name == "eval":
                return True
        stack.extend(_children(current))
    return False


def _unlabel(statement: Any) -> Any:
    while type(statement) is nodes.LabeledStatement:
        statement = statement.body
    return statement


def _is_lexical(statement: Any) -> bool:
    kind = type(statement)
    if kind is nodes.VariableDeclaration:
        return statement.kind != "var"
    return kind is nodes.ClassDeclaration


class ScopeInfo:
    """The declarations of a script, a function body or ``eval`` code."""

    __slots__ = (
        "annex_b",
        "declares",
        "functions",
        "lexical",
        "lexical_bindings",
        "var_names",
    )

    def __init__(self, statements: list[Any], strict: bool) -> None:
        #: ``VarDeclaredNames`` without the functions', without duplicates.
        self.var_names: list[str] = []
        #: The top level function declarations, one per name, the last one
        #: of each, in source order.
        self.functions: list[Any] = []
        #: The ``LexicallyScopedDeclarations``.
        self.lexical: list[Any] = []
        functions: dict[str, Any] = {}
        for statement in statements:
            declaration = _unlabel(statement)
            if type(declaration) is nodes.FunctionDeclaration:
                name = declaration.id.name
                functions.pop(name, None)
                functions[name] = declaration
            elif _is_lexical(declaration):
                self.lexical.append(declaration)
        self.functions = list(functions.values())
        #: The names ``lexical`` declares, in order, each with whether it is
        #: constant, so that a call need not walk the declarations again.
        self.lexical_bindings: tuple[tuple[str, bool], ...] = tuple(
            (name, getattr(declaration, "kind", None) == "const")
            for declaration in self.lexical
            for name in bound_names(declaration)
        )
        self.var_names = _var_names(statements)
        #: The function declarations in blocks that Annex B also declares
        #: with ``var`` (``sec-block-level-function-declarations-web-legacy-
        #: compatibility-semantics``).
        self.annex_b: list[Any] = [] if strict else _annex_b(statements, self.lexical)
        #: Whether a function with this body has anything to declare.
        self.declares = bool(
            self.var_names or self.functions or self.lexical or self.annex_b
        )


def _var_names(statements: list[Any]) -> list[str]:
    names: dict[str, None] = {}
    stack = list(reversed(statements))
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is nodes.VariableDeclaration:
            if node.kind == "var":
                names.update(dict.fromkeys(bound_names(node)))
        elif kind is nodes.BlockStatement:
            stack.extend(reversed(node.body))
        elif kind is nodes.IfStatement:
            stack.extend(s for s in (node.alternate, node.consequent) if s)
        elif kind is nodes.ForStatement:
            stack.append(node.body)
            if type(node.init) is nodes.VariableDeclaration:
                stack.append(node.init)
        elif kind in (nodes.ForInStatement, nodes.ForOfStatement):
            stack.append(node.body)
            if type(node.left) is nodes.VariableDeclaration:
                stack.append(node.left)
        elif kind in (
            nodes.WhileStatement,
            nodes.DoWhileStatement,
            nodes.LabeledStatement,
            nodes.WithStatement,
        ):
            stack.append(node.body)
        elif kind is nodes.SwitchStatement:
            for case in reversed(node.cases):
                stack.extend(reversed(case.consequent))
        elif kind is nodes.TryStatement:
            if node.finalizer is not None:
                stack.append(node.finalizer)
            if node.handler is not None:
                stack.append(node.handler.body)
            stack.append(node.block)
    return list(names)


def _scope_names(statements: list[Any]) -> tuple[set[str], set[str], list[Any]]:
    """The names a block declares with ``let``, ``const`` or ``class``, those
    of its functions, and the plain functions among them.
    """
    lexical: set[str] = set()
    function_names: set[str] = set()
    plain = []
    for statement in statements:
        declaration = _unlabel(statement)
        if type(declaration) is nodes.FunctionDeclaration:
            function_names.add(declaration.id.name)
            if not (declaration.generator or getattr(declaration, "async")):
                plain.append(declaration)
        elif _is_lexical(declaration):
            lexical.update(bound_names(declaration))
    return lexical, function_names, plain


def _annex_b(statements: list[Any], top_lexical: list[Any]) -> list[Any]:
    """The function declarations that could be replaced by ``var`` without
    an early error.
    """
    blocked: frozenset[str] = frozenset(
        name for declaration in top_lexical for name in bound_names(declaration)
    )
    found: list[Any] = []
    stack: list[tuple[Any, frozenset[str]]] = [(s, blocked) for s in statements]
    stack.reverse()

    def block(body: list[Any], outer: frozenset[str]) -> None:
        lexical, function_names, plain = _scope_names(body)
        found.extend(
            f for f in plain if f.id.name not in outer and f.id.name not in lexical
        )
        inner = outer | lexical | function_names
        stack.extend((s, inner) for s in reversed(body))

    def clause(statement: Any, outer: frozenset[str]) -> None:
        if type(statement) is nodes.FunctionDeclaration:
            block([statement], outer)
        elif statement is not None:
            stack.append((statement, outer))

    while stack:
        node, outer = stack.pop()
        kind = type(node)
        if kind is nodes.BlockStatement:
            block(node.body, outer)
        elif kind is nodes.SwitchStatement:
            block([s for case in node.cases for s in case.consequent], outer)
        elif kind is nodes.IfStatement:
            clause(node.alternate, outer)
            clause(node.consequent, outer)
        elif kind in (
            nodes.ForStatement,
            nodes.ForInStatement,
            nodes.ForOfStatement,
        ):
            head = node.init if kind is nodes.ForStatement else node.left
            if type(head) is nodes.VariableDeclaration and head.kind != "var":
                outer = outer | frozenset(bound_names(head))
            stack.append((node.body, outer))
        elif kind in (
            nodes.WhileStatement,
            nodes.DoWhileStatement,
            nodes.LabeledStatement,
            nodes.WithStatement,
        ):
            stack.append((node.body, outer))
        elif kind is nodes.TryStatement:
            if node.finalizer is not None:
                stack.append((node.finalizer, outer))
            handler = node.handler
            if handler is not None:
                inside = outer
                if handler.param is not None and (
                    type(handler.param) is not nodes.Identifier
                ):
                    inside = outer | frozenset(bound_names(handler.param))
                stack.append((handler.body, inside))
            stack.append((node.block, outer))
    return found


def _block_list(statements: list[Any]) -> tuple[Any, ...]:
    found = []
    for statement in statements:
        declaration = _unlabel(statement)
        if type(declaration) is nodes.FunctionDeclaration or _is_lexical(declaration):
            found.append(declaration)
    return tuple(found)


def block_declarations(node: Any) -> tuple[Any, ...]:
    """The ``LexicallyScopedDeclarations`` of a ``BlockStatement``."""
    info = node.info
    if info is None:
        info = node.info = _block_list(node.body)
    return info


def switch_declarations(node: Any) -> tuple[Any, ...]:
    info = node.info
    if info is None:
        info = node.info = _block_list(
            [s for case in node.cases for s in case.consequent]
        )
    return info


def script_scope(program: Any) -> ScopeInfo:
    info = program.info
    if info is None:
        info = program.info = ScopeInfo(program.body, program.strict)
    return info


class FunctionInfo:
    """What ``FunctionDeclarationInstantiation`` needs to know."""

    __slots__ = (
        "has_duplicates",
        "has_expressions",
        "length",
        "needs_arguments",
        "param_names",
        "scope",
        "simple",
    )

    def __init__(self, node: Any) -> None:
        params = node.params
        self.simple = all(type(p) is nodes.Identifier for p in params)
        self.param_names: list[str] = []
        self.has_expressions = False
        for param in params:
            self.param_names.extend(bound_names(param))
        #: ``ExpectedArgumentCount``, the function's ``length``.
        self.length = 0
        for param in params:
            if type(param) in (nodes.AssignmentPattern, nodes.RestElement):
                break
            self.length += 1
        if not self.simple:
            self.has_expressions = _contains_expression(params)
        self.has_duplicates = len(set(self.param_names)) != len(self.param_names)
        body = node.body
        arrow = type(node) is nodes.ArrowFunctionExpression
        statements = [] if arrow and node.expression else body.body
        self.scope = ScopeInfo(statements, node.strict)
        #: Whether an ``arguments`` object has to be made: the specification
        #: always makes one, but no script can tell if nothing names it.
        self.needs_arguments = (
            not arrow
            and "arguments" not in self.param_names
            and _mentions_arguments([*params, body])
        )
        if (
            self.needs_arguments
            and not self.has_expressions
            and (
                any(f.id.name == "arguments" for f in self.scope.functions)
                or any("arguments" in bound_names(d) for d in self.scope.lexical)
            )
        ):
            self.needs_arguments = False


def _contains_expression(params: list[Any]) -> bool:
    """``ContainsExpression``: a default or a computed key in a pattern."""
    stack = list(params)
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is nodes.AssignmentPattern:
            return True
        if kind is nodes.Property and node.computed:
            return True
        if kind is nodes.Property:
            stack.append(node.value)
        else:
            stack.extend(_children(node))
    return False


def _mentions_arguments(roots: list[Any]) -> bool:
    """Whether code names ``arguments`` or calls ``eval``, arrows included."""
    stack = list(roots)
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is nodes.Identifier:
            if node.name == "arguments":
                return True
        elif kind is nodes.CallExpression:
            callee = node.callee
            if type(callee) is nodes.Identifier and callee.name == "eval":
                return True
            stack.extend(_children(node))
        elif kind not in _FUNCTIONS:
            stack.extend(_children(node))
    return False


def function_info(node: Any) -> FunctionInfo:
    info = node.info
    if info is None:
        info = node.info = FunctionInfo(node)
    return info
