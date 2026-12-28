"""Running JavaScript (``docs/modules/js.md``, ADRs 0040 to 0042).

``js.api`` is the engine-agnostic interface, ``js.python`` the pure Python
reference engine and ``js.node`` the Node-compatible runtime. Importing this
package never imports ``js.node`` or a native engine.

The names of :mod:`fastenough.js.api` are exported here.
"""

from __future__ import annotations

from .api.engine import Agent, Engine, Realm, available_engines, get_engine
from .api.errors import (
    AggregateError,
    EvalError,
    RangeError,
    ReferenceError,
    StackFrame,
    SyntaxError,
    Terminated,
    ThrowError,
    ThrownError,
    TypeError,
    URIError,
)
from .api.hooks import HostHooks
from .api.limits import Limits
from .api.modules import Module, ModuleRequest, Script
from .api.values import BigInt, Null, Object, Symbol, Undefined

__all__ = [
    "Agent",
    "AggregateError",
    "BigInt",
    "Engine",
    "EvalError",
    "HostHooks",
    "Limits",
    "Module",
    "ModuleRequest",
    "Null",
    "Object",
    "RangeError",
    "Realm",
    "ReferenceError",
    "Script",
    "StackFrame",
    "Symbol",
    "SyntaxError",
    "Terminated",
    "ThrowError",
    "ThrownError",
    "TypeError",
    "URIError",
    "Undefined",
    "available_engines",
    "get_engine",
]
