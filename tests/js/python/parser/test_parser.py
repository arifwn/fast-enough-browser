"""ESTree output of the parser, written by hand from the ESTree specification."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import fastenough
from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser import (
    MAX_NESTING_DEPTH,
    JSSyntaxError,
    nodes,
    parse_module,
    parse_script,
)

NPM = Path("/home/arif/.asdf/installs/nodejs/26.15.0/lib/node_modules/npm")
PYTHON311 = Path("/home/arif/.asdf/installs/python/3.11.13/bin/python")


def node(type_, **fields):
    return {"type": type_, **fields}


def ident(name):
    return node("Identifier", name=name)


def num(value, raw=None):
    return node("Literal", value=float(value), raw=raw or str(value))


def string(value, raw=None):
    return node("Literal", value=value, raw=raw or f"'{value}'")


def expr(expression):
    return node("ExpressionStatement", expression=expression)


def binary(operator, left, right, kind="BinaryExpression"):
    return node(kind, operator=operator, left=left, right=right)


def assign(left, right, operator="="):
    return binary(operator, left, right, "AssignmentExpression")


def member(obj, prop, *, computed=False, optional=False):
    return node(
        "MemberExpression",
        object=obj,
        property=prop,
        computed=computed,
        optional=optional,
    )


def call(callee, *arguments, optional=False):
    return node(
        "CallExpression",
        callee=callee,
        arguments=list(arguments),
        optional=optional,
    )


def block(*body):
    return node("BlockStatement", body=list(body))


def func(type_, name=None, params=(), body=(), *, generator=False, is_async=False):
    return node(
        type_,
        id=None if name is None else ident(name),
        params=list(params),
        body=block(*body),
        generator=generator,
        **{"async": is_async},
    )


def arrow(params, body, *, expression=True, is_async=False):
    return node(
        "ArrowFunctionExpression",
        id=None,
        params=list(params),
        body=body,
        generator=False,
        expression=expression,
        **{"async": is_async},
    )


def prop(key, value, *, kind="init", method=False, shorthand=False, computed=False):
    return node(
        "Property",
        key=key,
        value=value,
        kind=kind,
        method=method,
        shorthand=shorthand,
        computed=computed,
    )


def declare(kind, *pairs):
    return node(
        "VariableDeclaration",
        kind=kind,
        declarations=[
            node("VariableDeclarator", id=target, init=init) for target, init in pairs
        ],
    )


def tree(source, parse=parse_script):
    program = parse(to_code_units(source)).to_dict(positions=False)
    assert program["type"] == "Program"
    return program["body"]


A, B, C, D, X = (ident(n) for n in "abcdx")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("this", node("ThisExpression")),
        ("null", node("Literal", value=None, raw="null")),
        ("true", node("Literal", value=True, raw="true")),
        ("0x10", num(16, "0x10")),
        ("('a\\n')", string("a\n", "'a\\n'")),
        ("('\U0001f600')", string("\ud83d\ude00", "'\ud83d\ude00'")),
        ("12n", node("Literal", value=12, raw="12n", bigint="12")),
        (
            "/a[/]/gi",
            node(
                "Literal",
                value=None,
                raw="/a[/]/gi",
                regex={"pattern": "a[/]", "flags": "gi"},
            ),
        ),
        ("a + b * c", binary("+", A, binary("*", B, C))),
        ("a * b + c", binary("+", binary("*", A, B), C)),
        ("a - b - c", binary("-", binary("-", A, B), C)),
        ("a ** b ** c", binary("**", A, binary("**", B, C))),
        ("(a + b) * c", binary("*", binary("+", A, B), C)),
        ("a / b / c", binary("/", binary("/", A, B), C)),
        ("a < b == c", binary("==", binary("<", A, B), C)),
        ("a in b instanceof c", binary("instanceof", binary("in", A, B), C)),
        ("a << b >>> c", binary(">>>", binary("<<", A, B), C)),
        (
            "a || b && c",
            binary(
                "||", A, binary("&&", B, C, "LogicalExpression"), "LogicalExpression"
            ),
        ),
        (
            "a ?? b ?? c",
            binary(
                "??", binary("??", A, B, "LogicalExpression"), C, "LogicalExpression"
            ),
        ),
        (
            "!typeof -a",
            node(
                "UnaryExpression",
                operator="!",
                prefix=True,
                argument=node(
                    "UnaryExpression",
                    operator="typeof",
                    prefix=True,
                    argument=node(
                        "UnaryExpression", operator="-", prefix=True, argument=A
                    ),
                ),
            ),
        ),
        ("++a", node("UpdateExpression", operator="++", prefix=True, argument=A)),
        ("a--", node("UpdateExpression", operator="--", prefix=False, argument=A)),
        ("a = b = c", assign(A, assign(B, C))),
        ("a ??= b", assign(A, B, "??=")),
        ("a ||= b", assign(A, B, "||=")),
        (
            "a ? b : c ? d : x",
            node(
                "ConditionalExpression",
                test=A,
                consequent=B,
                alternate=node(
                    "ConditionalExpression", test=C, consequent=D, alternate=X
                ),
            ),
        ),
        ("a, b, c", node("SequenceExpression", expressions=[A, B, C])),
        ("a.b.c", member(member(A, B), C)),
        ("a[b]", member(A, B, computed=True)),
        ("a.if", member(A, ident("if"))),
        ("f(a, ...b)", call(ident("f"), A, node("SpreadElement", argument=B))),
        (
            "new a.b(c)",
            node("NewExpression", callee=member(A, B), arguments=[C]),
        ),
        ("new a", node("NewExpression", callee=A, arguments=[])),
        (
            "new new a()()",
            node(
                "NewExpression",
                callee=node("NewExpression", callee=A, arguments=[]),
                arguments=[],
            ),
        ),
        (
            "a?.b.c",
            node("ChainExpression", expression=member(member(A, B, optional=True), C)),
        ),
        (
            "a?.[b]?.(c)",
            node(
                "ChainExpression",
                expression=call(
                    member(A, B, computed=True, optional=True), C, optional=True
                ),
            ),
        ),
        (
            "(a?.b).c",
            member(node("ChainExpression", expression=member(A, B, optional=True)), C),
        ),
        (
            "a?.5:0",
            node(
                "ConditionalExpression",
                test=A,
                consequent=num(0.5, ".5"),
                alternate=num(0),
            ),
        ),
        (
            "[a, , ...b]",
            node(
                "ArrayExpression", elements=[A, None, node("SpreadElement", argument=B)]
            ),
        ),
        ("[,]", node("ArrayExpression", elements=[None])),
        (
            "({a, b: c, 'd': x, 1: a, [b]: c, ...d})",
            node(
                "ObjectExpression",
                properties=[
                    prop(A, A, shorthand=True),
                    prop(B, C),
                    prop(string("d"), X),
                    prop(num(1), A),
                    prop(B, C, computed=True),
                    node("SpreadElement", argument=D),
                ],
            ),
        ),
        (
            "({get a() {}, set a(b) {}, c() {}, async *d() {}})",
            node(
                "ObjectExpression",
                properties=[
                    prop(A, func("FunctionExpression"), kind="get"),
                    prop(A, func("FunctionExpression", params=[B]), kind="set"),
                    prop(C, func("FunctionExpression"), method=True),
                    prop(
                        D,
                        func("FunctionExpression", generator=True, is_async=True),
                        method=True,
                    ),
                ],
            ),
        ),
        ("x => x", arrow([X], X)),
        ("() => {}", arrow([], block(), expression=False)),
        (
            "(a, b = c, ...d) => a",
            arrow(
                [
                    A,
                    node("AssignmentPattern", left=B, right=C),
                    node("RestElement", argument=D),
                ],
                A,
            ),
        ),
        ("async x => x", arrow([X], X, is_async=True)),
        (
            "async (a, b) => await a",
            arrow([A, B], node("AwaitExpression", argument=A), is_async=True),
        ),
        ("async(a, b)", call(ident("async"), A, B)),
        ("async\nx => x", None),
        (
            "({a, b: [c]}) => 1",
            arrow(
                [
                    node(
                        "ObjectPattern",
                        properties=[
                            prop(A, A, shorthand=True),
                            prop(B, node("ArrayPattern", elements=[C])),
                        ],
                    )
                ],
                num(1),
            ),
        ),
        (
            "({a = b} = c)",
            assign(
                node(
                    "ObjectPattern",
                    properties=[
                        prop(
                            A,
                            node("AssignmentPattern", left=A, right=B),
                            shorthand=True,
                        )
                    ],
                ),
                C,
            ),
        ),
        (
            "[a, [b = c], ...d.x] = a",
            assign(
                node(
                    "ArrayPattern",
                    elements=[
                        A,
                        node(
                            "ArrayPattern",
                            elements=[node("AssignmentPattern", left=B, right=C)],
                        ),
                        node("RestElement", argument=member(D, X)),
                    ],
                ),
                A,
            ),
        ),
        ("(a) = 1", assign(A, num(1))),
        ("f() = 1", assign(call(ident("f")), num(1))),
        (
            "`a${b}c`",
            node(
                "TemplateLiteral",
                quasis=[
                    node(
                        "TemplateElement", value={"cooked": "a", "raw": "a"}, tail=False
                    ),
                    node(
                        "TemplateElement", value={"cooked": "c", "raw": "c"}, tail=True
                    ),
                ],
                expressions=[B],
            ),
        ),
        (
            "a`\\01`",
            node(
                "TaggedTemplateExpression",
                tag=A,
                quasi=node(
                    "TemplateLiteral",
                    quasis=[
                        node(
                            "TemplateElement",
                            value={"cooked": None, "raw": "\\01"},
                            tail=True,
                        )
                    ],
                    expressions=[],
                ),
            ),
        ),
        (
            "import(a, {b})",
            node(
                "ImportExpression",
                source=A,
                options=node(
                    "ObjectExpression", properties=[prop(B, B, shorthand=True)]
                ),
            ),
        ),
        ("import(a,)", node("ImportExpression", source=A, options=None)),
    ],
)
def test_expressions(source, expected):
    if expected is None:
        assert tree(source) == [expr(ident("async")), expr(arrow([X], X))]
        return
    assert tree(source) == [expr(expected)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (";", [node("EmptyStatement")]),
        ("{a}", [block(expr(A))]),
        ("debugger", [node("DebuggerStatement")]),
        ("var a, b = c", [declare("var", (A, None), (B, C))]),
        ("let [a] = b", [declare("let", (node("ArrayPattern", elements=[A]), B))]),
        (
            "const {a, ...b} = c",
            [
                declare(
                    "const",
                    (node("ObjectPattern", properties=[prop(A, A, shorthand=True), node("RestElement", argument=B)]), C),
                )
            ],
        ),
        ("let\nx", [declare("let", (X, None))]),
        ("let\nif (a) ;", [expr(ident("let")), node("IfStatement", test=A, consequent=node("EmptyStatement"), alternate=None)]),
        ("let = 1", [expr(assign(ident("let"), num(1)))]),
        ("if (a) b; else if (c) d; else x", [
            node("IfStatement", test=A, consequent=expr(B), alternate=node("IfStatement", test=C, consequent=expr(D), alternate=expr(X))),
        ]),
        ("while (a) b", [node("WhileStatement", test=A, body=expr(B))]),
        ("do a; while (b) c", [node("DoWhileStatement", body=expr(A), test=B), expr(C)]),
        ("for (;;) ;", [node("ForStatement", init=None, test=None, update=None, body=node("EmptyStatement"))]),
        ("for (var a = 0; b; c) ;", [node("ForStatement", init=declare("var", (A, num(0))), test=B, update=C, body=node("EmptyStatement"))]),
        ("for (a in b) ;", [node("ForInStatement", left=A, right=B, body=node("EmptyStatement"))]),
        ("for (const a of b) ;", [node("ForOfStatement", left=declare("const", (A, None)), right=B, body=node("EmptyStatement"), **{"await": False})]),
        ("for ([a.b] of c) ;", [node("ForOfStatement", left=node("ArrayPattern", elements=[member(A, B)]), right=C, body=node("EmptyStatement"), **{"await": False})]),
        ("for (var x = 1 in a) ;", [node("ForInStatement", left=declare("var", (X, num(1))), right=A, body=node("EmptyStatement"))]),
        ("for (let in a) ;", [node("ForInStatement", left=ident("let"), right=A, body=node("EmptyStatement"))]),
        ("for (async.x of a) ;", [node("ForOfStatement", left=member(ident("async"), X), right=A, body=node("EmptyStatement"), **{"await": False})]),
        ("a: for (;;) continue a", [node("LabeledStatement", label=A, body=node("ForStatement", init=None, test=None, update=None, body=node("ContinueStatement", label=A)))]),
        ("a: b: break a", [node("LabeledStatement", label=A, body=node("LabeledStatement", label=B, body=node("BreakStatement", label=A)))]),
        ("while (a) break", [node("WhileStatement", test=A, body=node("BreakStatement", label=None))]),
        ("switch (a) { case b: c; default: }", [node("SwitchStatement", discriminant=A, cases=[node("SwitchCase", test=B, consequent=[expr(C)]), node("SwitchCase", test=None, consequent=[])])]),
        ("throw a", [node("ThrowStatement", argument=A)]),
        ("try {} catch {} finally {}", [node("TryStatement", block=block(), handler=node("CatchClause", param=None, body=block()), finalizer=block())]),
        ("try {} catch ({a}) {}", [node("TryStatement", block=block(), handler=node("CatchClause", param=node("ObjectPattern", properties=[prop(A, A, shorthand=True)]), body=block()), finalizer=None)]),
        ("with (a) b", [node("WithStatement", object=A, body=expr(B))]),
        ("function f(a) { return a }", [func("FunctionDeclaration", "f", [A], [node("ReturnStatement", argument=A)])]),
        ("async function* f() { await a; yield* b }", [func("FunctionDeclaration", "f", [], [expr(node("AwaitExpression", argument=A)), expr(node("YieldExpression", argument=B, delegate=True))], generator=True, is_async=True)]),
        ("function* f() { yield\na }", [func("FunctionDeclaration", "f", [], [expr(node("YieldExpression", argument=None, delegate=False)), expr(A)], generator=True)]),
        ("function f() { return\na }", [func("FunctionDeclaration", "f", [], [node("ReturnStatement", argument=None), expr(A)])]),
        ("if (a) function f() {}", [node("IfStatement", test=A, consequent=func("FunctionDeclaration", "f"), alternate=None)]),
        ("a: function f() {}", [node("LabeledStatement", label=A, body=func("FunctionDeclaration", "f"))]),
    ],
)  # fmt: skip
def test_statements(source, expected):
    assert tree(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Automatic semicolon insertion and restricted productions.
        ("a\nb", [expr(A), expr(B)]),
        ("a\n++b", [expr(A), expr(node("UpdateExpression", operator="++", prefix=True, argument=B))]),
        ("a\n(b)", [expr(call(A, B))]),
        ("a\n[b]", [expr(member(A, B, computed=True))]),
        ("{a\n}", [block(expr(A))]),
        ("a /* \n */ b", [expr(A), expr(B)]),
        ("x = a\n/b/g", [expr(assign(X, binary("/", binary("/", A, B), ident("g"))))]),
        ("do ; while (a) b", [node("DoWhileStatement", body=node("EmptyStatement"), test=A), expr(B)]),
    ],
)  # fmt: skip
def test_semicolon_insertion(source, expected):
    assert tree(source) == expected


def test_directives():
    body = tree("'use\\u0020strict'; 'b'; c; 'd'")
    assert [statement.get("directive") for statement in body] == [
        "use\\u0020strict",
        "b",
        None,
        None,
    ]
    # Parentheses make it no directive; an escaped one is not "use strict".
    assert "directive" not in tree("('use strict'); with (a) ;")[0]
    assert tree("'use\\x20strict'; with (a) ;")


def test_classes():
    source = """class A extends B {
      static x = 1; #y; [z]() {}
      static { a }
      get #p() {} set #p(v) {}
      constructor() { super() }
      static async *m() { #y in this }
    }"""
    (declaration,) = parse_script(source).body
    assert isinstance(declaration, nodes.ClassDeclaration)
    members = declaration.body.body
    assert [m.type for m in members] == [
        "PropertyDefinition",
        "PropertyDefinition",
        "MethodDefinition",
        "StaticBlock",
        "MethodDefinition",
        "MethodDefinition",
        "MethodDefinition",
        "MethodDefinition",
    ]
    assert [m.kind for m in members if m.type == "MethodDefinition"] == [
        "method",
        "get",
        "set",
        "constructor",
        "method",
    ]
    assert members[0].to_dict(positions=False) == node(
        "PropertyDefinition",
        key=X,
        value=num(1),
        computed=False,
        static=True,
    )
    assert members[1].key.type == "PrivateIdentifier"
    assert members[1].value is None
    assert members[2].computed
    last = members[-1].value
    assert last.generator
    assert getattr(last, "async")
    test = last.body.body[0].expression
    assert (test.operator, test.left.type, test.left.name) == (
        "in",
        "PrivateIdentifier",
        "y",
    )


@pytest.mark.parametrize(
    "source",
    [
        "class A { 'constructor'() {} static constructor() {} }",
        "class A { static; static = 1; async; get; set = 2; static\nfoo }",
        "class A { get\nb() {} async\nc() {} *d() {} static *[e]() {} }",
        "class A { a\n*b() {} }",
        "var async, await, yield, let, static, of, get, set, as, from, meta",
        "async\nfunction f() {}",
        "function f() { new.target; () => new.target }",
        "class A extends B { constructor() { super(); () => super.x } }",
        "({ m() { super.x(); super['y'] } })",
        "var yield = 1; function g() { yield }",
        "function* g(of) { yield of; yield of(1) }",
        "async function f() { for await (const a of b) ; }",
        "async function f() { for await (async of b) ; }",
        "for (let of of a) ;",
        "for (async of => {};;) ;",
        "if (a) let\nx = 1",
        "a = b ? c : d = e",
        "({ __proto__: a, __proto__: b } = x)",
        "({ __proto__, __proto__() {}, ['__proto__']: 1 })",
        "[{a = 1}] = x",
        "({a = 1}, b) => 1",
        "async({a = 1}) => 1",
        "x = {a: 1} / 2; /re/.test(x)",
        "x = a ** -b; y = (-a) ** b; z = ++a ** b",
        "if (a) /re/.exec(b)",
        "`${a}` + `${`${b}`}`",
        "a\n`b`",
        "x = <!-- a\n1",
        "--> a comment\nx",
        "function f(a, a) {}",
        "function f() { var a; var a; function g() {} function g() {} }",
        "var f; function f() {}",
        "{ function f() {} function f() {} }",
        "switch (a) { case 1: function f() {} default: function f() {} }",
        "try {} catch (e) { var e; for (var e of a) ; }",
        "a: { break a }",
        "class A { x = () => { arguments: 1 } }",
        "class A { get\n*a() {} set\n*b() {} }",
        "(a = (await) => 1) => 1",
        "a: b: while (1) continue a",
        "'\\1'; var a = 010, b = 08",
    ],
)
def test_valid_scripts(source):
    parse_script(source)


@pytest.mark.parametrize(
    "source",
    [
        "(a) => { let a }",
        "a ?? b || c",
        "a || b ?? c",
        "a && b ?? c",
        "a ?? b && c",
        "-a ** b",
        "typeof a ** b",
        "async function f() { await a ** 2 }",
        "new a?.b",
        "a?.b`x`",
        "a?.`x`",
        "a?.b = 1",
        "({a = 1})",
        "({a = 1}.x)",
        "[{a = 1}]",
        "f({a = 1})",
        "({__proto__: 1, __proto__: 2})",
        "({a}) = 1",
        "((a)) => 1",
        "(a, b,)",
        "()",
        "(...a)",
        "a + () => 1",
        "!x => 1",
        "() => {}()",
        "x => {} ? 1 : 2",
        "a\n=> 1",
        "(a)\n=> 1",
        "async (a)\n=> 1",
        "async await => 1",
        "async (await) => 1",
        "async (a = (await) => 1) => 1",
        "async (a = await => 1) => 1",
        "--this",
        "f\\u{61}lse",
        "function* g() { (x = yield) => 1 }",
        "async function f() { (x = await 1) => 1 }",
        "for (async of a) ;",
        "for (let.a of b) ;",
        "for (let of x) ;",
        "for (var a = 1 of b) ;",
        "for (let a = 1 in b) ;",
        "for (var a, b in c) ;",
        "for await (a in b) ;",
        "for (a + 1 of b) ;",
        "return",
        "break",
        "continue",
        "a: continue a",
        "a: a: ;",
        "while (1) { break b }",
        "throw\na",
        "let a; let a",
        "let a; var a",
        "{ let a; { var a } }",
        "let a; function a() {}",
        "if (a) const b = 1",
        "if (a) class B {}",
        "if (a) let [b] = c",
        "while (a) function f() {}",
        "for (;;) a: function f() {}",
        "if (a) function* f() {}",
        "const a",
        "let [a]",
        "[...a, b] = c",
        "[...a,] = c",
        "[...a = 1] = c",
        "({...a, b} = c)",
        "({...[a]} = c)",
        "(a, ...b,) => 1",
        "1 = 2",
        "a++ = 1",
        "a + b = 1",
        "f() += 1; f() ||= 1",
        "[f()] = 1",
        "new.target",
        "super()",
        "super.x",
        "class A { constructor() { super() } }",
        "function f() { super.x }",
        "import.meta",
        "import a from 'b'",
        "export default 1",
        "{ import a from 'b' }",
        "class A { constructor() {} constructor() {} }",
        "class A { get constructor() {} }",
        "class A { *constructor() {} }",
        "class A { constructor = 1 }",
        "class A { #constructor }",
        "class A { static prototype() {} }",
        "class A { #a; #a }",
        "class A { get #a() {} static set #a(v) {} }",
        "class A { m() { this.#b } }",
        "this.#a",
        "class A { #a; m() { delete this.#a } }",
        "class A { x = arguments }",
        "class A { static { arguments } }",
        "class A { static { await } }",
        "class A { static { return } }",
        "function f(a) { 'use strict'; with (a) ; }",
        "function f(a = 1) { 'use strict' }",
        "function f(a, a) { 'use strict' }",
        "function f(a, a = 1) {}",
        "(a, a) => 1",
        "function eval() { 'use strict' }",
        "'use strict'; with (a) ;",
        "'use strict'; 010",
        "'use strict'; 08",
        "'use strict'; '\\1'",
        "'\\1'; 'use strict'",
        "function f() { '\\8'; 'use strict' }",
        "'use strict'; delete a",
        "'use strict'; var eval",
        "'use strict'; arguments = 1",
        "'use strict'; var package",
        "'use strict'; var yield",
        "function* g(yield) {}",
        "function* g() { var yield }",
        "function* g(a = yield) {}",
        "async function f(a = await 1) {}",
        "var \\u0069f",
        "a.b(\\u0074rue)",
        "l\\u0065t a",
        "class A { st\\u0061tic m() {} }",
        "({ g\\u0065t a() {} })",
        "`\\01`",
        "`a",
        "a b",
        "{",
        "}",
    ],
)
def test_invalid_scripts(source):
    with pytest.raises(JSSyntaxError):
        parse_script(source)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "import a from 'b'",
            node(
                "ImportDeclaration",
                specifiers=[node("ImportDefaultSpecifier", local=A)],
                source=string("b"),
                attributes=[],
            ),
        ),
        (
            "import a, * as b from 'c' with { type: 'json' }",
            node(
                "ImportDeclaration",
                specifiers=[
                    node("ImportDefaultSpecifier", local=A),
                    node("ImportNamespaceSpecifier", local=B),
                ],
                source=string("c"),
                attributes=[node("ImportAttribute", key=ident("type"), value=string("json"))],
            ),
        ),
        (
            "import {a, b as c, 'd e' as x, default as d} from 'f'",
            node(
                "ImportDeclaration",
                specifiers=[
                    node("ImportSpecifier", imported=A, local=A),
                    node("ImportSpecifier", imported=B, local=C),
                    node("ImportSpecifier", imported=string("d e"), local=X),
                    node("ImportSpecifier", imported=ident("default"), local=D),
                ],
                source=string("f"),
                attributes=[],
            ),
        ),
        (
            "import 'a'",
            node("ImportDeclaration", specifiers=[], source=string("a"), attributes=[]),
        ),
        (
            "export * from 'a'",
            node("ExportAllDeclaration", exported=None, source=string("a"), attributes=[]),
        ),
        (
            "export * as 'b c' from 'a'",
            node("ExportAllDeclaration", exported=string("b c"), source=string("a"), attributes=[]),
        ),
        (
            "export {a as 'b c', default as b} from 'd'",
            node(
                "ExportNamedDeclaration",
                declaration=None,
                specifiers=[
                    node("ExportSpecifier", local=A, exported=string("b c")),
                    node("ExportSpecifier", local=ident("default"), exported=B),
                ],
                source=string("d"),
                attributes=[],
            ),
        ),
        (
            "export const a = 1",
            node(
                "ExportNamedDeclaration",
                declaration=declare("const", (A, num(1))),
                specifiers=[],
                source=None,
                attributes=[],
            ),
        ),
        (
            "export default function () {}",
            node("ExportDefaultDeclaration", declaration=func("FunctionDeclaration")),
        ),
        (
            "export default async function f() {}",
            node("ExportDefaultDeclaration", declaration=func("FunctionDeclaration", "f", is_async=True)),
        ),
        (
            "export default class {}",
            node(
                "ExportDefaultDeclaration",
                declaration=node("ClassDeclaration", id=None, superClass=None, body=node("ClassBody", body=[])),
            ),
        ),
        ("export default 1 + 2", node("ExportDefaultDeclaration", declaration=binary("+", num(1), num(2)))),
        ("await 1", expr(node("AwaitExpression", argument=num(1)))),
        (
            "import.meta",
            expr(node("MetaProperty", meta=ident("import"), property=ident("meta"))),
        ),
        (
            "for await (a of b) ;",
            node("ForOfStatement", left=A, right=B, body=node("EmptyStatement"), **{"await": True}),
        ),
    ],
)  # fmt: skip
def test_modules(source, expected):
    assert tree(source, parse_module) == [expected]


@pytest.mark.parametrize(
    "source",
    [
        "export {a}; var a",
        "export {a as b, a as c}; function a() {}",
        "export default 1; export {x as y}; let x",
        "import a from 'b'; export {a}",
        "x = a <!-- y",
    ],
)
def test_valid_modules(source):
    parse_module(source)


@pytest.mark.parametrize(
    "source",
    [
        "with (a) ;",
        "var await",
        "function f() { await 1 }",
        "export {a}",
        "export {a, a}; var a",
        "export default 1; export default 2",
        "export const a = 1; export function a() {}",
        "export {'a'}",
        "export {if}",
        "import {'a'} from 'b'",
        "import {if} from 'b'",
        "import a from 'b'; let a",
        "import {eval} from 'b'",
        "export * as '\\ud800' from 'a'",
        "import a from 'b' with { type: 'json', type: 'x' }",
        "function f() {} function f() {}",
        "if (a) import a from 'b'",
        "if (a) export default 1",
        "-->",
    ],
)
def test_invalid_modules(source):
    with pytest.raises(JSSyntaxError):
        parse_module(source)


def test_positions():
    program = parse_script("x = (a +\r\n  b) * 2;")
    statement = program.body[0]
    product = statement.expression.right
    total = product.left
    assert (statement.start, statement.end) == (0, 19)
    assert (product.start, product.end) == (4, 18)
    assert (total.start, total.end) == (5, 13)
    assert total.loc.start == (1, 5)
    assert total.loc.end == (2, 3)
    assert total.to_dict()["loc"] == {
        "start": {"line": 1, "column": 5},
        "end": {"line": 2, "column": 3},
    }


@pytest.mark.parametrize(
    ("source", "span"),
    [
        ("f(a + (b))", (2, 9)),
        ("((a + (b)))", (2, 9)),
        ("a + (b) + c", (0, 11)),
        ("g([a * ((b))], 1)", (3, 12)),
    ],
)
def test_binary_ends_at_its_right_operand(source, span):
    found = [
        node_
        for node_ in _walk(parse_script(source).to_dict())
        if node_["type"] == "BinaryExpression"
    ]
    assert (found[0]["start"], found[0]["end"]) == span


def _walk(value):
    if isinstance(value, dict):
        if "type" in value:
            yield value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _walk(item)


def test_positions_of_parenthesized_operands():
    product = parse_script("((a)) * (b)").body[0].expression
    assert (product.start, product.end) == (0, 11)
    assert (product.left.start, product.left.end) == (2, 3)


def test_template_element_positions():
    quasis = parse_script("`a${b}cd`").body[0].expression.quasis
    assert [(q.start, q.end) for q in quasis] == [(1, 2), (6, 8)]


def test_to_dict_is_json_and_iterative():
    program = parse_script("x = " + "a + " * 20000 + "a; y." + "b." * 20000 + "c")
    result = program.to_dict()
    assert result["sourceType"] == "script"
    assert parse_module("0n").to_dict()["body"][0]["expression"]["bigint"] == "0"
    json.dumps(parse_script("a + 1").to_dict())


def test_error_position():
    with pytest.raises(JSSyntaxError) as info:
        parse_script("a;\n  )")
    assert (info.value.offset, info.value.line, info.value.column) == (5, 2, 2)


def test_validate_regexp():
    seen = []

    def validate(pattern, flags):
        seen.append((pattern, flags))
        if pattern == "bad":
            raise ValueError("nothing to repeat")

    parse_script("/a/g; /b/", validate_regexp=validate)
    assert seen == [("a", "g"), ("b", "")]
    with pytest.raises(JSSyntaxError, match="nothing to repeat"):
        parse_module("x = /bad/", validate_regexp=validate)


def test_strict_argument():
    parse_script("010")
    with pytest.raises(JSSyntaxError):
        parse_script("010", strict=True)


# Every way to nest, with ``n`` levels.
NESTINGS = {
    "parentheses": lambda n: "(" * n + "1" + ")" * n,
    "arrays": lambda n: "x=" + "[" * n + "]" * n,
    "objects": lambda n: "x=" + "{a:" * n + "1" + "}" * n,
    "blocks": lambda n: "{" * n + "}" * n,
    "functions": lambda n: "x=" + "function(){return " * n + "1" + "}" * n,
    "async functions": lambda n: "x=" + "async function(){return " * n + "1" + "}" * n,
    "methods": lambda n: "x=" + "{m(){return " * n + "1" + "}}" * n,
    "arrows": lambda n: "x=" + "()=>{" * n + "}" * n,
    "templates": lambda n: "`${" * n + "1" + "}`" * n,
    "classes": lambda n: "(class{m(){" * n + "}})" * n,
    "patterns": lambda n: "let " + "[" * n + "a" + "]" * n + "=1",
    "new": lambda n: "new " * n + "a",
    "if": lambda n: "if(a)" * n + ";",
    "extends": lambda n: "x=" + "class extends " * n + "a" + "{}" * n,
    "parameter defaults": lambda n: "x=" + "function(a=" * n + "1" + "){}" * n,
    "async parameter defaults": lambda n: (
        "x=" + "async function(a=" * n + "1" + "){}" * n
    ),
    "method defaults": lambda n: "x=" + "{m(a=" * n + "1" + "){}}" * n,
    "async arrows": lambda n: "x=" + "async x=>" * n + "1",
    "computed keys": lambda n: "x=" + "{[" * n + "1" + "]:1}" * n,
    "arrow parameters": lambda n: "x=" + "(a=" * n + "1" + ")=>1" * n,
}


def _deepest(make):
    low, high = 1, 4 * MAX_NESTING_DEPTH
    while low < high:
        middle = (low + high + 1) // 2
        try:
            parse_script(make(middle))
            low = middle
        except JSSyntaxError:
            high = middle - 1
    return low


@pytest.mark.parametrize("name", NESTINGS)
def test_depth_limit(name):
    make = NESTINGS[name]
    deepest = _deepest(make)
    assert deepest >= MAX_NESTING_DEPTH // 4
    parse_script(make(deepest))
    for levels in (deepest + 1, 10_000):
        with pytest.raises(JSSyntaxError, match="too deeply nested"):
            parse_script(make(levels))


@pytest.mark.parametrize(
    "source",
    [
        "a=" * 5000 + "1",
        "x?1:" * 5000 + "1",
        "if(a);else " * 5000 + ";",
        "!" * 5000 + "a",
        "a" + "**a" * 5000,
        "".join(f"l{i}:" for i in range(5000)) + ";",
    ],
    ids=["assign", "conditional", "else-if", "unary", "power", "labels"],
)
def test_long_chains_do_not_nest(source):
    parse_script(source)


@pytest.mark.skipif(not PYTHON311.exists(), reason="needs CPython 3.11")
def test_depth_limit_fits_python_311(tmp_path):
    # The deepest accepted input of every kind must not reach Python's default
    # recursion limit, with some frames of a caller already on the stack.
    script = tmp_path / "deep.py"
    source_root = Path(fastenough.__file__).resolve().parents[1]
    cases = {name: make(_deepest(make)) for name, make in NESTINGS.items()}
    script.write_text(
        "import json, sys\n"
        f"sys.path.insert(0, {str(source_root)!r})\n"
        "from fastenough.js.python.parser import parse_script\n"
        f"cases = json.loads({json.dumps(cases)!r})\n"
        "def call(depth, source):\n"
        "    if depth:\n"
        "        return call(depth - 1, source)\n"
        "    parse_script(source)\n"
        "for name, source in cases.items():\n"
        "    call(100, source)\n"
        "print(sys.getrecursionlimit())\n"
    )
    result = subprocess.run(
        [PYTHON311, str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == "1000"


def _is_module(path):
    if path.suffix != ".js":
        return path.suffix == ".mjs"
    for directory in path.parents:
        manifest = directory / "package.json"
        if manifest.is_file():
            return json.loads(manifest.read_text()).get("type") == "module"
    return False


# Files that are not what their package declares: ES modules in a CommonJS
# package, and a script that returns at its top level (Node wraps it).
NPM_EXCEPTIONS = {
    "node_modules/fastest-levenshtein/esm/mod.js": "module",
    "node_modules/tiny-relative-date/src/factory.js": "module",
    "node_modules/tiny-relative-date/src/index.js": "module",
    "node_modules/which/bin/which.js": "function body",
}


@pytest.mark.slow
@pytest.mark.skipif(not NPM.is_dir(), reason="needs npm's sources")
def test_npm_sources():
    files = sorted(
        p for p in NPM.rglob("*") if p.suffix in (".js", ".mjs", ".cjs") and p.is_file()
    )
    failures = []
    for path in files:
        source = to_code_units(path.read_bytes().decode("utf-8", "replace"))
        kind = NPM_EXCEPTIONS.get(path.relative_to(NPM).as_posix())
        try:
            if kind == "module" or (kind is None and _is_module(path)):
                parse_module(source)
            elif kind == "function body":
                body = source.partition("\n")[2]
                parse_script(f"(function () {{\n{body}\n}})")
            else:
                parse_script(source)
        except JSSyntaxError as error:
            failures.append(f"{path.relative_to(NPM)}: {error}")
    assert failures == []
    assert len(files) > 1000
    assert sys.getrecursionlimit() >= 1000
