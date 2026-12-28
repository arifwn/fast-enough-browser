"""The engine-agnostic JavaScript interface (ADR 0040). Provisional."""

from __future__ import annotations

from .engine import Agent, Engine, Realm, available_engines, get_engine
from .errors import (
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
from .hooks import HostHooks
from .limits import Limits
from .modules import Module, ModuleRequest, Script
from .values import BigInt, Null, Object, Symbol, Undefined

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
