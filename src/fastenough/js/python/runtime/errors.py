"""Native error objects (``sec-native-error-types-used-in-this-standard``).

``throw_type_error`` and the others return the exception, so that the caller
writes ``raise throw_type_error("...")``. Without ``realm`` they use the
current one.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.strings import to_code_units

from .completion import JSThrow
from .error_stack import define_stack, stack_property
from .objects import ErrorObject
from .surrounding import current_realm

__all__ = [
    "make_error",
    "throw_error",
    "throw_eval_error",
    "throw_range_error",
    "throw_reference_error",
    "throw_syntax_error",
    "throw_type_error",
    "throw_uri_error",
]


def make_error(name: str, message: str | None, realm: Any = None) -> ErrorObject:
    """A new native error object, ``name`` being ``"TypeError"`` and the like.

    ``message`` is an ordinary ``str``.
    """
    if realm is None:
        realm = current_realm()
    error = ErrorObject(realm.intrinsics[f"%{name}.prototype%"])
    if define_stack(error, realm) is not None:
        error.properties["stack"] = stack_property(realm)
    if message is not None:
        error.define_hidden("message", to_code_units(message))
    return error


def throw_error(name: str, message: str | None, realm: Any = None) -> JSThrow:
    return JSThrow(make_error(name, message, realm))


def throw_type_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("TypeError", message, realm)


def throw_range_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("RangeError", message, realm)


def throw_syntax_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("SyntaxError", message, realm)


def throw_reference_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("ReferenceError", message, realm)


def throw_eval_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("EvalError", message, realm)


def throw_uri_error(message: str, realm: Any = None) -> JSThrow:
    return throw_error("URIError", message, realm)
