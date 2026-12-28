"""Dynamic ``import()`` (``sec-import-calls``, ``ContinueDynamicImport``).

Owned by the js-import step of JS round 3's second wave.
"""

from __future__ import annotations

from typing import Any

__all__ = ["import_call"]


def import_call(node: Any, cx: Any) -> Any:
    """The evaluator of ``ImportExpression`` (``sec-import-call-runtime-semantics-evaluation``)."""
    raise NotImplementedError("modules")
