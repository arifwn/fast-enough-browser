"""The ``JSON`` object (``sec-json-object``).

Neither ``parse`` nor ``stringify`` recurses on the Python stack: the parser
keeps a stack of its own and the serializer and the reviver recurse through the
driver. Serializing or reviving deeper than ``MAX_DEPTH`` is a ``RangeError``,
which a script can only reach with objects that make new ones for ever (or
data deeper than that). ``rawJSON``, ``isRawJSON`` and the reviver's third
argument are later than ES2025.
"""

from __future__ import annotations

import math
import re
from typing import Any

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime import comparison, conversions, numbers, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import (
    throw_range_error,
    throw_syntax_error,
    throw_type_error,
)
from fastenough.js.python.runtime.exotics import PrimitiveObject, StringObject
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import TO_STRING_TAG, Symbol

from ._install import method

#: The deepest value ``stringify`` and a reviver walk.
MAX_DEPTH = 200_000

_CHUNK = 1 << 16
_SPACE = re.compile(r"[\t\n\r ]*")
_PLAIN = re.compile(r'[^"\\\x00-\x1f]*')
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_LITERALS = (("true", True), ("false", False), ("null", Null))


# Parsing


class _Parser:
    """``ParseJSON`` (``sec-ParseJSON``) on an engine string: JSON's own
    grammar, making the values as it goes.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.position = 0
        self.charged = 0  # the position up to which the budget was charged
        self.agent = current_agent()

    def charge(self) -> None:
        done = self.position - self.charged
        if done >= 1024:
            self.agent.charge(done >> 4)
            self.charged = self.position

    def error(self) -> Exception:
        if self.position >= len(self.text):
            return throw_syntax_error("Unexpected end of JSON input")
        char = self.text[self.position]
        return throw_syntax_error(
            f"Unexpected token in JSON at position {self.position}"
            if not (char.isascii() and char.isprintable())
            else f"Unexpected token {char!r} in JSON at position {self.position}"
        )

    def peek(self) -> str:
        """The next character after white space, or ``""``."""
        self.position = _SPACE.match(self.text, self.position).end()
        return self.text[self.position : self.position + 1]

    def string(self) -> str:
        """A string, the current character being its opening quote."""
        text = self.text
        self.position += 1
        parts: list[str] = []
        while True:
            end = _PLAIN.match(text, self.position).end()
            parts.append(text[self.position : end])
            self.position = end
            char = text[end : end + 1]
            if char == '"':
                self.position += 1
                self.charge()
                return "".join(parts)
            if char != "\\":
                raise self.error()
            escape = text[end + 1 : end + 2]
            if escape == "u" and (digits := _HEX4.match(text, end + 2)):
                parts.append(chr(int(digits.group(), 16)))
                self.position = end + 6
            elif escape in _ESCAPES:
                parts.append(_ESCAPES[escape])
                self.position = end + 2
            else:
                self.position = end + 1
                raise self.error()
            self.charge()

    def key(self) -> str:
        """A member name and its colon."""
        if self.peek() != '"':
            raise self.error()
        key = self.string()
        if self.peek() != ":":
            raise self.error()
        self.position += 1
        return key

    def scalar(self, char: str) -> Any:
        if char == '"':
            return self.string()
        match = _NUMBER.match(self.text, self.position)
        if match:
            self.position = match.end()
            return numbers.string_to_number(match.group())
        for word, value in _LITERALS:
            if self.text.startswith(word, self.position):
                self.position += len(word)
                return value
        raise self.error()

    def parse(self) -> Any:
        intrinsics = current_realm().intrinsics
        object_prototype = intrinsics["%Object.prototype%"]
        # The open objects and arrays; an object with the name being read.
        stack: list[tuple[Any, str | None]] = []
        while True:
            self.charge()
            char = self.peek()
            if char == "{":
                self.position += 1
                obj = JSObject(object_prototype)
                if self.peek() != "}":
                    stack.append((obj, self.key()))
                    continue
                self.position += 1
                value: Any = obj
            elif char == "[":
                self.position += 1
                if self.peek() != "]":
                    stack.append(([], None))
                    continue
                self.position += 1
                value = operations.create_array_from_list([])
            else:
                value = self.scalar(char)
            while stack:
                container, key = stack[-1]
                if key is None:
                    container.append(value)
                else:
                    container.properties[key] = PropertyDescriptor(
                        value, True, True, True
                    )
                char = self.peek()
                if char == ",":
                    self.position += 1
                    if key is not None:
                        stack[-1] = (container, self.key())
                    break
                if char != ("]" if key is None else "}"):
                    raise self.error()
                self.position += 1
                stack.pop()
                value = container
                if key is None:
                    value = operations.create_array_from_list(container)
            else:
                if self.peek():
                    raise self.error()
                return value


def _internalize(holder: Any, name: str, reviver: Any, depth: int) -> Any:
    """``InternalizeJSONProperty`` (``sec-internalizejsonproperty``)."""
    value = yield operations.get(holder, name)
    if isinstance(value, JSObject):
        if depth >= MAX_DEPTH:
            raise throw_range_error("Maximum call stack size exceeded")
        if comparison.is_array(value):
            length = yield operations.length_of_array_like(value)
            keys: Any = map(str, range(length))
        else:
            keys = yield operations.enumerable_own_properties(value, "key")
        for key in keys:
            element = yield _internalize(value, key, reviver, depth + 1)
            if element is Undefined:
                yield value.delete(key)
            else:
                yield operations.create_data_property(value, key, element)
    return (yield operations.call(reviver, holder, [name, value]))


def parse(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-json.parse``."""
    text = yield conversions.to_string(arg(args, 0))
    result = _Parser(text).parse()
    reviver = arg(args, 1)
    if not comparison.is_callable(reviver):
        return result
    root = JSObject(current_realm().intrinsics["%Object.prototype%"])
    root.properties[""] = PropertyDescriptor(result, True, True, True)
    return (yield _internalize(root, "", reviver, 0))


# Serializing

_UNSAFE = re.compile(r'([\ud800-\udbff][\udc00-\udfff])|[\x00-\x1f"\\\ud800-\udfff]')
_SHORT = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\f": "\\f",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


def _escape(match: re.Match[str]) -> str:
    if match.group(1):
        return match.group(1)  # a surrogate pair stays
    char = match.group()
    return _SHORT.get(char) or f"\\u{ord(char):04x}"


def _omitted(value: Any) -> bool:
    """Whether ``SerializeJSONProperty`` would give ``undefined``."""
    return (
        value is Undefined or isinstance(value, Symbol) or comparison.is_callable(value)
    )


class _Serializer:
    """The JSON Serialization Record, writing into one list of parts so that
    deep values are not copied once per level.
    """

    def __init__(self, replacer: Any, keys: list[str] | None, gap: str) -> None:
        self.replacer = replacer
        self.keys = keys
        self.gap = gap
        self.parts: list[str] = []
        self.size = 0
        self.open: set[JSObject] = set()  # [[Stack]]
        self.agent = current_agent()

    def emit(self, part: str) -> None:
        self.size += len(part)
        check_string_length(self.size)
        self.parts.append(part)

    def newline(self, depth: int) -> None:
        check_string_length(self.size + 1 + len(self.gap) * depth)
        self.emit("\n" + self.gap * depth)

    def quote(self, text: str) -> None:
        """``QuoteJSONString`` (``sec-quotejsonstring``)."""
        self.emit('"')
        start = 0
        while start < len(text):
            end = start + _CHUNK
            if "\ud800" <= text[end - 1 : end] <= "\udbff":
                end += 1  # keep a surrogate pair in one piece
            if start:
                self.agent.charge(_CHUNK >> 6)
            self.emit(_UNSAFE.sub(_escape, text[start:end]))
            start = end
        self.emit('"')

    def prepare(self, holder: Any, key: str) -> Any:
        """The first steps of ``SerializeJSONProperty``
        (``sec-serializejsonproperty``): the value to write.
        """
        value = yield operations.get(holder, key)
        if isinstance(value, JSObject) or type(value) is BigInt:
            to_json = yield operations.get_v(value, "toJSON")
            if comparison.is_callable(to_json):
                value = yield operations.call(to_json, value, [key])
        if self.replacer is not None:
            value = yield operations.call(self.replacer, holder, [key, value])
        if isinstance(value, PrimitiveObject):
            primitive = value.primitive
            if type(primitive) is float:
                value = yield conversions.to_number(value)
            elif type(primitive) is bool or type(primitive) is BigInt:
                value = primitive
        elif isinstance(value, StringObject):
            value = yield conversions.to_string(value)
        return value

    def scalar(self, value: Any) -> None:
        if value is Null:
            self.emit("null")
        elif value is True:
            self.emit("true")
        elif value is False:
            self.emit("false")
        elif type(value) is str:
            self.quote(value)
        elif type(value) is float:
            finite = math.isfinite(value)
            self.emit(numbers.number_to_string(value) if finite else "null")
        else:
            raise throw_type_error("Do not know how to serialize a BigInt")

    def container(self, value: JSObject, depth: int) -> Any:
        """``SerializeJSONObject`` and ``SerializeJSONArray``."""
        if value in self.open:
            raise throw_type_error("Converting circular structure to JSON")
        if depth >= MAX_DEPTH:
            raise throw_range_error("Maximum call stack size exceeded")
        self.open.add(value)
        if comparison.is_array(value):
            length = yield operations.length_of_array_like(value)
            self.emit("[")
            for index in range(length):
                element = yield self.prepare(value, str(index))
                if index:
                    self.emit(",")
                if self.gap:
                    self.newline(depth + 1)
                if _omitted(element):
                    self.emit("null")
                elif isinstance(element, JSObject):
                    yield self.container(element, depth + 1)
                else:
                    self.scalar(element)
            if length and self.gap:
                self.newline(depth)
            self.emit("]")
        else:
            keys = self.keys
            if keys is None:
                keys = yield operations.enumerable_own_properties(value, "key")
            self.emit("{")
            empty = True
            for key in keys:
                element = yield self.prepare(value, key)
                if _omitted(element):
                    continue
                if not empty:
                    self.emit(",")
                empty = False
                if self.gap:
                    self.newline(depth + 1)
                self.quote(key)
                self.emit(": " if self.gap else ":")
                if isinstance(element, JSObject):
                    yield self.container(element, depth + 1)
                else:
                    self.scalar(element)
            if not empty and self.gap:
                self.newline(depth)
            self.emit("}")
        self.open.discard(value)


def _property_list(replacer: JSObject) -> Any:
    """The names an array given as ``replacer`` allows."""
    length = yield operations.length_of_array_like(replacer)
    found: dict[str, None] = {}
    for index in range(length):
        value = yield operations.get(replacer, str(index))
        item = None
        if type(value) is str:
            item = value
        elif type(value) is float:
            item = numbers.number_to_string(value)
        elif isinstance(value, (PrimitiveObject, StringObject)) and type(
            value.primitive
        ) in (str, float):
            item = yield conversions.to_string(value)
        if item is not None:
            found[item] = None
    return list(found)


def _gap(space: Any) -> Any:
    if isinstance(space, (PrimitiveObject, StringObject)):
        if type(space.primitive) is float:
            space = yield conversions.to_number(space)
        elif type(space.primitive) is str:
            space = yield conversions.to_string(space)
    if type(space) is float:
        width = yield conversions.to_integer_or_infinity(space)
        return " " * int(max(0, min(10, width)))
    return space[:10] if type(space) is str else ""


def stringify(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-json.stringify``."""
    value = arg(args, 0)
    replacer = arg(args, 1)
    function = None
    keys = None
    if comparison.is_callable(replacer):
        function = replacer
    elif comparison.is_array(replacer):
        keys = yield _property_list(replacer)
    gap = yield _gap(arg(args, 2))
    wrapper = JSObject(current_realm().intrinsics["%Object.prototype%"])
    wrapper.properties[""] = PropertyDescriptor(value, True, True, True)
    serializer = _Serializer(function, keys, gap)
    value = yield serializer.prepare(wrapper, "")
    if _omitted(value):
        return Undefined
    if isinstance(value, JSObject):
        yield serializer.container(value, 0)
    else:
        serializer.scalar(value)
    return "".join(serializer.parts)


def install(realm: Any) -> None:
    obj = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%JSON%"] = obj
    realm.global_object.define_hidden("JSON", obj)
    method(realm, obj, "parse", parse, 2)
    method(realm, obj, "stringify", stringify, 3)
    obj.properties[TO_STRING_TAG] = PropertyDescriptor("JSON", False, False, True)
