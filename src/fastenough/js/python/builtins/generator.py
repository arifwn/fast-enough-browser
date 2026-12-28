"""``GeneratorFunction`` and ``%GeneratorPrototype%``
(``sec-generatorfunction-objects``, ``sec-generator-objects``).
"""

from __future__ import annotations

from typing import Any

from fastenough.js.python.interpreter.generators import (
    generator_resume,
    generator_resume_abrupt,
)
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from ._install import method
from .function import generator_function_constructor


def generator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-generator.prototype.next``."""
    return generator_resume(this, arg(args, 0))


def generator_return(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-generator.prototype.return``."""
    return generator_resume_abrupt(this, GeneratorReturn(arg(args, 0)))


def generator_throw(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-generator.prototype.throw``."""
    return generator_resume_abrupt(this, JSThrow(arg(args, 0)))


def _tag(value: str) -> PropertyDescriptor:
    return PropertyDescriptor(value, False, False, True)


def install(realm: Any) -> None:
    """``%GeneratorFunction%``, ``%GeneratorFunction.prototype%`` and
    ``%GeneratorPrototype%``; none of them is a global.
    """
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%IteratorPrototype%"])
    function_prototype = JSObject(intrinsics["%Function.prototype%"])
    function = create_builtin_function(
        generator_function_constructor,
        1,
        "GeneratorFunction",
        realm=realm,
        prototype=intrinsics["%Function%"],
        constructor=True,
    )
    function.properties["prototype"] = PropertyDescriptor(
        function_prototype, False, False, False
    )
    function_prototype.properties["constructor"] = PropertyDescriptor(
        function, False, False, True
    )
    function_prototype.properties["prototype"] = PropertyDescriptor(
        prototype, False, False, True
    )
    function_prototype.properties[TO_STRING_TAG] = _tag("GeneratorFunction")
    prototype.properties["constructor"] = PropertyDescriptor(
        function_prototype, False, False, True
    )
    method(realm, prototype, "next", generator_next, 1)
    method(realm, prototype, "return", generator_return, 1)
    method(realm, prototype, "throw", generator_throw, 1)
    prototype.properties[TO_STRING_TAG] = _tag("Generator")
    intrinsics["%GeneratorFunction%"] = function
    intrinsics["%GeneratorFunction.prototype%"] = function_prototype
    intrinsics["%GeneratorPrototype%"] = prototype
