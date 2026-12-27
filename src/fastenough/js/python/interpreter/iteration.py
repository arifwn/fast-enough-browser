"""``for-in``, ``for-of``, spread and template literals."""

from __future__ import annotations

from typing import Any


def for_in_of(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    raise NotImplementedError("for-in and for-of")


def spread_into_array(node: Any, array: Any, index: int, cx: Any) -> Any:
    raise NotImplementedError("spread")


def spread_into_list(node: Any, values: list[Any], cx: Any) -> Any:
    raise NotImplementedError("spread")


def spread_into_object(node: Any, obj: Any, cx: Any) -> Any:
    raise NotImplementedError("spread")


def template_literal(node: Any, cx: Any) -> Any:
    raise NotImplementedError("templates")


def tagged_template(node: Any, cx: Any) -> Any:
    raise NotImplementedError("templates")
