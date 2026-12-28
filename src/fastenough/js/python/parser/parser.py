"""The syntactic grammar: ECMA-262 chapters 13 to 16 and Annex B.

A hand-written recursive descent parser with precedence climbing (an explicit
stack) for the binary operators, producing the nodes of :mod:`.nodes`. The
early errors are reported here, where the information is at hand; the scope,
label and private name state they need is in :mod:`.scopes`.

Cover grammars: a parenthesized expression, ``async(...)`` call and object or
array literal are parsed as expressions and reinterpreted as parameters or
patterns (:meth:`Parser.to_pattern`) when ``=>`` or ``=`` follows. What is only
valid as a pattern (``{a = 1}``, a second ``__proto__``) is recorded in
``cover_init`` and ``cover_proto`` and reported when the expression turns out
not to be a pattern.

Depth: the parser recurses on the Python stack, so :data:`MAX_NESTING_DEPTH`
limits the number of nested levels counted: assignment expressions, statements,
binding patterns, parameter defaults, computed keys, ``async x =>``, ``new``
chains and classes. On CPython 3.11 one counted level costs at most 7 Python
frames (an object literal, an arrow body or a template substitution), so the
limit of 100 needs about 720 of the default 1000 frames and leaves the rest for
the caller. Chains (``a=b=c``, ``x?y:z?...``, ``else if``, operators, prefixes,
labels) are loops and cost nothing. The deepest file among npm's own sources
reaches 24.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import NoReturn

from fastenough.js.api.strings import from_code_units
from fastenough.js.python.parser import nodes
from fastenough.js.python.parser.errors import JSSyntaxError
from fastenough.js.python.parser.lexer import Lexer, Token
from fastenough.js.python.parser.scopes import Context, PrivateNames, Scope
from fastenough.js.python.regexp import validate_pattern

__all__ = ["MAX_NESTING_DEPTH", "Parser", "parse_module", "parse_script"]

MAX_NESTING_DEPTH = 100

ValidateRegExp = Callable[[str, str], None]

_RESERVED = frozenset(
    "break case catch class const continue debugger default delete do else "  # noqa: SIM905
    "enum export extends false finally for function if import in instanceof "
    "new null return super switch this throw true try typeof var void while "
    "with".split()
)
_STRICT_RESERVED = frozenset(
    "implements interface let package private protected public static yield".split()  # noqa: SIM905
)
_ASSIGN_OPS = frozenset(
    "= += -= *= /= %= **= <<= >>= >>>= &= |= ^= &&= ||= ??=".split()  # noqa: SIM905
)
_LOGICAL_ASSIGN = frozenset(("&&=", "||=", "??="))
_BINARY = {
    "??": 1,
    "||": 1,
    "&&": 2,
    "|": 3,
    "^": 4,
    "&": 5,
    "==": 6,
    "!=": 6,
    "===": 6,
    "!==": 6,
    "<": 7,
    ">": 7,
    "<=": 7,
    ">=": 7,
    "instanceof": 7,
    "in": 7,
    "<<": 8,
    ">>": 8,
    ">>>": 8,
    "+": 9,
    "-": 9,
    "*": 10,
    "/": 10,
    "%": 10,
    "**": 11,
}
_RELATIONAL = 7
_LOGICAL = frozenset(("??", "||", "&&"))
_UNARY_PUNCT = frozenset(("!", "~", "+", "-"))
_UNARY_WORDS = frozenset(("delete", "void", "typeof"))


class Parser:
    """Parse one source text; use :func:`parse_script` or :func:`parse_module`."""

    def __init__(
        self,
        source: str,
        *,
        module: bool = False,
        strict: bool = False,
        validate_regexp: ValidateRegExp | None = None,
    ) -> None:
        self.source = source
        self.module = module
        self.lexer = Lexer(source, module=module)
        self.validate_regexp = validate_regexp
        self.depth = 0
        self.max_depth = 0
        self.ctx = Context(strict=strict or module, await_allowed=module)
        self.scopes: list[Scope] = [Scope(is_var_scope=True)]
        self.privates: list[PrivateNames] = []
        # Module bookkeeping: exported names, and local names still to check.
        self.exported: set[str] = set()
        self.local_exports: list[tuple[str, int]] = []
        # The pending cover grammar errors and positions (offsets or None).
        self.cover_init: int | None = None
        self.cover_proto: int | None = None
        self.yield_pos: int | None = None
        self.await_pos: int | None = None
        self.await_name_pos: int | None = None
        self.no_in = False
        self.arrow_node: nodes.Node | None = None
        self.prev_end = 0
        self.tok: Token = self.lexer.lex(0)

    # -- tokens ----------------------------------------------------------

    def advance(self) -> Token:
        """Move to the next token and return the one consumed."""
        token = self.tok
        self.prev_end = token.end
        self.tok = self.lexer.lex(token.end)
        return token

    def peek(self) -> Token:
        return self.lexer.lex(self.tok.end)

    def is_punct(self, value: str) -> bool:
        return self.tok.value == value and self.tok.kind == "punct"

    def is_word(self, word: str) -> bool:
        tok = self.tok
        return tok.value == word and tok.kind == "name" and not tok.escaped

    def eat(self, value: str) -> bool:
        if self.tok.value == value and self.tok.kind == "punct":
            self.advance()
            return True
        return False

    def eat_word(self, word: str) -> bool:
        if self.is_word(word):
            self.advance()
            return True
        return False

    def expect(self, value: str) -> None:
        if not self.eat(value):
            self.unexpected(f"expected {value!r}")

    def expect_word(self, word: str) -> None:
        if not self.eat_word(word):
            self.unexpected(f"expected {word!r}")

    def error(self, message: str, pos: int | None = None) -> NoReturn:
        raise self.lexer.error(message, self.tok.start if pos is None else pos)

    def unexpected(self, message: str = "") -> NoReturn:
        tok = self.tok
        if tok.kind == "eof":
            found = "unexpected end of input"
        else:
            found = f"unexpected {self.source[tok.start : tok.end]!r}"
        self.error(f"{found} ({message})" if message else found)

    def semicolon(self) -> None:
        """Automatic semicolon insertion (sec-rules-of-automatic-semicolon-insertion)."""
        if self.eat(";"):
            return
        if self.tok.nl_before or self.is_punct("}") or self.tok.kind == "eof":
            return
        self.unexpected("expected ';'")

    def node(self, cls: type[nodes.Node], start: int, **fields: object) -> nodes.Node:
        return cls(start, self.prev_end, self.lexer.lines, **fields)

    def enter(self) -> None:
        self.depth += 1
        if self.depth > self.max_depth:
            self.max_depth = self.depth
            if self.depth > MAX_NESTING_DEPTH:
                self.error("too deeply nested")

    # -- names -------------------------------------------------------------

    def check_identifier(
        self, name: str, pos: int, *, binding: bool = False, label: bool = False
    ) -> None:
        """The early errors on identifiers (sec-identifiers-static-semantics-early-errors)."""
        ctx = self.ctx
        if name in _RESERVED:
            self.error(f"{name!r} is a reserved word", pos)
        if ctx.strict and name in _STRICT_RESERVED:
            self.error(f"{name!r} is reserved in strict mode", pos)
        if name == "yield" and ctx.generator:
            self.error("'yield' is not an identifier in a generator", pos)
        if name == "await" and (
            ctx.is_async or self.module or ctx.static_block or ctx.await_allowed
        ):
            self.error("'await' is not an identifier here", pos)
        if binding and ctx.strict and name in ("eval", "arguments"):
            self.error(f"cannot bind {name!r} in strict mode", pos)
        if name == "arguments" and ctx.arguments_forbidden and not label:
            self.error("'arguments' is not allowed here", pos)

    def identifier_name(self) -> nodes.Node:
        """Any IdentifierName, reserved words included."""
        tok = self.tok
        if tok.kind != "name":
            self.unexpected("expected a name")
        self.advance()
        return self.node(nodes.Identifier, tok.start, name=tok.value)

    def identifier(self, *, binding: bool = False) -> nodes.Node:
        tok = self.tok
        if tok.kind != "name":
            self.unexpected("expected an identifier")
        self.check_identifier(tok.value, tok.start, binding=binding)
        if tok.value == "await":
            self.await_name_pos = tok.start
        self.advance()
        return self.node(nodes.Identifier, tok.start, name=tok.value)

    # -- scopes ------------------------------------------------------------

    def declare_var(self, name: str, pos: int) -> None:
        for scope in reversed(self.scopes):
            kind = scope.lexical.get(name)
            if kind is not None and kind != "param":
                self.error(f"{name!r} has already been declared", pos)
            if name in scope.catch and not scope.catch_simple:
                self.error(f"{name!r} has already been declared", pos)
            scope.var_names.add(name)
            if scope.is_var_scope:
                break

    def declare_lexical(self, name: str, pos: int, kind: str = "lexical") -> None:
        scope = self.scopes[-1]
        existing = scope.lexical.get(name)
        if existing is not None and not (kind == existing == "function"):
            self.error(f"{name!r} has already been declared", pos)
        if name in scope.var_names or name in scope.catch:
            self.error(f"{name!r} has already been declared", pos)
        scope.lexical[name] = kind

    def declare_function(self, ident: nodes.Node, *, plain: bool) -> None:
        """Declare a function declaration's name in the current scope."""
        name = ident.name
        scope = self.scopes[-1]
        if scope.is_var_scope and not (self.module and len(self.scopes) == 1):
            # At the top of a function or script a function acts like a var.
            if scope.lexical.get(name) not in (None, "param"):
                self.error(f"{name!r} has already been declared", ident.start)
            scope.var_names.add(name)
        else:
            kind = "function" if plain and not self.ctx.strict else "lexical"
            self.declare_lexical(name, ident.start, kind)

    def bound_names(self, pattern: nodes.Node) -> list[nodes.Node]:
        """The Identifiers a binding pattern declares."""
        names: list[nodes.Node] = []
        stack = [pattern]
        while stack:
            node = stack.pop()
            if isinstance(node, nodes.Identifier):
                names.append(node)
            elif isinstance(node, nodes.ObjectPattern):
                stack.extend(
                    p if isinstance(p, nodes.RestElement) else p.value
                    for p in reversed(node.properties)
                )
            elif isinstance(node, nodes.ArrayPattern):
                stack.extend(e for e in reversed(node.elements) if e is not None)
            elif isinstance(node, nodes.RestElement):
                stack.append(node.argument)
            elif isinstance(node, nodes.AssignmentPattern):
                stack.append(node.left)
        return names

    # -- programs ------------------------------------------------------------

    def parse_program(self) -> nodes.Node:
        body = self.directive_prologue(simple_params=True)
        while self.tok.kind != "eof":
            body.append(self.statement("module" if self.module else "list"))
        for name, pos in self.local_exports:
            scope = self.scopes[0]
            if name not in scope.lexical and name not in scope.var_names:
                self.error(f"exported name {name!r} is not declared", pos)
        return nodes.Program(
            0,
            len(self.source),
            self.lexer.lines,
            sourceType="module" if self.module else "script",
            body=body,
            strict=self.ctx.strict,
        )

    def directive_prologue(self, *, simple_params: bool) -> list[nodes.Node]:
        """The directive prologue (sec-directive-prologues-and-the-use-strict-directive)."""
        body: list[nodes.Node] = []
        legacy: int | None = None
        while self.tok.kind == "string":
            tok = self.tok
            if tok.legacy is not None and legacy is None:
                legacy = tok.legacy
            statement = self.statement("module" if self.module else "list")
            body.append(statement)
            if not isinstance(statement, nodes.ExpressionStatement):
                break
            expression = statement.expression
            if not (
                isinstance(expression, nodes.Literal)
                and type(expression.value) is str
                and expression.start == tok.start
                and expression.end == tok.end
                and not expression.parens
            ):
                break
            raw = expression.raw[1:-1]
            statement.directive = raw
            if raw == "use strict":
                if not simple_params:
                    self.error(
                        "'use strict' in a function with non-simple parameters",
                        tok.start,
                    )
                self.ctx.strict = True
                if legacy is not None:
                    self.error("octal escape in strict mode", legacy)
        return body

    # -- statements ------------------------------------------------------------

    def statement(self, position: str) -> nodes.Node:
        """Statement, Declaration or ModuleItem.

        ``position`` is ``"module"`` (top level of a module), ``"list"`` (a
        statement list, declarations allowed), ``"label"`` (the body of a
        label that is itself in a list) or ``"single"``.
        """
        self.enter()
        tok = self.tok
        declarations = position in ("list", "module")
        kind = tok.kind
        result = None
        if kind == "punct":
            if tok.value == "{":
                result = self.block()
            elif tok.value == ";":
                self.advance()
                result = self.node(nodes.EmptyStatement, tok.start)
        elif kind == "name" and not tok.escaped:
            word = tok.value
            if word == "var":
                result = self.variable_statement()
            elif word == "let":
                if self.let_starts_declaration(declarations):
                    result = self.variable_statement()
            elif word == "const":
                if not declarations:
                    self.error("a lexical declaration cannot be here")
                result = self.variable_statement()
            elif word == "function":
                if position == "single" or (position == "label" and self.ctx.strict):
                    self.error("a function declaration cannot be here")
                result = self.function_declaration(tok.start, is_async=False)
                if position == "label" and result.generator:
                    self.error("a generator cannot be labelled", tok.start)
            elif word == "async" and self.async_function_ahead():
                if not declarations:
                    self.error("an async function declaration cannot be here")
                self.advance()
                result = self.function_declaration(tok.start, is_async=True)
            elif word == "class":
                if not declarations:
                    self.error("a class declaration cannot be here")
                result = self.class_(tok.start, declaration=True)
            elif word in _STATEMENT_WORDS:
                result = _STATEMENT_WORDS[word](self)
            elif word == "import":
                following = self.peek()
                if not (following.kind == "punct" and following.value in "(."):
                    if position != "module":
                        self.error("'import' is only allowed at a module's top level")
                    result = self.import_declaration()
            elif word == "export":
                if position != "module":
                    self.error("'export' is only allowed at a module's top level")
                result = self.export_declaration()
        if result is None:
            if kind == "name":
                following = self.peek()
                if following.kind == "punct" and following.value == ":":
                    result = self.labelled_statement(position)
            if result is None:
                result = self.expression_statement()
        self.depth -= 1
        return result

    def let_starts_declaration(self, declarations: bool) -> bool:
        following = self.peek()
        if following.kind == "punct" and following.value == "[":
            if not declarations:
                self.error("'let [' cannot start an expression statement")
            return True
        if not declarations:
            return False
        if following.kind == "punct":
            return following.value == "{"
        if following.kind != "name":
            return False
        return following.value not in _RESERVED

    def async_function_ahead(self) -> bool:
        following = self.peek()
        return (
            following.value == "function"
            and following.kind == "name"
            and not following.escaped
            and not following.nl_before
        )

    def statement_list(self, terminators: tuple[str, ...] = ("}",)) -> list[nodes.Node]:
        body = []
        while not (self.tok.kind == "punct" and self.tok.value in terminators):
            if self.tok.kind == "eof":
                self.unexpected("expected '}'")
            body.append(self.statement("list"))
        return body

    def block(self, scope: Scope | None = None) -> nodes.Node:
        start = self.tok.start
        self.expect("{")
        self.scopes.append(scope or Scope())
        body = self.statement_list()
        self.scopes.pop()
        self.expect("}")
        return self.node(nodes.BlockStatement, start, body=body)

    def expression_statement(self) -> nodes.Node:
        start = self.tok.start
        expression = self.expression()
        self.semicolon()
        return self.node(
            nodes.ExpressionStatement, start, expression=expression, directive=None
        )

    def labelled_statement(self, position: str) -> nodes.Node:
        ctx = self.ctx
        labels = []
        while True:
            tok = self.tok
            if tok.kind != "name":
                break
            following = self.peek()
            if not (following.kind == "punct" and following.value == ":"):
                break
            self.check_identifier(tok.value, tok.start, label=True)
            if any(name == tok.value for name, _ in ctx.labels):
                self.error(f"label {tok.value!r} has already been declared")
            self.advance()
            label = self.node(nodes.Identifier, tok.start, name=tok.value)
            self.advance()
            labels.append(label)
            ctx.labels.append((tok.value, False))
        loop = self.tok.kind == "name" and self.tok.value in ("for", "while", "do")
        if loop and not self.tok.escaped:
            ctx.labels[-len(labels) :] = [(label.name, True) for label in labels]
        inner = "label" if position in ("list", "module", "label") else "single"
        body = self.statement(inner)
        del ctx.labels[-len(labels) :]
        for label in reversed(labels):
            body = self.node(
                nodes.LabeledStatement, label.start, label=label, body=body
            )
        return body

    def paren_expression(self) -> nodes.Node:
        self.expect("(")
        expression = self.expression()
        self.expect(")")
        return expression

    def if_body(self) -> nodes.Node:
        """An ``if`` or ``else`` body, with Annex B.3's sloppy functions."""
        if self.is_word("function") and not self.ctx.strict:
            start = self.tok.start
            self.scopes.append(Scope())
            declaration = self.function_declaration(start, is_async=False)
            self.scopes.pop()
            if declaration.generator:
                self.error("a generator cannot be here", start)
            return declaration
        return self.statement("single")

    def if_statement(self) -> nodes.Node:
        clauses = []
        alternate = None
        while True:
            start = self.tok.start
            self.advance()
            test = self.paren_expression()
            consequent = self.if_body()
            clauses.append((start, test, consequent))
            if not self.eat_word("else"):
                break
            # ``else if`` chains are a loop, not recursion.
            if not self.is_word("if"):
                alternate = self.if_body()
                break
        for start, test, consequent in reversed(clauses):
            alternate = self.node(
                nodes.IfStatement,
                start,
                test=test,
                consequent=consequent,
                alternate=alternate,
            )
        return alternate

    def loop_body(self) -> nodes.Node:
        self.ctx.loops += 1
        body = self.statement("single")
        self.ctx.loops -= 1
        return body

    def while_statement(self) -> nodes.Node:
        start = self.advance().start
        test = self.paren_expression()
        body = self.loop_body()
        return self.node(nodes.WhileStatement, start, test=test, body=body)

    def do_statement(self) -> nodes.Node:
        start = self.advance().start
        body = self.loop_body()
        self.expect_word("while")
        test = self.paren_expression()
        self.eat(";")
        return self.node(nodes.DoWhileStatement, start, body=body, test=test)

    def for_statement(self) -> nodes.Node:
        """sec-for-statement and sec-for-in-and-for-of-statements."""
        start = self.advance().start
        is_await = False
        if self.is_word("await"):
            if not self.ctx.await_allowed:
                self.error("'for await' is only allowed in async code")
            is_await = True
            self.advance()
        self.expect("(")
        self.scopes.append(Scope())
        first = self.tok
        init = None
        declaration = False
        if self.is_punct(";"):
            pass
        elif (
            self.is_word("var")
            or self.is_word("const")
            or (self.is_word("let") and self.let_starts_declaration(True))
        ):
            declaration = True
            init = self.variable_declaration(no_in=True, in_for=True)
        else:
            self.cover_init = None
            init = self.assignment(no_in=True, pattern_ok=True)
            if self.is_punct(","):
                self.check_cover()
                init = self.sequence_rest(first.start, init, no_in=True)
        of = self.is_word("of")
        if of or self.is_word("in"):
            if init is None:
                self.unexpected()
            if is_await and not of:
                self.unexpected("'for await' needs 'of'")
            if declaration:
                self.check_for_in_of(init, of)
            else:
                if of and (
                    (
                        first.value == "let"
                        and first.kind == "name"
                        and not first.escaped
                    )
                    or (
                        first.value == "async"
                        and not first.escaped
                        and isinstance(init, nodes.Identifier)
                        and not init.parens
                        and init.name == "async"
                        and not is_await
                    )
                ):
                    self.error("invalid left-hand side of 'for of'", first.start)
                init = self.for_target(init)
            self.advance()
            right = self.assignment() if of else self.expression()
            self.expect(")")
            body = self.loop_body()
            self.scopes.pop()
            if of:
                return self.node(
                    nodes.ForOfStatement,
                    start,
                    left=init,
                    right=right,
                    body=body,
                    **{"await": is_await},
                )
            return self.node(
                nodes.ForInStatement, start, left=init, right=right, body=body
            )
        if is_await:
            self.unexpected("'for await' needs 'of'")
        if declaration:
            for declarator in init.declarations:
                self.check_initializer(declarator, init.kind)
        else:
            self.check_cover()
        self.expect(";")
        test = None if self.is_punct(";") else self.expression()
        self.expect(";")
        update = None if self.is_punct(")") else self.expression()
        self.expect(")")
        body = self.loop_body()
        self.scopes.pop()
        return self.node(
            nodes.ForStatement, start, init=init, test=test, update=update, body=body
        )

    def check_for_in_of(self, init: nodes.Node, of: bool) -> None:
        if len(init.declarations) != 1:
            self.error("only one binding is allowed here", init.start)
        declarator = init.declarations[0]
        if declarator.init is not None and not (
            # Annex B.3.5: for (var x = 1 in o) in sloppy code.
            not of
            and init.kind == "var"
            and not self.ctx.strict
            and isinstance(declarator.id, nodes.Identifier)
        ):
            self.error("this binding cannot have an initializer", declarator.start)

    def for_target(self, init: nodes.Node) -> nodes.Node:
        if (
            isinstance(init, nodes.ObjectExpression | nodes.ArrayExpression)
            and not init.parens
        ):
            self.cover_init = self.cover_proto = None
            return self.to_pattern(init, binding=False)
        self.check_cover()
        self.check_simple_target(init, "=")
        return init

    def variable_statement(self) -> nodes.Node:
        node = self.variable_declaration()
        for declarator in node.declarations:
            self.check_initializer(declarator, node.kind)
        self.semicolon()
        node.end = self.prev_end
        return node

    def check_initializer(self, declarator: nodes.Node, kind: str) -> None:
        if declarator.init is None and (
            kind == "const" or not isinstance(declarator.id, nodes.Identifier)
        ):
            self.error("missing initializer", declarator.end)

    def variable_declaration(
        self, *, no_in: bool = False, in_for: bool = False
    ) -> nodes.Node:
        keyword = self.advance()
        kind = keyword.value
        declarations = []
        while True:
            start = self.tok.start
            target = self.binding_target()
            for ident in self.bound_names(target):
                if kind == "var":
                    self.declare_var(ident.name, ident.start)
                else:
                    if ident.name == "let":
                        self.error("'let' cannot be a lexical name", ident.start)
                    self.declare_lexical(ident.name, ident.start)
            init = None
            if self.eat("="):
                init = self.assignment(no_in=no_in)
            declarations.append(
                self.node(nodes.VariableDeclarator, start, id=target, init=init)
            )
            if not self.eat(","):
                break
        return self.node(
            nodes.VariableDeclaration,
            keyword.start,
            declarations=declarations,
            kind=kind,
        )

    def jump_statement(self) -> nodes.Node:
        """``break`` and ``continue``."""
        tok = self.advance()
        word = tok.value
        ctx = self.ctx
        label = None
        if self.tok.kind == "name" and not self.tok.nl_before:
            name_tok = self.tok
            self.check_identifier(name_tok.value, name_tok.start, label=True)
            label = self.identifier_name()
            for name, loop in ctx.labels:
                if name == name_tok.value:
                    if word == "continue" and not loop:
                        self.error("this label is not a loop", name_tok.start)
                    break
            else:
                self.error(f"undefined label {name_tok.value!r}", name_tok.start)
        elif word == "continue" and not ctx.loops:
            self.error("'continue' outside a loop", tok.start)
        elif word == "break" and not (ctx.loops or ctx.switches):
            self.error("'break' outside a loop or switch", tok.start)
        self.semicolon()
        cls = nodes.BreakStatement if word == "break" else nodes.ContinueStatement
        return self.node(cls, tok.start, label=label)

    def return_statement(self) -> nodes.Node:
        start = self.tok.start
        if not self.ctx.in_function:
            self.error("'return' outside a function")
        self.advance()
        argument = None
        tok = self.tok
        if not (
            tok.nl_before
            or tok.kind == "eof"
            or (tok.kind == "punct" and tok.value in (";", "}"))
        ):
            argument = self.expression()
        self.semicolon()
        return self.node(nodes.ReturnStatement, start, argument=argument)

    def throw_statement(self) -> nodes.Node:
        start = self.advance().start
        if self.tok.nl_before:
            self.error("no line break is allowed after 'throw'")
        argument = self.expression()
        self.semicolon()
        return self.node(nodes.ThrowStatement, start, argument=argument)

    def with_statement(self) -> nodes.Node:
        start = self.tok.start
        if self.ctx.strict:
            self.error("'with' is not allowed in strict mode")
        self.advance()
        obj = self.paren_expression()
        body = self.statement("single")
        return self.node(nodes.WithStatement, start, object=obj, body=body)

    def debugger_statement(self) -> nodes.Node:
        start = self.advance().start
        self.semicolon()
        return self.node(nodes.DebuggerStatement, start)

    def switch_statement(self) -> nodes.Node:
        start = self.advance().start
        discriminant = self.paren_expression()
        self.expect("{")
        self.scopes.append(Scope())
        self.ctx.switches += 1
        cases = []
        default = False
        while not self.eat("}"):
            case_start = self.tok.start
            if self.eat_word("case"):
                test = self.expression()
            else:
                self.expect_word("default")
                if default:
                    self.error("more than one 'default' clause", case_start)
                default = True
                test = None
            self.expect(":")
            body = []
            while not (
                self.is_punct("}") or self.is_word("case") or self.is_word("default")
            ):
                if self.tok.kind == "eof":
                    self.unexpected("expected '}'")
                body.append(self.statement("list"))
            cases.append(
                self.node(nodes.SwitchCase, case_start, test=test, consequent=body)
            )
        self.ctx.switches -= 1
        self.scopes.pop()
        return self.node(
            nodes.SwitchStatement, start, discriminant=discriminant, cases=cases
        )

    def try_statement(self) -> nodes.Node:
        start = self.advance().start
        block = self.block()
        handler = finalizer = None
        if self.is_word("catch"):
            catch_start = self.advance().start
            param = None
            scope = Scope()
            if self.eat("("):
                param = self.binding_target()
                names = [ident.name for ident in self.bound_names(param)]
                if len(names) != len(set(names)):
                    self.error("duplicate catch binding", param.start)
                scope.catch = frozenset(names)
                scope.catch_simple = isinstance(param, nodes.Identifier)
                self.expect(")")
            body = self.block(scope)
            handler = self.node(nodes.CatchClause, catch_start, param=param, body=body)
        if self.eat_word("finally"):
            finalizer = self.block()
        if handler is None and finalizer is None:
            self.unexpected("expected 'catch' or 'finally'")
        return self.node(
            nodes.TryStatement,
            start,
            block=block,
            handler=handler,
            finalizer=finalizer,
        )

    # -- functions -------------------------------------------------------------

    def function_declaration(
        self, start: int, *, is_async: bool, default_export: bool = False
    ) -> nodes.Node:
        return self.function(
            start, is_async=is_async, declaration=True, default_export=default_export
        )

    def function(
        self,
        start: int,
        *,
        is_async: bool,
        declaration: bool,
        default_export: bool = False,
    ) -> nodes.Node:
        """A function from the ``function`` keyword on."""
        self.advance()
        generator = self.eat("*")
        outer = self.ctx
        ctx = self.function_context(is_async=is_async, generator=generator)
        ident = None
        if self.tok.kind == "name":
            if declaration:
                ident = self.identifier(binding=True)
                if default_export:
                    self.declare_lexical(ident.name, ident.start)
                else:
                    self.declare_function(ident, plain=not (is_async or generator))
            else:
                # An expression's name is checked with its own parameters.
                self.ctx = ctx
                ident = self.identifier(binding=True)
                self.ctx = outer
        elif declaration and not default_export:
            self.unexpected("expected a function name")
        params, body = self.params_and_body(ctx, ident=ident)
        cls = nodes.FunctionDeclaration if declaration else nodes.FunctionExpression
        return self.node(
            cls,
            start,
            id=ident,
            params=params,
            body=body,
            generator=generator,
            source_start=start,
            strict=ctx.strict,
            **{"async": is_async},
        )

    def function_context(self, *, is_async: bool, generator: bool) -> Context:
        return Context(
            strict=self.ctx.strict,
            in_function=True,
            is_async=is_async,
            generator=generator,
            await_allowed=is_async,
            new_target=True,
        )

    def params_and_body(
        self,
        ctx: Context,
        *,
        ident: nodes.Node | None = None,
        unique: bool = False,
        accessor: str = "",
    ) -> tuple[list[nodes.Node], nodes.Node]:
        """``( params ) { body }`` of a function or method."""
        outer_ctx, self.ctx = self.ctx, ctx
        saved = self.save_positions()
        self.scopes.append(Scope(is_var_scope=True))
        params = self.formal_parameters()
        if accessor == "get" and params:
            self.error("a getter takes no parameter", params[0].start)
        if accessor == "set" and (
            len(params) != 1 or isinstance(params[0], nodes.RestElement)
        ):
            self.error("a setter takes exactly one parameter")
        simple = all(isinstance(param, nodes.Identifier) for param in params)
        names = self.declare_params(params)
        body = self.function_body(simple)
        self.check_params(names, ident, unique or not simple)
        self.scopes.pop()
        self.ctx = outer_ctx
        self.restore_positions(saved)
        return params, body

    def formal_parameters(self) -> list[nodes.Node]:
        self.expect("(")
        params = self.parameter_list(")")
        self.expect(")")
        return params

    def parameter_list(self, end: str) -> list[nodes.Node]:
        """FormalParameters up to ``end``, ``""`` for the end of the input."""
        self.ctx.in_params = True
        params = []

        def at_end() -> bool:
            return self.is_punct(end) if end else self.tok.kind == "eof"

        while not at_end():
            if self.is_punct("..."):
                start = self.advance().start
                argument = self.binding_target()
                params.append(self.node(nodes.RestElement, start, argument=argument))
                if not at_end():
                    self.unexpected("a rest parameter must be last")
                break
            params.append(self.binding_element())
            if not at_end():
                self.expect(",")
        self.ctx.in_params = False
        return params

    def declare_params(self, params: list[nodes.Node]) -> list[nodes.Node]:
        lexical = self.scopes[-1].lexical
        names = []
        for param in params:
            for ident in self.bound_names(param):
                names.append(ident)
                lexical[ident.name] = "param"
        return names

    def check_params(
        self, names: list[nodes.Node], ident: nodes.Node | None, unique: bool
    ) -> None:
        """The errors that wait until the body decides strictness."""
        strict = self.ctx.strict
        if strict:
            for node in [*names, *([ident] if ident else [])]:
                if node.name in _STRICT_RESERVED or node.name in ("eval", "arguments"):
                    self.error(f"cannot bind {node.name!r} in strict mode", node.start)
        if strict or unique:
            seen = set()
            for node in names:
                if node.name in seen:
                    self.error(f"duplicate parameter {node.name!r}", node.start)
                seen.add(node.name)

    def function_body(self, simple_params: bool) -> nodes.Node:
        start = self.tok.start
        self.expect("{")
        body = self.directive_prologue(simple_params=simple_params)
        body.extend(self.statement_list())
        self.expect("}")
        return self.node(nodes.BlockStatement, start, body=body)

    def save_positions(self) -> tuple[int | None, int | None, int | None, bool]:
        saved = (self.yield_pos, self.await_pos, self.await_name_pos, self.no_in)
        self.yield_pos = self.await_pos = self.await_name_pos = None
        return saved

    def restore_positions(
        self, saved: tuple[int | None, int | None, int | None, bool]
    ) -> None:
        self.yield_pos, self.await_pos, self.await_name_pos, self.no_in = saved

    def arrow(
        self,
        start: int,
        params: list[nodes.Node],
        *,
        is_async: bool,
    ) -> nodes.Node:
        """An arrow function from its ``=>`` (the parameters are parsed)."""
        if self.tok.nl_before:
            self.error("no line break is allowed before '=>'")
        self.advance()
        outer = self.ctx
        ctx = self.function_context(is_async=is_async, generator=False)
        ctx.new_target = outer.new_target
        ctx.super_property = outer.super_property
        ctx.super_call = outer.super_call
        ctx.arguments_forbidden = outer.arguments_forbidden
        ctx.in_function = True
        self.ctx = ctx
        saved = self.save_positions()
        self.scopes.append(Scope(is_var_scope=True))
        simple = all(isinstance(param, nodes.Identifier) for param in params)
        names = self.declare_params(params)
        for ident in names:
            self.check_identifier(ident.name, ident.start, binding=True)
        expression = not self.is_punct("{")
        if expression:
            self.cover_init = self.cover_proto = None
            body = self.assignment(no_in=saved[3])
        else:
            body = self.function_body(simple)
        self.check_params(names, None, True)
        self.scopes.pop()
        self.ctx = outer
        self.restore_positions(saved)
        node = self.node(
            nodes.ArrowFunctionExpression,
            start,
            id=None,
            params=params,
            body=body,
            generator=False,
            expression=expression,
            source_start=start,
            strict=ctx.strict,
            **{"async": is_async},
        )
        self.arrow_node = node
        return node

    # -- classes -------------------------------------------------------------

    def class_(
        self, start: int, *, declaration: bool, default_export: bool = False
    ) -> nodes.Node:
        """sec-class-definitions; all of a class is strict code."""
        self.enter()
        self.advance()
        strict, self.ctx.strict = self.ctx.strict, True
        ident = None
        if self.tok.kind == "name" and not self.is_word("extends"):
            ident = self.identifier(binding=True)
            if declaration:
                if ident.name == "let":
                    self.error("'let' cannot be a lexical name", ident.start)
                self.declare_lexical(ident.name, ident.start)
        elif declaration and not default_export:
            self.unexpected("expected a class name")
        superclass = None
        if self.eat_word("extends"):
            superclass = self.subscripts()
            if superclass is self.arrow_node:
                self.error("an arrow function cannot be extended", superclass.start)
            self.check_cover()
        body = self.class_body(superclass is not None)
        self.ctx.strict = strict
        self.depth -= 1
        cls = nodes.ClassDeclaration if declaration else nodes.ClassExpression
        return self.node(cls, start, id=ident, superClass=superclass, body=body)

    def class_body(self, derived: bool) -> nodes.Node:
        start = self.tok.start
        self.expect("{")
        private = PrivateNames()
        self.privates.append(private)
        members = []
        has_constructor = False
        while not self.eat("}"):
            if self.eat(";"):
                continue
            member = self.class_member(derived, private)
            if isinstance(member, nodes.MethodDefinition) and member.kind == (
                "constructor"
            ):
                if has_constructor:
                    self.error("a class has only one constructor", member.start)
                has_constructor = True
            members.append(member)
        self.privates.pop()
        for name, pos in private.used:
            if name not in private.declared:
                if not self.privates:
                    self.error(f"undeclared private name #{name}", pos)
                self.privates[-1].used.append((name, pos))
        return self.node(nodes.ClassBody, start, body=members)

    def modifier_ahead(self, *, same_line: bool = False, star: bool = True) -> bool:
        """Whether the current word modifies the class or object element."""
        following = self.peek()
        if same_line and following.nl_before:
            return False
        if following.kind in ("name", "string", "num", "bigint", "private"):
            return True
        if following.kind != "punct":
            return False
        return following.value == "[" or (star and following.value == "*")

    def class_member(self, derived: bool, private: PrivateNames) -> nodes.Node:
        start = self.tok.start
        static = False
        if self.is_word("static"):
            following = self.peek()
            if not (
                following.kind == "punct" and following.value in ("(", "=", ";", "}")
            ):
                self.advance()
                static = True
                if self.is_punct("{"):
                    return self.static_block(start)
        method_start = self.tok.start
        is_async = generator = False
        kind = "method"
        if self.is_word("async") and self.modifier_ahead(same_line=True):
            self.advance()
            is_async = True
        if self.eat("*"):
            generator = True
        elif (
            not is_async
            and (self.is_word("get") or self.is_word("set"))
            and self.modifier_ahead(star=False)
        ):
            kind = self.advance().value
        key_tok = self.tok
        key, computed = self.property_key(private=True)
        name = None
        if not computed:
            if isinstance(key, nodes.Identifier):
                name = key.name
            elif isinstance(key, nodes.Literal) and type(key.value) is str:
                name = key.value
        is_method = self.is_punct("(")
        if not is_method and (is_async or generator or kind != "method"):
            self.unexpected("expected '('")
        if isinstance(key, nodes.PrivateIdentifier):
            self.declare_private(private, key, kind if is_method else "field", static)
        elif name == "constructor" and not (static and is_method):
            if not is_method:
                self.error("a field cannot be named 'constructor'", key_tok.start)
            if kind != "method" or is_async or generator:
                self.error("invalid constructor", key_tok.start)
            kind = "constructor"
        if static and name == "prototype":
            self.error("a static member cannot be named 'prototype'", key_tok.start)
        if not is_method:
            return self.class_field(start, key, computed, static)
        ctx = self.function_context(is_async=is_async, generator=generator)
        ctx.super_property = True
        ctx.super_call = derived and kind == "constructor"
        value_start = self.tok.start
        params, body = self.params_and_body(
            ctx, unique=True, accessor=kind if kind in ("get", "set") else ""
        )
        value = self.node(
            nodes.FunctionExpression,
            value_start,
            id=None,
            params=params,
            body=body,
            generator=generator,
            source_start=method_start,
            strict=True,
            **{"async": is_async},
        )
        return self.node(
            nodes.MethodDefinition,
            start,
            key=key,
            value=value,
            kind=kind,
            computed=computed,
            static=static,
        )

    def declare_private(
        self, private: PrivateNames, key: nodes.Node, kind: str, static: bool
    ) -> None:
        name = key.name
        if name == "constructor":
            self.error("#constructor is not allowed", key.start)
        existing = private.declared.get(name)
        if existing is not None:
            other, other_static = existing
            if other_static != static or {other, kind} != {"get", "set"}:
                self.error(f"duplicate private name #{name}", key.start)
            private.declared[name] = ("accessor", static)
        else:
            private.declared[name] = (kind, static)

    def class_field(
        self, start: int, key: nodes.Node, computed: bool, static: bool
    ) -> nodes.Node:
        value = None
        if self.eat("="):
            outer = self.ctx
            self.ctx = Context(
                strict=True,
                new_target=True,
                super_property=True,
                arguments_forbidden=True,
            )
            saved = self.save_positions()
            self.scopes.append(Scope(is_var_scope=True))
            value = self.assignment()
            self.scopes.pop()
            self.restore_positions(saved)
            self.ctx = outer
        self.semicolon()
        return self.node(
            nodes.PropertyDefinition,
            start,
            key=key,
            value=value,
            computed=computed,
            static=static,
        )

    def static_block(self, start: int) -> nodes.Node:
        self.advance()
        outer = self.ctx
        self.ctx = Context(
            strict=True,
            new_target=True,
            super_property=True,
            arguments_forbidden=True,
            static_block=True,
        )
        saved = self.save_positions()
        self.scopes.append(Scope(is_var_scope=True))
        body = self.statement_list()
        self.scopes.pop()
        self.restore_positions(saved)
        self.ctx = outer
        self.expect("}")
        return self.node(nodes.StaticBlock, start, body=body)

    def property_key(self, *, private: bool = False) -> tuple[nodes.Node, bool]:
        tok = self.tok
        kind = tok.kind
        if kind == "name":
            self.advance()
            return self.node(nodes.Identifier, tok.start, name=tok.value), False
        if kind in ("string", "num", "bigint"):
            return self.literal(), False
        if kind == "private" and private:
            self.advance()
            return self.node(nodes.PrivateIdentifier, tok.start, name=tok.value), False
        if self.eat("["):
            self.enter()
            key = self.assignment()
            self.depth -= 1
            self.expect("]")
            return key, True
        self.unexpected("expected a property name")

    # -- expressions -----------------------------------------------------------

    def check_cover(self) -> None:
        """Report what is only valid in a pattern."""
        if self.cover_init is not None:
            self.error("invalid shorthand property initializer", self.cover_init)
        if self.cover_proto is not None:
            self.error("duplicate __proto__ property", self.cover_proto)

    def expression(self, *, no_in: bool = False) -> nodes.Node:
        start = self.tok.start
        node = self.assignment(no_in=no_in)
        if self.is_punct(","):
            node = self.sequence_rest(start, node, no_in=no_in)
        return node

    def sequence_rest(
        self, start: int, first: nodes.Node, *, no_in: bool
    ) -> nodes.Node:
        expressions = [first]
        while self.eat(","):
            expressions.append(self.assignment(no_in=no_in))
        return self.node(nodes.SequenceExpression, start, expressions=expressions)

    def assignment(
        self, *, no_in: bool = False, pattern_ok: bool = False
    ) -> nodes.Node:
        """AssignmentExpression (sec-assignment-operators).

        Conditional and assignment chains are a loop over ``frames``, so long
        chains do not recurse. With ``pattern_ok`` the expression may turn out
        to be part of a pattern, and pending cover errors are left for the
        caller.
        """
        self.enter()
        saved_no_in, self.no_in = self.no_in, no_in
        outer_init, outer_proto = self.cover_init, self.cover_proto
        self.cover_init = self.cover_proto = None
        frames: list[tuple] = []
        while True:
            tok = self.tok
            if tok.value == "yield" and self.ctx.generator and self.is_word("yield"):
                value = self.yield_expression()
                break
            start = tok.start
            value = self.binary()
            if value is self.arrow_node:
                break
            tok = self.tok
            if tok.kind != "punct":
                break
            if tok.value == "?":
                self.check_cover()
                self.advance()
                consequent = self.assignment()
                self.no_in = no_in
                self.expect(":")
                frames.append((None, start, value, consequent))
            elif tok.value in _ASSIGN_OPS:
                operator = tok.value
                if (
                    operator == "="
                    and isinstance(
                        value, nodes.ObjectExpression | nodes.ArrayExpression
                    )
                    and not value.parens
                ):
                    self.cover_init = self.cover_proto = None
                    left = self.to_pattern(value, binding=False)
                else:
                    self.check_cover()
                    self.check_simple_target(value, operator)
                    left = value
                self.advance()
                frames.append((operator, start, left, None))
            else:
                break
        if frames or not pattern_ok:
            self.check_cover()
        while frames:
            operator, start, left, consequent = frames.pop()
            if operator is None:
                value = self.node(
                    nodes.ConditionalExpression,
                    start,
                    test=left,
                    consequent=consequent,
                    alternate=value,
                )
            else:
                value = self.node(
                    nodes.AssignmentExpression,
                    start,
                    operator=operator,
                    left=left,
                    right=value,
                )
        if self.cover_init is None:
            self.cover_init = outer_init
        if self.cover_proto is None:
            self.cover_proto = outer_proto
        self.no_in = saved_no_in
        self.depth -= 1
        return value

    def yield_expression(self) -> nodes.Node:
        start = self.tok.start
        if self.ctx.in_params:
            self.error("'yield' is not allowed in parameters")
        if self.yield_pos is None:
            self.yield_pos = start
        self.advance()
        tok = self.tok
        delegate = False
        argument = None
        if not tok.nl_before:
            delegate = self.eat("*")
            tok = self.tok
            if delegate or not (
                tok.kind == "eof"
                or (tok.kind == "punct" and tok.value in _NO_ARGUMENT)
                or (tok.kind == "name" and tok.value == "in")
            ):
                argument = self.assignment(no_in=self.no_in)
        return self.node(
            nodes.YieldExpression, start, argument=argument, delegate=delegate
        )

    def binary(self) -> nodes.Node:
        """The binary operators, by precedence with an explicit stack."""
        operands: list[tuple[int, nodes.Node]] = []
        operators: list[tuple[int, str]] = []
        while True:
            start = self.tok.start
            if self.tok.kind == "private":
                value = self.private_in(operators)
                unary = False
            else:
                value, unary = self.unary()
            end = self.prev_end
            if value is self.arrow_node:
                if operators:
                    self.error("an arrow function needs parentheses here", start)
                return value
            tok = self.tok
            if tok.kind == "punct":
                operator = tok.value
            elif tok.kind == "name" and not tok.escaped:
                operator = tok.value
                if (operator == "in" and self.no_in) or operator not in (
                    "in",
                    "instanceof",
                ):
                    operator = ""
            else:
                operator = ""
            precedence = _BINARY.get(operator, 0)
            if not precedence:
                break
            if operator == "**" and unary and not value.parens:
                self.error("the left side of '**' cannot be a unary expression")
            self.check_cover()
            self.advance()
            # ``**`` is right associative, the others left associative.
            while operators and (
                operators[-1][0] > precedence
                or (operators[-1][0] == precedence and operator != "**")
            ):
                start, value = self.reduce(operands, operators, start, end, value)
            operands.append((start, value))
            operators.append((precedence, operator))
        if operators:
            self.check_cover()
            while operators:
                start, value = self.reduce(operands, operators, start, end, value)
        return value

    def reduce(
        self,
        operands: list[tuple[int, nodes.Node]],
        operators: list[tuple[int, str]],
        right_start: int,
        right_end: int,
        right: nodes.Node,
    ) -> tuple[int, nodes.Node]:
        """Join the topmost operator with its operands.

        ``right_end`` is the offset after the right operand and its
        parentheses, where the new node ends.
        """
        operator = operators.pop()[1]
        start, left = operands.pop()
        if operator in _LOGICAL:
            for side in (left, right):
                if (
                    isinstance(side, nodes.LogicalExpression)
                    and not side.parens
                    and (operator == "??") != (side.operator == "??")
                ):
                    self.error(
                        "'??' cannot be mixed with '||' or '&&' without parentheses",
                        right_start,
                    )
            cls = nodes.LogicalExpression
        else:
            cls = nodes.BinaryExpression
        node = cls(
            start,
            right_end,
            self.lexer.lines,
            operator=operator,
            left=left,
            right=right,
        )
        return start, node

    def private_in(self, operators: list[tuple[int, str]]) -> nodes.Node:
        """``#name in obj``."""
        tok = self.advance()
        node = self.node(nodes.PrivateIdentifier, tok.start, name=tok.value)
        self.use_private(tok.value, tok.start)
        if (
            not self.is_word("in")
            or self.no_in
            or (operators and operators[-1][0] >= _RELATIONAL)
        ):
            self.error("a private name is not an expression", tok.start)
        return node

    def use_private(self, name: str, pos: int) -> None:
        if not self.privates:
            self.error(f"undeclared private name #{name}", pos)
        self.privates[-1].used.append((name, pos))

    def unary(self) -> tuple[nodes.Node, bool]:
        """UnaryExpression and UpdateExpression.

        Returns the node and whether it is a unary expression that ``**``
        refuses on its left.
        """
        prefixes: list[tuple[str, int]] = []
        while True:
            tok = self.tok
            value = tok.value
            if tok.kind == "punct":
                if not (value in _UNARY_PUNCT or value == "++" or value == "--"):
                    break
            elif tok.kind == "name" and not tok.escaped:
                if value == "await" and self.ctx.await_allowed:
                    if self.ctx.in_params:
                        self.error("'await' is not allowed in parameters")
                    if self.await_pos is None:
                        self.await_pos = tok.start
                elif value not in _UNARY_WORDS:
                    break
            else:
                break
            prefixes.append((value, tok.start))
            self.advance()
        start = self.tok.start
        node = self.subscripts()
        if node is self.arrow_node:
            if prefixes:
                self.error("an arrow function needs parentheses here", start)
            return node, False
        tok = self.tok
        if tok.value in ("++", "--") and tok.kind == "punct" and not tok.nl_before:
            self.check_cover()
            self.check_simple_target(node, "++")
            self.advance()
            node = self.node(
                nodes.UpdateExpression,
                start,
                operator=tok.value,
                prefix=False,
                argument=node,
            )
        unary = False
        for operator, prefix_start in reversed(prefixes):
            self.check_cover()
            if operator in ("++", "--"):
                self.check_simple_target(node, "++")
                node = self.node(
                    nodes.UpdateExpression,
                    prefix_start,
                    operator=operator,
                    prefix=True,
                    argument=node,
                )
                continue
            unary = True
            if operator == "await":
                node = self.node(nodes.AwaitExpression, prefix_start, argument=node)
                continue
            if operator == "delete":
                self.check_delete(node, prefix_start)
            node = self.node(
                nodes.UnaryExpression,
                prefix_start,
                operator=operator,
                prefix=True,
                argument=node,
            )
        return node, unary

    def check_delete(self, node: nodes.Node, pos: int) -> None:
        """sec-delete-operator-static-semantics-early-errors."""
        if isinstance(node, nodes.ChainExpression):
            node = node.expression
        if self.ctx.strict and isinstance(node, nodes.Identifier):
            self.error("cannot delete an identifier in strict mode", pos)
        if isinstance(node, nodes.MemberExpression) and isinstance(
            node.property, nodes.PrivateIdentifier
        ):
            self.error("cannot delete a private member", pos)

    def check_simple_target(self, node: nodes.Node, operator: str) -> None:
        """AssignmentTargetType (sec-static-semantics-assignmenttargettype)."""
        if isinstance(node, nodes.Identifier):
            if self.ctx.strict and node.name in ("eval", "arguments"):
                self.error(f"cannot assign to {node.name!r} in strict mode", node.start)
            return
        if isinstance(node, nodes.MemberExpression):
            return
        # Web compatibility: f() = 1 is a runtime error in sloppy code.
        if (
            isinstance(node, nodes.CallExpression)
            and not node.optional
            and not self.ctx.strict
            and operator not in _LOGICAL_ASSIGN
        ):
            return
        self.error("invalid assignment target", node.start)

    def to_pattern(self, node: nodes.Node, *, binding: bool) -> nodes.Node:
        """Reinterpret an expression as a pattern (or check an existing one).

        With ``binding`` it must bind names (arrow parameters); otherwise it is
        an assignment target (sec-destructuring-assignment).
        """
        parens = node.parens
        if isinstance(node, nodes.Identifier):
            if parens and binding:
                self.error("parentheses are not allowed here", node.start)
            if self.ctx.strict and node.name in ("eval", "arguments"):
                self.error(f"cannot assign to {node.name!r} in strict mode", node.start)
            return node
        if isinstance(node, nodes.MemberExpression):
            if binding:
                self.error("invalid binding", node.start)
            return node
        if parens:
            self.error("invalid destructuring target", node.start)
        lines = self.lexer.lines
        if isinstance(node, nodes.ObjectExpression | nodes.ObjectPattern):
            properties = []
            for index, item in enumerate(node.properties):
                if isinstance(item, nodes.SpreadElement | nodes.RestElement):
                    properties.append(
                        self.rest_from(
                            item,
                            last=index == len(node.properties) - 1,
                            binding=binding,
                            in_object=True,
                        )
                    )
                    continue
                if item.kind != "init" or item.method:
                    self.error("invalid destructuring target", item.start)
                item.value = self.to_pattern(item.value, binding=binding)
                properties.append(item)
            result = nodes.ObjectPattern(
                node.start, node.end, lines, properties=properties
            )
        elif isinstance(node, nodes.ArrayExpression | nodes.ArrayPattern):
            elements = []
            for index, item in enumerate(node.elements):
                if item is None:
                    elements.append(None)
                elif isinstance(item, nodes.SpreadElement | nodes.RestElement):
                    elements.append(
                        self.rest_from(
                            item,
                            last=index == len(node.elements) - 1,
                            binding=binding,
                        )
                    )
                else:
                    elements.append(self.to_pattern(item, binding=binding))
            result = nodes.ArrayPattern(node.start, node.end, lines, elements=elements)
        elif isinstance(node, nodes.AssignmentExpression):
            if node.operator != "=":
                self.error("invalid destructuring target", node.start)
            left = self.to_pattern(node.left, binding=binding)
            result = nodes.AssignmentPattern(
                node.start, node.end, lines, left=left, right=node.right
            )
        elif isinstance(node, nodes.AssignmentPattern):
            node.left = self.to_pattern(node.left, binding=binding)
            return node
        else:
            self.error("invalid destructuring target", node.start)
        return result

    def rest_from(
        self,
        item: nodes.Node,
        *,
        last: bool,
        binding: bool,
        in_object: bool = False,
    ) -> nodes.Node:
        if not last or getattr(item, "comma", False):
            self.error("a rest element must be last", item.start)
        argument = item.argument
        if isinstance(argument, nodes.AssignmentExpression | nodes.AssignmentPattern):
            self.error("a rest element cannot have an initializer", argument.start)
        if in_object and not isinstance(
            argument,
            nodes.Identifier if binding else nodes.Identifier | nodes.MemberExpression,
        ):
            self.error("invalid rest element", argument.start)
        argument = self.to_pattern(argument, binding=binding)
        return nodes.RestElement(
            item.start, item.end, self.lexer.lines, argument=argument
        )

    # -- binding patterns --------------------------------------------------------

    def binding_target(self) -> nodes.Node:
        """BindingIdentifier or BindingPattern (sec-destructuring-binding-patterns)."""
        if self.is_punct("["):
            return self.array_binding()
        if self.is_punct("{"):
            return self.object_binding()
        return self.identifier(binding=True)

    def binding_element(self) -> nodes.Node:
        start = self.tok.start
        target = self.binding_target()
        if self.eat("="):
            # A parameter default can hold another function: count the level.
            self.enter()
            default = self.assignment()
            self.depth -= 1
            return self.node(nodes.AssignmentPattern, start, left=target, right=default)
        return target

    def array_binding(self) -> nodes.Node:
        self.enter()
        start = self.advance().start
        elements: list[nodes.Node | None] = []
        while not self.is_punct("]"):
            if self.eat(","):
                elements.append(None)
                continue
            if self.is_punct("..."):
                rest_start = self.advance().start
                argument = self.binding_target()
                elements.append(
                    self.node(nodes.RestElement, rest_start, argument=argument)
                )
                if not self.is_punct("]"):
                    self.unexpected("a rest element must be last")
                break
            elements.append(self.binding_element())
            if not self.is_punct("]"):
                self.expect(",")
        self.expect("]")
        self.depth -= 1
        return self.node(nodes.ArrayPattern, start, elements=elements)

    def object_binding(self) -> nodes.Node:
        self.enter()
        start = self.advance().start
        properties: list[nodes.Node] = []
        while not self.is_punct("}"):
            if self.is_punct("..."):
                rest_start = self.advance().start
                argument = self.identifier(binding=True)
                properties.append(
                    self.node(nodes.RestElement, rest_start, argument=argument)
                )
                if not self.is_punct("}"):
                    self.unexpected("a rest element must be last")
                break
            properties.append(self.binding_property())
            if not self.is_punct("}"):
                self.expect(",")
        self.expect("}")
        self.depth -= 1
        return self.node(nodes.ObjectPattern, start, properties=properties)

    def binding_property(self) -> nodes.Node:
        tok = self.tok
        key, computed = self.property_key()
        shorthand = False
        if self.eat(":"):
            value = self.binding_element()
        else:
            if computed or not isinstance(key, nodes.Identifier):
                self.unexpected("expected ':'")
            self.check_identifier(tok.value, tok.start, binding=True)
            shorthand = True
            value = nodes.Identifier(
                key.start, key.end, self.lexer.lines, name=key.name
            )
            if self.eat("="):
                default = self.assignment()
                value = self.node(
                    nodes.AssignmentPattern, tok.start, left=value, right=default
                )
        return self.node(
            nodes.Property,
            tok.start,
            key=key,
            value=value,
            kind="init",
            method=False,
            shorthand=shorthand,
            computed=computed,
        )

    # -- left hand side expressions ----------------------------------------------

    def subscripts(self, *, no_call: bool = False) -> nodes.Node:
        """LeftHandSideExpression: a primary expression and what follows it."""
        start = self.tok.start
        tok = self.tok
        if (
            tok.kind == "name"
            and not tok.escaped
            and tok.value in ("new", "super", "import")
        ):
            if tok.value == "new":
                node = self.new_expression()
            elif tok.value == "super":
                node = self.super_expression()
            else:
                node = self.import_expression()
        else:
            node = self.primary()
            if node is self.arrow_node:
                return node
        optional_chain = False
        while True:
            tok = self.tok
            optional = False
            if tok.kind == "punct":
                value = tok.value
                if value == "?.":
                    if no_call:
                        self.error("'?.' is not allowed after 'new'")
                    self.check_cover()
                    self.advance()
                    optional = optional_chain = True
                    tok = self.tok
                    value = tok.value if tok.kind == "punct" else ""
                    if tok.kind == "template":
                        self.error("a template cannot follow '?.'")
                    if value not in ("[", "("):
                        value = "."
                elif value == ".":
                    self.check_cover()
                    self.advance()
                if value == ".":
                    prop = self.member_name()
                    node = self.node(
                        nodes.MemberExpression,
                        start,
                        object=node,
                        property=prop,
                        computed=False,
                        optional=optional,
                    )
                elif value == "[":
                    self.check_cover()
                    self.advance()
                    prop = self.expression()
                    self.expect("]")
                    node = self.node(
                        nodes.MemberExpression,
                        start,
                        object=node,
                        property=prop,
                        computed=True,
                        optional=optional,
                    )
                elif value == "(" and not no_call:
                    self.check_cover()
                    if (
                        isinstance(node, nodes.Identifier)
                        and node.name == "async"
                        and node.end - node.start == 5
                        and node.start == start
                        and not node.parens
                        and not optional
                        and not tok.nl_before
                    ):
                        node, is_arrow = self.async_call_or_arrow(start, node)
                        if is_arrow:
                            return node
                        continue
                    arguments = self.arguments()
                    node = self.node(
                        nodes.CallExpression,
                        start,
                        callee=node,
                        arguments=arguments,
                        optional=optional,
                    )
                else:
                    break
            elif tok.kind == "template":
                if optional_chain:
                    self.error("a template cannot follow an optional chain")
                self.check_cover()
                quasi = self.template(tagged=True)
                node = self.node(
                    nodes.TaggedTemplateExpression, start, tag=node, quasi=quasi
                )
            else:
                break
        if optional_chain:
            node = self.node(nodes.ChainExpression, start, expression=node)
        return node

    def member_name(self) -> nodes.Node:
        tok = self.tok
        if tok.kind == "private":
            self.advance()
            self.use_private(tok.value, tok.start)
            return self.node(nodes.PrivateIdentifier, tok.start, name=tok.value)
        return self.identifier_name()

    def arguments(self) -> list[nodes.Node]:
        self.expect("(")
        arguments = []
        while not self.is_punct(")"):
            if self.is_punct("..."):
                start = self.advance().start
                argument = self.assignment()
                arguments.append(
                    self.node(
                        nodes.SpreadElement, start, argument=argument, comma=False
                    )
                )
            else:
                arguments.append(self.assignment())
            if not self.is_punct(")"):
                self.expect(",")
        self.expect(")")
        return arguments

    def async_call_or_arrow(
        self, start: int, callee: nodes.Node
    ) -> tuple[nodes.Node, bool]:
        """CoverCallExpressionAndAsyncArrowHead."""
        saved = self.save_positions()
        outer_init, outer_proto = self.cover_init, self.cover_proto
        self.cover_init = self.cover_proto = None
        self.expect("(")
        arguments = []
        while not self.is_punct(")"):
            if self.is_punct("..."):
                spread_start = self.advance().start
                argument = self.assignment(pattern_ok=True)
                spread = self.node(
                    nodes.SpreadElement, spread_start, argument=argument, comma=False
                )
                spread.comma = self.is_punct(",")
                arguments.append(spread)
            else:
                arguments.append(self.assignment(pattern_ok=True))
            if not self.is_punct(")"):
                self.expect(",")
        self.expect(")")
        if self.is_punct("=>"):
            if self.yield_pos is not None:
                self.error("'yield' is not allowed here", self.yield_pos)
            if self.await_pos is not None or self.await_name_pos is not None:
                pos = self.await_pos
                self.error(
                    "'await' is not allowed here",
                    self.await_name_pos if pos is None else pos,
                )
            params = [
                self.rest_from(a, last=i == len(arguments) - 1, binding=True)
                if isinstance(a, nodes.SpreadElement)
                else self.to_pattern(a, binding=True)
                for i, a in enumerate(arguments)
            ]
            self.cover_init, self.cover_proto = outer_init, outer_proto
            self.leave_head(saved)
            return self.arrow(start, params, is_async=True), True
        self.check_cover()
        self.cover_init, self.cover_proto = outer_init, outer_proto
        self.merge_positions(saved)
        node = self.node(
            nodes.CallExpression,
            start,
            callee=callee,
            arguments=arguments,
            optional=False,
        )
        return node, False

    def leave_head(
        self, saved: tuple[int | None, int | None, int | None, bool]
    ) -> None:
        """Back to the enclosing cover after arrow parameters.

        An ``await`` name in them is still inside an enclosing ``async(...)``.
        """
        name_pos = self.await_name_pos
        self.restore_positions(saved)
        if self.await_name_pos is None:
            self.await_name_pos = name_pos

    def merge_positions(
        self, saved: tuple[int | None, int | None, int | None, bool]
    ) -> None:
        """Keep the earliest ``yield`` and ``await`` for the enclosing cover."""
        yield_pos, await_pos, name_pos, _ = saved
        if yield_pos is not None:
            self.yield_pos = yield_pos
        if await_pos is not None:
            self.await_pos = await_pos
        if name_pos is not None:
            self.await_name_pos = name_pos

    def new_expression(self) -> nodes.Node:
        self.enter()
        start = self.tok.start
        meta = self.identifier_name()
        if self.eat("."):
            if not self.is_word("target"):
                self.unexpected("expected 'target'")
            if not self.ctx.new_target:
                self.error("'new.target' is only allowed in functions", start)
            prop = self.identifier_name()
            node = self.node(nodes.MetaProperty, start, meta=meta, property=prop)
            self.depth -= 1
            return node
        callee_start = self.tok.start
        if self.is_word("import") and self.peek().value == "(":
            self.error("'new' cannot be used with 'import()'")
        if self.is_word("super") and self.peek().value == "(":
            self.error("'new' cannot be used with 'super()'")
        callee = self.subscripts(no_call=True)
        if callee is self.arrow_node:
            self.error("an arrow function cannot be constructed", callee_start)
        self.check_cover()
        arguments = self.arguments() if self.is_punct("(") else []
        self.depth -= 1
        return self.node(nodes.NewExpression, start, callee=callee, arguments=arguments)

    def super_expression(self) -> nodes.Node:
        start = self.advance().start
        node = self.node(nodes.Super, start)
        tok = self.tok
        if tok.kind == "punct" and tok.value == "(":
            if not self.ctx.super_call:
                self.error(
                    "'super' call is only allowed in a derived constructor", start
                )
        elif tok.kind == "punct" and tok.value in (".", "["):
            if not self.ctx.super_property:
                self.error("'super' is only allowed in methods", start)
            if tok.value == "." and self.peek().kind == "private":
                self.error("'super' cannot reach a private name")
        else:
            self.unexpected("expected '(', '.' or '['")
        return node

    def import_expression(self) -> nodes.Node:
        """``import(source, options)`` and ``import.meta``."""
        start = self.tok.start
        meta = self.identifier_name()
        if self.eat("."):
            if not self.is_word("meta"):
                self.unexpected("expected 'meta'")
            if not self.module:
                self.error("'import.meta' is only allowed in modules", start)
            prop = self.identifier_name()
            return self.node(nodes.MetaProperty, start, meta=meta, property=prop)
        self.expect("(")
        source = self.assignment()
        options = None
        if self.eat(",") and not self.is_punct(")"):
            options = self.assignment()
            self.eat(",")
        self.expect(")")
        return self.node(nodes.ImportExpression, start, source=source, options=options)

    # -- primary expressions ---------------------------------------------------

    def primary(self) -> nodes.Node:
        tok = self.tok
        kind = tok.kind
        if kind == "name":
            return self.name_expression()
        if kind in ("num", "string", "bigint"):
            return self.literal()
        if kind == "punct":
            value = tok.value
            if value == "(":
                return self.parenthesized()
            if value == "[":
                return self.array_literal()
            if value == "{":
                return self.object_literal()
            if value in ("/", "/="):
                return self.regexp_literal()
        elif kind == "template":
            return self.template(tagged=False)
        self.unexpected()

    def name_expression(self) -> nodes.Node:
        tok = self.tok
        word = tok.value
        start = tok.start
        if not tok.escaped:
            if word == "this":
                self.advance()
                return self.node(nodes.ThisExpression, start)
            if word in ("null", "true", "false"):
                self.advance()
                value = None if word == "null" else word == "true"
                return self.node(
                    nodes.Literal,
                    start,
                    value=value,
                    raw=word,
                    regex=None,
                    bigint=None,
                )
            if word == "function":
                return self.function(start, is_async=False, declaration=False)
            if word == "class":
                return self.class_(start, declaration=False)
            if word == "async":
                node = self.async_expression()
                if node is not None:
                    return node
        self.advance()
        if self.is_punct("=>") and not self.tok.nl_before:
            self.check_identifier(word, start, binding=True)
            if word == "await" and self.await_name_pos is None:
                self.await_name_pos = start
            param = self.node_at(nodes.Identifier, start, tok.end, name=word)
            return self.arrow(start, [param], is_async=False)
        self.check_identifier(word, start)
        if word == "await" and self.await_name_pos is None:
            self.await_name_pos = start
        return self.node_at(nodes.Identifier, start, tok.end, name=word)

    def node_at(
        self, cls: type[nodes.Node], start: int, end: int, **fields: object
    ) -> nodes.Node:
        return cls(start, end, self.lexer.lines, **fields)

    def async_expression(self) -> nodes.Node | None:
        """An async function expression or ``async x => ...``, else ``None``."""
        start = self.tok.start
        following = self.peek()
        if following.nl_before or following.kind != "name":
            return None
        if following.value == "function" and not following.escaped:
            self.advance()
            return self.function(start, is_async=True, declaration=False)
        arrow = self.lexer.lex(following.end)
        if not (arrow.kind == "punct" and arrow.value == "=>"):
            return None
        self.advance()
        name = self.tok
        if name.value == "await":
            self.error("'await' cannot be a parameter of an async function")
        self.check_identifier(name.value, name.start, binding=True)
        self.advance()
        param = self.node(nodes.Identifier, name.start, name=name.value)
        self.enter()
        node = self.arrow(start, [param], is_async=True)
        self.depth -= 1
        return node

    def literal(self) -> nodes.Node:
        tok = self.tok
        if tok.legacy is not None and self.ctx.strict:
            self.error("legacy octal is not allowed in strict mode", tok.legacy)
        self.advance()
        kind = tok.kind
        return self.node(
            nodes.Literal,
            tok.start,
            value=tok.value,
            raw=self.source[tok.start : tok.end],
            regex=None,
            bigint=tok.digits if kind == "bigint" else None,
        )

    def regexp_literal(self) -> nodes.Node:
        token = self.lexer.regexp(self.tok.start)
        if self.validate_regexp is not None:
            try:
                self.validate_regexp(token.value, token.flags)
            except Exception as error:  # noqa: BLE001 (the validator's choice)
                message = error.args[0] if error.args else "invalid pattern"
                offset = getattr(error, "offset", None)
                # The pattern starts after the literal's opening slash.
                at = token.start if offset is None else token.start + 1 + offset
                self.error(f"invalid regular expression: {message}", at)
        self.tok = token
        self.advance()
        return self.node(
            nodes.Literal,
            token.start,
            value=None,
            raw=self.source[token.start : token.end],
            regex={"pattern": token.value, "flags": token.flags},
            bigint=None,
        )

    def template(self, *, tagged: bool) -> nodes.Node:
        """TemplateLiteral (sec-template-literals)."""
        start = self.tok.start
        quasis = []
        expressions = []
        while True:
            tok = self.tok
            if tok.value is None and not tagged:
                self.error("invalid escape in a template", tok.start)
            tail = tok.tail
            quasis.append(
                self.node_at(
                    nodes.TemplateElement,
                    tok.start + 1,
                    tok.end - (1 if tail else 2),
                    value={"cooked": tok.value, "raw": tok.raw},
                    tail=tail,
                )
            )
            self.advance()
            if tail:
                break
            expressions.append(self.expression())
            if not self.is_punct("}"):
                self.unexpected("expected '}'")
            self.tok = self.lexer.template_part(self.tok.start)
        return self.node(
            nodes.TemplateLiteral, start, quasis=quasis, expressions=expressions
        )

    def parenthesized(self) -> nodes.Node:
        """CoverParenthesizedExpressionAndArrowParameterList."""
        start = self.advance().start
        if self.eat(")"):
            if not self.is_punct("=>"):
                self.unexpected("expected '=>'")
            return self.arrow(start, [], is_async=False)
        saved = self.save_positions()
        outer_init, outer_proto = self.cover_init, self.cover_proto
        self.cover_init = self.cover_proto = None
        items = []
        rest = None
        trailing_comma = False
        inner_start = self.tok.start
        while True:
            if self.is_punct("..."):
                rest_start = self.advance().start
                argument = self.binding_target()
                rest = self.node(nodes.RestElement, rest_start, argument=argument)
                break
            items.append(self.assignment(pattern_ok=True))
            if not self.eat(","):
                break
            if self.is_punct(")"):
                trailing_comma = True
                break
        inner_end = self.prev_end
        self.expect(")")
        if self.is_punct("=>") and not self.tok.nl_before:
            if self.yield_pos is not None:
                self.error("'yield' is not allowed in parameters", self.yield_pos)
            if self.await_pos is not None:
                self.error("'await' is not allowed in parameters", self.await_pos)
            params = [self.to_pattern(item, binding=True) for item in items]
            if rest is not None:
                params.append(rest)
            self.cover_init, self.cover_proto = outer_init, outer_proto
            self.leave_head(saved)
            return self.arrow(start, params, is_async=False)
        if rest is not None or trailing_comma:
            self.unexpected("expected '=>'")
        self.merge_positions(saved)
        self.no_in = saved[3]
        if len(items) == 1:
            node = items[0]
            if node is self.arrow_node:
                self.arrow_node = None
        else:
            self.check_cover()
            node = self.node_at(
                nodes.SequenceExpression, inner_start, inner_end, expressions=items
            )
        # In parentheses and no arrow, so never a pattern.
        self.check_cover()
        self.cover_init, self.cover_proto = outer_init, outer_proto
        node.parens = True
        return node

    def array_literal(self) -> nodes.Node:
        start = self.advance().start
        elements: list[nodes.Node | None] = []
        while not self.is_punct("]"):
            if self.eat(","):
                elements.append(None)
                continue
            if self.is_punct("..."):
                spread_start = self.advance().start
                argument = self.assignment(pattern_ok=True)
                spread = self.node(
                    nodes.SpreadElement, spread_start, argument=argument, comma=False
                )
                spread.comma = self.is_punct(",")
                elements.append(spread)
            else:
                elements.append(self.assignment(pattern_ok=True))
            if not self.is_punct("]"):
                self.expect(",")
        self.expect("]")
        return self.node(nodes.ArrayExpression, start, elements=elements)

    def object_literal(self) -> nodes.Node:
        start = self.advance().start
        properties: list[nodes.Node] = []
        seen_proto = False
        while not self.is_punct("}"):
            if self.is_punct("..."):
                spread_start = self.advance().start
                argument = self.assignment(pattern_ok=True)
                spread = self.node(
                    nodes.SpreadElement, spread_start, argument=argument, comma=False
                )
                spread.comma = self.is_punct(",")
                properties.append(spread)
            else:
                prop = self.object_property()
                properties.append(prop)
                if (
                    prop.kind == "init"
                    and not prop.computed
                    and not prop.method
                    and not prop.shorthand
                ):
                    key = prop.key
                    name = key.name if isinstance(key, nodes.Identifier) else key.value
                    if name == "__proto__":
                        if seen_proto and self.cover_proto is None:
                            self.cover_proto = key.start
                        seen_proto = True
            if not self.is_punct("}"):
                self.expect(",")
        self.expect("}")
        return self.node(nodes.ObjectExpression, start, properties=properties)

    def object_property(self) -> nodes.Node:
        start = self.tok.start
        is_async = generator = False
        kind = "init"
        if self.is_word("async") and self.modifier_ahead(same_line=True):
            self.advance()
            is_async = True
        if self.eat("*"):
            generator = True
        elif (
            not is_async
            and (self.is_word("get") or self.is_word("set"))
            and self.modifier_ahead(star=False)
        ):
            kind = self.advance().value
        tok = self.tok
        key, computed = self.property_key()
        method = shorthand = False
        if self.is_punct("(") or is_async or generator or kind != "init":
            method = kind == "init"
            ctx = self.function_context(is_async=is_async, generator=generator)
            ctx.super_property = True
            value_start = self.tok.start
            params, body = self.params_and_body(
                ctx, unique=True, accessor="" if kind == "init" else kind
            )
            value = self.node(
                nodes.FunctionExpression,
                value_start,
                id=None,
                params=params,
                body=body,
                generator=generator,
                source_start=start,
                strict=ctx.strict,
                **{"async": is_async},
            )
        elif self.eat(":"):
            value = self.assignment(pattern_ok=True)
        else:
            if tok.kind != "name" or computed:
                self.unexpected("expected ':'")
            self.check_identifier(tok.value, tok.start)
            if tok.value == "await" and self.await_name_pos is None:
                self.await_name_pos = tok.start
            shorthand = True
            value = self.node_at(nodes.Identifier, key.start, key.end, name=key.name)
            if self.is_punct("="):
                if self.cover_init is None:
                    self.cover_init = self.tok.start
                self.advance()
                default = self.assignment()
                value = self.node(
                    nodes.AssignmentPattern, start, left=value, right=default
                )
        return self.node(
            nodes.Property,
            start,
            key=key,
            value=value,
            kind=kind,
            method=method,
            shorthand=shorthand,
            computed=computed,
        )

    # -- modules -------------------------------------------------------------

    def module_name(self) -> nodes.Node:
        """ModuleExportName: an IdentifierName or a well-formed string."""
        tok = self.tok
        if tok.kind == "string":
            text = from_code_units(tok.value)
            if any(0xD800 <= ord(c) <= 0xDFFF for c in text):
                self.error("a module export name must be well-formed")
            return self.literal()
        return self.identifier_name()

    def module_source(self) -> nodes.Node:
        if self.tok.kind != "string":
            self.unexpected("expected a module specifier")
        return self.literal()

    def import_attributes(self) -> list[nodes.Node]:
        """``with { type: "json" }``."""
        if not self.eat_word("with"):
            return []
        self.expect("{")
        attributes = []
        keys = set()
        while not self.is_punct("}"):
            start = self.tok.start
            if self.tok.kind == "string":
                key = self.literal()
                name = key.value
            else:
                key = self.identifier_name()
                name = key.name
            if name in keys:
                self.error("duplicate import attribute", start)
            keys.add(name)
            self.expect(":")
            if self.tok.kind != "string":
                self.unexpected("expected a string")
            value = self.literal()
            attributes.append(
                self.node(nodes.ImportAttribute, start, key=key, value=value)
            )
            if not self.is_punct("}"):
                self.expect(",")
        self.expect("}")
        return attributes

    def import_binding(self) -> nodes.Node:
        ident = self.identifier(binding=True)
        self.declare_lexical(ident.name, ident.start)
        return ident

    def import_declaration(self) -> nodes.Node:
        start = self.advance().start
        specifiers = []
        if self.tok.kind != "string":
            more = True
            if self.tok.kind == "name":
                local = self.import_binding()
                specifiers.append(
                    self.node(nodes.ImportDefaultSpecifier, local.start, local=local)
                )
                more = self.eat(",")
            if more:
                if self.is_punct("*"):
                    star = self.advance().start
                    self.expect_word("as")
                    local = self.import_binding()
                    specifiers.append(
                        self.node(nodes.ImportNamespaceSpecifier, star, local=local)
                    )
                else:
                    self.import_specifiers(specifiers)
            self.expect_word("from")
        source = self.module_source()
        attributes = self.import_attributes()
        self.semicolon()
        return self.node(
            nodes.ImportDeclaration,
            start,
            specifiers=specifiers,
            source=source,
            attributes=attributes,
        )

    def import_specifiers(self, specifiers: list[nodes.Node]) -> None:
        self.expect("{")
        while not self.is_punct("}"):
            start = self.tok.start
            tok = self.tok
            imported = self.module_name()
            if self.eat_word("as"):
                local = self.import_binding()
            else:
                if tok.kind == "string":
                    self.unexpected("expected 'as'")
                self.check_identifier(tok.value, tok.start, binding=True)
                local = self.node_at(
                    nodes.Identifier, imported.start, imported.end, name=imported.name
                )
                self.declare_lexical(local.name, local.start)
            specifiers.append(
                self.node(nodes.ImportSpecifier, start, imported=imported, local=local)
            )
            if not self.is_punct("}"):
                self.expect(",")
        self.expect("}")

    def add_export(self, name: str, pos: int) -> None:
        if name in self.exported:
            self.error(f"duplicate export {name!r}", pos)
        self.exported.add(name)

    def export_declaration(self) -> nodes.Node:
        start = self.advance().start
        if self.is_punct("*"):
            return self.export_all(start)
        if self.is_punct("{"):
            return self.export_named(start)
        if self.is_word("default"):
            return self.export_default(start)
        tok = self.tok
        if self.is_word("var") or self.is_word("let") or self.is_word("const"):
            declaration = self.variable_statement()
            for declarator in declaration.declarations:
                for ident in self.bound_names(declarator.id):
                    self.add_export(ident.name, ident.start)
        elif self.is_word("function"):
            declaration = self.function_declaration(tok.start, is_async=False)
            self.add_export(declaration.id.name, declaration.id.start)
        elif self.is_word("async") and self.async_function_ahead():
            self.advance()
            declaration = self.function_declaration(tok.start, is_async=True)
            self.add_export(declaration.id.name, declaration.id.start)
        elif self.is_word("class"):
            declaration = self.class_(tok.start, declaration=True)
            self.add_export(declaration.id.name, declaration.id.start)
        else:
            self.unexpected("expected a declaration")
        return self.node(
            nodes.ExportNamedDeclaration,
            start,
            declaration=declaration,
            specifiers=[],
            source=None,
            attributes=[],
        )

    def export_all(self, start: int) -> nodes.Node:
        self.advance()
        exported = None
        if self.eat_word("as"):
            tok = self.tok
            exported = self.module_name()
            self.add_export(tok.value, tok.start)
        self.expect_word("from")
        source = self.module_source()
        attributes = self.import_attributes()
        self.semicolon()
        return self.node(
            nodes.ExportAllDeclaration,
            start,
            exported=exported,
            source=source,
            attributes=attributes,
        )

    def export_named(self, start: int) -> nodes.Node:
        self.expect("{")
        specifiers = []
        locals_: list[Token] = []
        while not self.is_punct("}"):
            item_start = self.tok.start
            local_tok = self.tok
            local = self.module_name()
            exported_tok = local_tok
            if self.eat_word("as"):
                exported_tok = self.tok
                exported = self.module_name()
            else:
                exported = self.node_at(
                    type(local), local.start, local.end, **self.copy_fields(local)
                )
            self.add_export(exported_tok.value, exported_tok.start)
            locals_.append(local_tok)
            specifiers.append(
                self.node(
                    nodes.ExportSpecifier,
                    item_start,
                    local=local,
                    exported=exported,
                )
            )
            if not self.is_punct("}"):
                self.expect(",")
        self.expect("}")
        source = None
        attributes: list[nodes.Node] = []
        if self.eat_word("from"):
            source = self.module_source()
            attributes = self.import_attributes()
        else:
            for tok in locals_:
                if tok.kind == "string":
                    self.error("a string name needs 'from'", tok.start)
                self.check_identifier(tok.value, tok.start)
                self.local_exports.append((tok.value, tok.start))
        self.semicolon()
        return self.node(
            nodes.ExportNamedDeclaration,
            start,
            declaration=None,
            specifiers=specifiers,
            source=source,
            attributes=attributes,
        )

    def copy_fields(self, node: nodes.Node) -> dict[str, object]:
        if isinstance(node, nodes.Identifier):
            return {"name": node.name}
        return {name: getattr(node, name) for name in node.__slots__}

    def export_default(self, start: int) -> nodes.Node:
        tok = self.advance()
        self.add_export("default", tok.start)
        head = self.tok
        if self.is_word("function"):
            declaration = self.function_declaration(
                head.start, is_async=False, default_export=True
            )
        elif self.is_word("async") and self.async_function_ahead():
            self.advance()
            declaration = self.function_declaration(
                head.start, is_async=True, default_export=True
            )
        elif self.is_word("class"):
            declaration = self.class_(head.start, declaration=True, default_export=True)
        else:
            declaration = self.assignment()
            self.semicolon()
        return self.node(nodes.ExportDefaultDeclaration, start, declaration=declaration)


_NO_ARGUMENT = frozenset((")", "]", "}", ",", ";", ":", "?", "="))

_STATEMENT_WORDS: dict[str, Callable[[Parser], nodes.Node]] = {
    "if": Parser.if_statement,
    "for": Parser.for_statement,
    "while": Parser.while_statement,
    "do": Parser.do_statement,
    "continue": Parser.jump_statement,
    "break": Parser.jump_statement,
    "return": Parser.return_statement,
    "with": Parser.with_statement,
    "switch": Parser.switch_statement,
    "throw": Parser.throw_statement,
    "try": Parser.try_statement,
    "debugger": Parser.debugger_statement,
}


def parse_script(
    source: str,
    *,
    strict: bool = False,
    validate_regexp: ValidateRegExp | None = validate_pattern,
) -> nodes.Program:
    """Parse an engine string as a Script (``sourceType`` ``"script"``).

    Regular expression literals are checked by ``validate_regexp``, the
    regexp engine's :func:`validate_pattern` by default; ``None`` checks only
    their flags. Raises :class:`~.errors.JSSyntaxError`.
    """
    return Parser(
        source, strict=strict, validate_regexp=validate_regexp
    ).parse_program()


def parse_eval(
    source: str,
    *,
    strict: bool = False,
    new_target: bool = False,
    super_property: bool = False,
    super_call: bool = False,
    arguments_forbidden: bool = False,
    private_names: Iterable[str] = (),
    validate_regexp: ValidateRegExp | None = validate_pattern,
) -> nodes.Program:
    """Parse the code of an ``eval``, a Script in the context of its caller
    (``sec-performeval``): ``strict`` for a direct eval in strict code, and
    what the caller allows of ``new.target``, ``super``, ``arguments`` and
    private names (without their ``#``).
    """
    parser = Parser(source, strict=strict, validate_regexp=validate_regexp)
    context = parser.ctx
    context.new_target = new_target
    context.super_property = super_property
    context.super_call = super_call
    context.arguments_forbidden = arguments_forbidden
    outer = PrivateNames()
    outer.declared = {name: ("field", False) for name in private_names}
    parser.privates.append(outer)
    program = parser.parse_program()
    for name, pos in outer.used:
        if name not in outer.declared:
            parser.error(f"undeclared private name #{name}", pos)
    return program


def parse_dynamic_function(
    parameters: str,
    body: str,
    *,
    validate_regexp: ValidateRegExp | None = validate_pattern,
    generator: bool = False,
    asynchronous: bool = False,
) -> tuple[str, nodes.Node]:
    """The source text and the node of ``Function(parameters, body)``
    (``sec-createdynamicfunction``). Each part has to parse by itself, so
    that neither can close what the other opens.
    """
    for text, part in ((parameters, "parameters"), (body, "body")):
        parser = Parser(text, validate_regexp=validate_regexp)
        parser.ctx = parser.function_context(is_async=asynchronous, generator=generator)
        parser.scopes.append(Scope(is_var_scope=True))
        if part == "parameters":
            parser.parameter_list("")
        else:
            parser.directive_prologue(simple_params=True)
            while parser.tok.kind != "eof":
                parser.statement("list")
    keyword = "function*" if generator else "function"
    if asynchronous:
        keyword = f"async {keyword}"
    source = f"{keyword} anonymous({parameters}\n) {{\n{body}\n}}"
    program = parse_script(source, validate_regexp=validate_regexp)
    return source, program.body[0]


def parse_function_body(
    parameters: Sequence[str],
    body: str,
    *,
    validate_regexp: ValidateRegExp | None = validate_pattern,
) -> nodes.Node:
    """The node of a sloppy function whose parameters are the identifiers
    ``parameters`` and whose *FunctionBody* is ``body``, parsed by itself, so
    that it cannot close what is around it. Positions are those of ``body``;
    all strings are engine strings. Raises :class:`~.errors.JSSyntaxError`.
    """
    identifiers = []
    for text in parameters:
        parser = Parser(text, validate_regexp=validate_regexp)
        parser.ctx = parser.function_context(is_async=False, generator=False)
        ident = parser.identifier(binding=True)
        if parser.tok.kind != "eof" or ident.start != 0 or ident.end != len(text):
            parser.error("a parameter name must be an identifier", 0)
        ident.start = ident.end = 0
        identifiers.append(ident)
    parser = Parser(body, validate_regexp=validate_regexp)
    context = parser.ctx = parser.function_context(is_async=False, generator=False)
    parser.scopes.append(Scope(is_var_scope=True))
    names = parser.declare_params(identifiers)
    statements = parser.directive_prologue(simple_params=True)
    while parser.tok.kind != "eof":
        statements.append(parser.statement("list"))
    parser.check_params(names, None, False)
    lines = parser.lexer.lines
    block = nodes.BlockStatement(0, len(body), lines, body=statements)
    return nodes.FunctionExpression(
        0,
        len(body),
        lines,
        id=None,
        params=identifiers,
        body=block,
        generator=False,
        source_start=0,
        strict=context.strict,
        **{"async": False},
    )


def parse_module(
    source: str, *, validate_regexp: ValidateRegExp | None = validate_pattern
) -> nodes.Program:
    """Parse an engine string as a Module (``sourceType`` ``"module"``).

    ``validate_regexp`` is as for :func:`parse_script`.
    """
    return Parser(source, module=True, validate_regexp=validate_regexp).parse_program()


__all__ += ["JSSyntaxError", "parse_function_body"]
