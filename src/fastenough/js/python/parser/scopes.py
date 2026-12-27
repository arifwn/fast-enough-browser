"""Scopes and function contexts, the state behind the parser's early errors.

A :class:`Scope` records the names declared in a block or function for the
rules on lexically declared and var declared names; a :class:`Context` is the
state that changes at a function boundary (strictness, ``yield``, ``await``,
``super``, labels).
"""

from __future__ import annotations

__all__ = ["Context", "PrivateNames", "Scope"]


class Scope:
    """The declarations of one block, function, module or catch clause."""

    __slots__ = ("catch", "catch_simple", "is_var_scope", "lexical", "var_names")

    def __init__(self, *, is_var_scope: bool = False) -> None:
        # name -> "lexical", "function" (sloppy block function) or "param".
        self.lexical: dict[str, str] = {}
        self.var_names: set[str] = set()
        self.is_var_scope = is_var_scope
        self.catch: frozenset[str] = frozenset()
        self.catch_simple = True


class PrivateNames:
    """The private names of one class body."""

    __slots__ = ("declared", "used")

    def __init__(self) -> None:
        self.declared: dict[str, tuple[str, bool]] = {}  # kind, static
        self.used: list[tuple[str, int]] = []


class Context:
    """What the grammar parameters and early errors depend on in a function."""

    __slots__ = (
        "arguments_forbidden",
        "await_allowed",
        "generator",
        "in_function",
        "in_params",
        "is_async",
        "labels",
        "loops",
        "new_target",
        "static_block",
        "strict",
        "super_call",
        "super_property",
        "switches",
    )

    def __init__(
        self,
        *,
        strict: bool,
        in_function: bool = False,
        is_async: bool = False,
        generator: bool = False,
        await_allowed: bool = False,
        new_target: bool = False,
        super_property: bool = False,
        super_call: bool = False,
        arguments_forbidden: bool = False,
        static_block: bool = False,
    ) -> None:
        self.strict = strict
        self.in_function = in_function
        self.is_async = is_async
        self.generator = generator
        self.await_allowed = await_allowed
        self.new_target = new_target
        self.super_property = super_property
        self.super_call = super_call
        self.arguments_forbidden = arguments_forbidden
        self.static_block = static_block
        self.in_params = False
        # (name, labels a loop) for the labels around the current statement.
        self.labels: list[tuple[str, bool]] = []
        self.loops = 0
        self.switches = 0
