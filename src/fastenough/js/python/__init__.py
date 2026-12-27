"""The pure Python reference engine (ADR 0041)."""

from __future__ import annotations

from fastenough.js.api import Engine

__all__ = ["create_engine"]


def create_engine() -> Engine:
    """The reference engine; the target of its entry point."""
    from .engine import PythonEngine

    return PythonEngine()
