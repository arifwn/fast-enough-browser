"""ESTree-shaped syntax tree nodes (https://github.com/estree/estree).

Every node type is a class with ``__slots__``. ``type`` is the ESTree name,
``start`` and ``end`` are code-unit offsets (without the parentheses around a
parenthesized expression, which ESTree does not show), and ``loc`` gives the
lines (from 1) and columns (from 0, in code units). :func:`to_dict` gives the
plain ESTree JSON form. Strings in nodes (names, literal values, raw text)
are engine strings (UTF-16 code units).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple

if TYPE_CHECKING:
    from fastenough.js.python.parser.errors import SourceLines

__all__ = [
    "ArrayExpression",
    "ArrayPattern",
    "ArrowFunctionExpression",
    "AssignmentExpression",
    "AssignmentPattern",
    "AwaitExpression",
    "BinaryExpression",
    "BlockStatement",
    "BreakStatement",
    "CallExpression",
    "CatchClause",
    "ChainExpression",
    "ClassBody",
    "ClassDeclaration",
    "ClassExpression",
    "ConditionalExpression",
    "ContinueStatement",
    "DebuggerStatement",
    "DoWhileStatement",
    "EmptyStatement",
    "ExportAllDeclaration",
    "ExportDefaultDeclaration",
    "ExportNamedDeclaration",
    "ExportSpecifier",
    "ExpressionStatement",
    "ForInStatement",
    "ForOfStatement",
    "ForStatement",
    "FunctionDeclaration",
    "FunctionExpression",
    "Identifier",
    "IfStatement",
    "ImportAttribute",
    "ImportDeclaration",
    "ImportDefaultSpecifier",
    "ImportExpression",
    "ImportNamespaceSpecifier",
    "ImportSpecifier",
    "LabeledStatement",
    "Literal",
    "LogicalExpression",
    "MemberExpression",
    "MetaProperty",
    "MethodDefinition",
    "NewExpression",
    "Node",
    "ObjectExpression",
    "ObjectPattern",
    "Position",
    "PrivateIdentifier",
    "Program",
    "Property",
    "PropertyDefinition",
    "RestElement",
    "ReturnStatement",
    "SequenceExpression",
    "SourceLocation",
    "SpreadElement",
    "StaticBlock",
    "Super",
    "SwitchCase",
    "SwitchStatement",
    "TaggedTemplateExpression",
    "TemplateElement",
    "TemplateLiteral",
    "ThisExpression",
    "ThrowStatement",
    "TryStatement",
    "UnaryExpression",
    "UpdateExpression",
    "VariableDeclaration",
    "VariableDeclarator",
    "WhileStatement",
    "WithStatement",
    "YieldExpression",
    "to_dict",
]


class Position(NamedTuple):
    """A line (from 1) and a column (from 0, in code units)."""

    line: int
    column: int


class SourceLocation(NamedTuple):
    """ESTree's ``loc``."""

    start: Position
    end: Position


class Node:
    """A syntax tree node; subclasses list their ESTree fields in order."""

    # ``info`` caches the evaluator's static semantics (not part of ESTree).
    __slots__ = ("_lines", "end", "info", "parens", "start")

    type: ClassVar[str] = "Node"
    fields: ClassVar[tuple[str, ...]] = ()
    # Fields left out of the JSON form when they are None.
    optional_fields: ClassVar[frozenset[str]] = frozenset()

    start: int
    end: int
    parens: bool  # was written in parentheses (not part of ESTree)

    def __init__(self, start: int, end: int, lines: SourceLines, **fields: Any) -> None:
        self.start = start
        self.end = end
        self._lines = lines
        self.parens = False
        self.info = None
        for name, value in fields.items():
            setattr(self, name, value)

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        cls.type = cls.__name__

    @property
    def loc(self) -> SourceLocation:
        return SourceLocation(
            Position(*self._lines.position(self.start)),
            Position(*self._lines.position(self.end)),
        )

    def to_dict(self, *, positions: bool = True) -> dict[str, Any]:
        """The ESTree JSON form of this node; see :func:`to_dict`."""
        return to_dict(self, positions=positions)

    def __repr__(self) -> str:
        return f"<{self.type} {self.start}-{self.end}>"


def to_dict(node: Node, *, positions: bool = True) -> dict[str, Any]:
    """Return the plain ESTree JSON form of ``node``.

    ``positions=False`` leaves out ``start``, ``end`` and ``loc``. The walk
    uses its own stack, so long chains (``a + a + ...``) do not recurse.
    """
    result: dict[str, Any] = {}
    stack: list[tuple[Node, dict[str, Any]]] = [(node, result)]

    def convert(value: Any) -> Any:
        if isinstance(value, Node):
            target: dict[str, Any] = {}
            stack.append((value, target))
            return target
        if isinstance(value, list):
            return [convert(item) for item in value]
        return value

    while stack:
        current, target = stack.pop()
        target["type"] = current.type
        if positions:
            start, end = current.loc
            target["start"] = current.start
            target["end"] = current.end
            target["loc"] = {"start": start._asdict(), "end": end._asdict()}
        for name in current.fields:
            value = getattr(current, name)
            if value is None and name in current.optional_fields:
                continue
            target[name] = convert(value)
    return result


class Program(Node):
    __slots__ = ("body", "sourceType", "strict")
    fields = ("sourceType", "body")


class Identifier(Node):
    __slots__ = ("name",)
    fields = ("name",)


class PrivateIdentifier(Node):
    __slots__ = ("name",)
    fields = ("name",)


class Literal(Node):
    """``value`` is an engine string, a float, a bool, None or an int (BigInt).

    ``regex`` is ``{"pattern", "flags"}`` (with value None) and ``bigint``
    the decimal digits, for those literals only.
    """

    __slots__ = ("bigint", "raw", "regex", "value")
    fields = ("value", "raw", "regex", "bigint")
    optional_fields = frozenset({"regex", "bigint"})


class ExpressionStatement(Node):
    __slots__ = ("directive", "expression")
    fields = ("expression", "directive")
    optional_fields = frozenset({"directive"})


class BlockStatement(Node):
    __slots__ = ("body",)
    fields = ("body",)


class StaticBlock(Node):
    __slots__ = ("body",)
    fields = ("body",)


class EmptyStatement(Node):
    __slots__ = ()


class DebuggerStatement(Node):
    __slots__ = ()


class WithStatement(Node):
    __slots__ = ("body", "object")
    fields = ("object", "body")


class ReturnStatement(Node):
    __slots__ = ("argument",)
    fields = ("argument",)


class LabeledStatement(Node):
    __slots__ = ("body", "label")
    fields = ("label", "body")


class BreakStatement(Node):
    __slots__ = ("label",)
    fields = ("label",)


class ContinueStatement(Node):
    __slots__ = ("label",)
    fields = ("label",)


class IfStatement(Node):
    __slots__ = ("alternate", "consequent", "test")
    fields = ("test", "consequent", "alternate")


class SwitchStatement(Node):
    __slots__ = ("cases", "discriminant")
    fields = ("discriminant", "cases")


class SwitchCase(Node):
    __slots__ = ("consequent", "test")
    fields = ("test", "consequent")


class ThrowStatement(Node):
    __slots__ = ("argument",)
    fields = ("argument",)


class TryStatement(Node):
    __slots__ = ("block", "finalizer", "handler")
    fields = ("block", "handler", "finalizer")


class CatchClause(Node):
    __slots__ = ("body", "param")
    fields = ("param", "body")


class WhileStatement(Node):
    __slots__ = ("body", "test")
    fields = ("test", "body")


class DoWhileStatement(Node):
    __slots__ = ("body", "test")
    fields = ("body", "test")


class ForStatement(Node):
    __slots__ = ("body", "init", "test", "update")
    fields = ("init", "test", "update", "body")


class ForInStatement(Node):
    __slots__ = ("body", "left", "right")
    fields = ("left", "right", "body")


class ForOfStatement(Node):
    __slots__ = ("await", "body", "left", "right")
    fields = ("await", "left", "right", "body")


class FunctionDeclaration(Node):
    # ``strict`` and ``source_start`` (where its source text for
    # ``toString`` starts) are not part of ESTree.
    __slots__ = (
        "async",
        "body",
        "generator",
        "id",
        "params",
        "source_start",
        "strict",
    )
    fields = ("id", "params", "body", "generator", "async")


class VariableDeclaration(Node):
    __slots__ = ("declarations", "kind")
    fields = ("declarations", "kind")


class VariableDeclarator(Node):
    __slots__ = ("id", "init")
    fields = ("id", "init")


class Super(Node):
    __slots__ = ()


class ThisExpression(Node):
    __slots__ = ()


class ArrayExpression(Node):
    __slots__ = ("elements",)
    fields = ("elements",)


class ObjectExpression(Node):
    __slots__ = ("properties",)
    fields = ("properties",)


class Property(Node):
    __slots__ = ("computed", "key", "kind", "method", "shorthand", "value")
    fields = ("key", "value", "kind", "method", "shorthand", "computed")


class FunctionExpression(Node):
    __slots__ = (
        "async",
        "body",
        "generator",
        "id",
        "params",
        "source_start",
        "strict",
    )
    fields = ("id", "params", "body", "generator", "async")


class ArrowFunctionExpression(Node):
    __slots__ = (
        "async",
        "body",
        "expression",
        "generator",
        "id",
        "params",
        "source_start",
        "strict",
    )
    fields = ("id", "params", "body", "generator", "async", "expression")


class UnaryExpression(Node):
    __slots__ = ("argument", "operator", "prefix")
    fields = ("operator", "prefix", "argument")


class UpdateExpression(Node):
    __slots__ = ("argument", "operator", "prefix")
    fields = ("operator", "prefix", "argument")


class BinaryExpression(Node):
    __slots__ = ("left", "operator", "right")
    fields = ("operator", "left", "right")


class AssignmentExpression(Node):
    __slots__ = ("left", "operator", "right")
    fields = ("operator", "left", "right")


class LogicalExpression(Node):
    __slots__ = ("left", "operator", "right")
    fields = ("operator", "left", "right")


class MemberExpression(Node):
    __slots__ = ("computed", "object", "optional", "property")
    fields = ("object", "property", "computed", "optional")


class ConditionalExpression(Node):
    __slots__ = ("alternate", "consequent", "test")
    fields = ("test", "consequent", "alternate")


class CallExpression(Node):
    __slots__ = ("arguments", "callee", "optional")
    fields = ("callee", "arguments", "optional")


class NewExpression(Node):
    __slots__ = ("arguments", "callee")
    fields = ("callee", "arguments")


class SequenceExpression(Node):
    __slots__ = ("expressions",)
    fields = ("expressions",)


class YieldExpression(Node):
    __slots__ = ("argument", "delegate")
    fields = ("argument", "delegate")


class AwaitExpression(Node):
    __slots__ = ("argument",)
    fields = ("argument",)


class TemplateElement(Node):
    """``value`` is ``{"cooked", "raw"}``; cooked is None for a bad escape."""

    __slots__ = ("tail", "value")
    fields = ("value", "tail")


class TemplateLiteral(Node):
    __slots__ = ("expressions", "quasis")
    fields = ("quasis", "expressions")


class TaggedTemplateExpression(Node):
    __slots__ = ("quasi", "tag")
    fields = ("tag", "quasi")


class SpreadElement(Node):
    __slots__ = ("argument", "comma")  # comma: a ',' followed it (not ESTree)
    fields = ("argument",)


class ObjectPattern(Node):
    __slots__ = ("properties",)
    fields = ("properties",)


class ArrayPattern(Node):
    __slots__ = ("elements",)
    fields = ("elements",)


class RestElement(Node):
    __slots__ = ("argument",)
    fields = ("argument",)


class AssignmentPattern(Node):
    __slots__ = ("left", "right")
    fields = ("left", "right")


class MetaProperty(Node):
    __slots__ = ("meta", "property")
    fields = ("meta", "property")


class ChainExpression(Node):
    __slots__ = ("expression",)
    fields = ("expression",)


class ImportExpression(Node):
    __slots__ = ("options", "source")
    fields = ("source", "options")


class ClassDeclaration(Node):
    __slots__ = ("body", "id", "superClass")
    fields = ("id", "superClass", "body")


class ClassExpression(Node):
    __slots__ = ("body", "id", "superClass")
    fields = ("id", "superClass", "body")


class ClassBody(Node):
    __slots__ = ("body",)
    fields = ("body",)


class MethodDefinition(Node):
    __slots__ = ("computed", "key", "kind", "static", "value")
    fields = ("key", "value", "kind", "computed", "static")


class PropertyDefinition(Node):
    __slots__ = ("computed", "key", "static", "value")
    fields = ("key", "value", "computed", "static")


class ImportDeclaration(Node):
    __slots__ = ("attributes", "source", "specifiers")
    fields = ("specifiers", "source", "attributes")


class ImportSpecifier(Node):
    __slots__ = ("imported", "local")
    fields = ("imported", "local")


class ImportDefaultSpecifier(Node):
    __slots__ = ("local",)
    fields = ("local",)


class ImportNamespaceSpecifier(Node):
    __slots__ = ("local",)
    fields = ("local",)


class ImportAttribute(Node):
    __slots__ = ("key", "value")
    fields = ("key", "value")


class ExportNamedDeclaration(Node):
    __slots__ = ("attributes", "declaration", "source", "specifiers")
    fields = ("declaration", "specifiers", "source", "attributes")


class ExportSpecifier(Node):
    __slots__ = ("exported", "local")
    fields = ("local", "exported")


class ExportDefaultDeclaration(Node):
    __slots__ = ("declaration",)
    fields = ("declaration",)


class ExportAllDeclaration(Node):
    __slots__ = ("attributes", "exported", "source")
    fields = ("exported", "source", "attributes")
