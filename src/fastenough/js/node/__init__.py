"""``fastenough.js.node``: a Node-compatible runtime (ADR 0042).

It runs on any engine of ``js.api`` and imports only ``utils``, ``js.api``
and ``net``. Only ``js/__main__.py`` imports it, and the engine process of
a tab never loads it. See ``runtime.py`` for how built-ins and bindings are
laid out.
"""

from __future__ import annotations

from .runtime import NODE_VERSION, ProcessExit, Runtime

__all__ = ["NODE_VERSION", "ProcessExit", "Runtime"]
