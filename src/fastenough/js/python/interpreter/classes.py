"""Classes and ``super``."""

from __future__ import annotations

from typing import Any

from fastenough.js.python.parser import nodes

from .core import EVAL
from .expressions import NAMED


def class_declaration(node: Any, cx: Any) -> Any:
    raise NotImplementedError("classes")


def _named_class(node: Any, name: Any, cx: Any) -> Any:
    raise NotImplementedError("classes")


def _class_expression(node: Any, cx: Any) -> Any:
    raise NotImplementedError("classes")


NAMED[nodes.ClassExpression] = _named_class
EVAL[nodes.ClassExpression] = _class_expression


def super_call(node: Any, cx: Any) -> Any:
    raise NotImplementedError("classes")
