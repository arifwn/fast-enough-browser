"""Process isolation and engine sandboxing (ADR 0021).

Importing ``fastenough.sandbox`` loads only the standard library and
:mod:`fastenough.utils`. :func:`prepare_engine` imports the engine modules
lazily inside the call so that the browser process never loads the engine.
"""

from __future__ import annotations

from ._client import CallError, EngineError, EngineProcess
from ._lock import LockReport, lock
from ._pages import SandboxPages
from ._prepare import prepare_engine

__all__ = [
    "CallError",
    "EngineError",
    "EngineProcess",
    "LockReport",
    "SandboxPages",
    "lock",
    "prepare_engine",
]
