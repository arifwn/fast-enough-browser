"""String objects (``sec-string-objects``), without the methods that
take a regular expression (``regexp.py`` installs those).

Strings are engine strings, so every index counts code units; surrogate pairs
are joined only where the specification works on code points. Every result
whose length a script controls is checked against ``MAX_STRING_LENGTH``
before it is built, and the work done in Python is charged to the budget.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Callable
from typing import Any

from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, numbers, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import PrimitiveObject, StringObject
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, MATCH, TO_STRING_TAG, Symbol

from ._install import constructor, method

#: The trimmed characters: ``WhiteSpace`` and ``LineTerminator``.
_SPACE = numbers.WHITESPACE
#: Code units of work that cost one step.
_UNITS_PER_STEP = 64


def _charge(units: int) -> None:
    current_agent().charge(units // _UNITS_PER_STEP)


def _this_string(this: Any) -> Any:
    """``RequireObjectCoercible`` and ``ToString`` of ``this``."""
    operations.require_object_coercible(this)
    return (yield conversions.to_string(this))


class _Builder:
    """Parts of a string, checked against the length limit as they come."""

    __slots__ = ("parts", "size")

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0

    def add(self, part: str) -> None:
        if part:
            self.size += len(part)
            check_string_length(self.size)
            self.parts.append(part)

    def result(self) -> str:
        return "".join(self.parts)


def _concat(*parts: str) -> str:
    check_string_length(sum(map(len, parts)))
    return "".join(parts)


# The constructor and its functions


def string_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string-constructor-string-value``."""
    text = ""
    if args:
        value = args[0]
        if new_target is Undefined and isinstance(value, Symbol):
            return value.descriptive_string()
        text = yield conversions.to_string(value)
    if new_target is Undefined:
        return text
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%String.prototype%"
    )
    return StringObject(prototype, text)


def from_char_code(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.fromcharcode``."""
    result = []
    for value in args:
        result.append(chr((yield conversions.to_uint16(value))))
    return "".join(result)


def from_code_point(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.fromcodepoint``."""
    result = _Builder()
    for value in args:
        number = yield conversions.to_number(value)
        if not number.is_integer() or not 0 <= number <= 0x10FFFF:
            raise throw_range_error("Invalid code point")
        result.add(to_code_units(chr(int(number))))
    return result.result()


def raw(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.raw``."""
    cooked = conversions.to_object(arg(args, 0))
    literals = conversions.to_object((yield operations.get(cooked, "raw")))
    count = yield operations.length_of_array_like(literals)
    result = _Builder()
    for index in range(count):
        literal = yield operations.get(literals, str(index))
        result.add((yield conversions.to_string(literal)))
        if index + 1 < count and index + 1 < len(args):
            result.add((yield conversions.to_string(args[index + 1])))
    return result.result()


# Positions


def _integer(value: Any) -> Any:
    return conversions.to_integer_or_infinity(value)


def _clamp(position: float, length: int) -> int:
    return int(max(0, min(position, length)))


def _relative(position: float, length: int) -> int:
    """A position counted from the end if negative, clamped to the string."""
    if position < 0:
        return int(max(length + position, 0))
    return int(min(position, length))


def at(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.at``."""
    text = yield _this_string(this)
    index = yield _integer(arg(args, 0))
    if index < 0:
        index += len(text)
    return text[int(index)] if 0 <= index < len(text) else Undefined


def char_at(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.charat``."""
    text = yield _this_string(this)
    position = yield _integer(arg(args, 0))
    return text[int(position)] if 0 <= position < len(text) else ""


def char_code_at(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.charcodeat``."""
    text = yield _this_string(this)
    position = yield _integer(arg(args, 0))
    if not 0 <= position < len(text):
        return numbers.NAN
    return float(ord(text[int(position)]))


def _code_point_at(text: str, position: int) -> tuple[int, int]:
    """``CodePointAt``: the code point and how many code units it takes."""
    first = ord(text[position])
    if 0xD800 <= first <= 0xDBFF and position + 1 < len(text):
        second = ord(text[position + 1])
        if 0xDC00 <= second <= 0xDFFF:
            return 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00), 2
    return first, 1


def code_point_at(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.codepointat``."""
    text = yield _this_string(this)
    position = yield _integer(arg(args, 0))
    if not 0 <= position < len(text):
        return Undefined
    return float(_code_point_at(text, int(position))[0])


def concat(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.concat``."""
    result = _Builder()
    result.add((yield _this_string(this)))
    for value in args:
        result.add((yield conversions.to_string(value)))
    return result.result()


def _is_regexp(value: Any) -> Any:
    """``IsRegExp`` (``sec-isregexp``)."""
    if not isinstance(value, JSObject):
        return False
    matcher = yield operations.get(value, MATCH)
    if matcher is not Undefined:
        return conversions.to_boolean(matcher)
    return value.builtin_tag == "RegExp"


def _search_string(value: Any) -> Any:
    """The argument of ``includes``, ``startsWith`` and ``endsWith``."""
    if (yield _is_regexp(value)):
        raise throw_type_error("First argument must not be a regular expression")
    return (yield conversions.to_string(value))


def ends_with(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.endswith``."""
    text = yield _this_string(this)
    search = yield _search_string(arg(args, 0))
    end = len(text)
    if arg(args, 1) is not Undefined:
        end = _clamp((yield _integer(args[1])), len(text))
    start = end - len(search)
    return start >= 0 and text.startswith(search, start)


def starts_with(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.startswith``."""
    text = yield _this_string(this)
    search = yield _search_string(arg(args, 0))
    start = _clamp((yield _integer(arg(args, 1))), len(text))
    return text.startswith(search, start)


def includes(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.includes``."""
    text = yield _this_string(this)
    search = yield _search_string(arg(args, 0))
    start = _clamp((yield _integer(arg(args, 1))), len(text))
    _charge(len(text) - start)
    return text.find(search, start) >= 0


def index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.indexof``."""
    text = yield _this_string(this)
    search = yield conversions.to_string(arg(args, 0))
    start = _clamp((yield _integer(arg(args, 1))), len(text))
    _charge(len(text) - start)
    return float(text.find(search, start))


def last_index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.lastindexof``."""
    text = yield _this_string(this)
    search = yield conversions.to_string(arg(args, 0))
    number = yield conversions.to_number(arg(args, 1))
    position = numbers.INF if math.isnan(number) else (yield _integer(number))
    last = len(text) - len(search)
    if last < 0:
        return -1.0
    start = _clamp(position, last)
    _charge(start + len(search))
    # ``rfind`` can take quadratic time; ``find`` of the reverses does not.
    found = text[: start + len(search)][::-1].find(search[::-1])
    return -1.0 if found < 0 else float(start - found)


def is_well_formed(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.iswellformed``."""
    text = yield _this_string(this)
    _charge(len(text))
    try:
        from_code_units(text).encode()
    except UnicodeEncodeError:  # a surrogate that had no partner
        return False
    return True


def to_well_formed(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.towellformed``."""
    text = yield _this_string(this)
    _charge(len(text))
    joined = from_code_units(text)
    encoded = joined.encode("utf-16-le", "surrogatepass")
    return to_code_units(encoded.decode("utf-16-le", "replace"))


def locale_compare(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.localecompare``: without ``Intl``, the order of
    the code points of the canonical decompositions, so that canonically
    equivalent strings are equal.
    """
    text = yield _this_string(this)
    other = yield conversions.to_string(arg(args, 0))
    _charge(len(text) + len(other))
    a = unicodedata.normalize("NFD", from_code_units(text))
    b = unicodedata.normalize("NFD", from_code_units(other))
    return float((a > b) - (a < b))


def normalize(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.normalize``, with ``unicodedata``'s Unicode."""
    text = yield _this_string(this)
    form = arg(args, 0)
    form = "NFC" if form is Undefined else (yield conversions.to_string(form))
    if form not in ("NFC", "NFD", "NFKC", "NFKD"):
        raise throw_range_error("The normalization form should be NFC, NFD, ...")
    _charge(len(text))
    result = to_code_units(unicodedata.normalize(form, from_code_units(text)))
    check_string_length(len(result))
    return result


def _pad(this: Any, args: list[Any], at_start: bool) -> Any:
    """``StringPaddingBuiltinsImpl``."""
    text = yield _this_string(this)
    length = yield conversions.to_length(arg(args, 0))
    if length <= len(text):
        return text
    filler = arg(args, 1)
    filler = " " if filler is Undefined else (yield conversions.to_string(filler))
    if not filler:
        return text
    check_string_length(length)
    _charge(length)
    needed = length - len(text)
    padding = (filler * (needed // len(filler) + 1))[:needed]
    return padding + text if at_start else text + padding


def pad_end(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.padend``."""
    return _pad(this, args, False)


def pad_start(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.padstart``."""
    return _pad(this, args, True)


def repeat(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.repeat``."""
    text = yield _this_string(this)
    count = yield _integer(arg(args, 0))
    if count < 0 or count == numbers.INF:
        raise throw_range_error("Invalid count value")
    if not text:
        return ""
    check_string_length(len(text) * int(count))
    _charge(len(text) * int(count))
    return text * int(count)


def slice_(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.slice``."""
    text = yield _this_string(this)
    start = _relative((yield _integer(arg(args, 0))), len(text))
    end = len(text)
    if arg(args, 1) is not Undefined:
        end = _relative((yield _integer(args[1])), len(text))
    return text[start:end]


def substring(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.substring``."""
    text = yield _this_string(this)
    start = _clamp((yield _integer(arg(args, 0))), len(text))
    end = len(text)
    if arg(args, 1) is not Undefined:
        end = _clamp((yield _integer(args[1])), len(text))
    return text[min(start, end) : max(start, end)]


def substr(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.substr`` (Annex B)."""
    text = yield _this_string(this)
    start = _relative((yield _integer(arg(args, 0))), len(text))
    length = len(text)
    if arg(args, 1) is not Undefined:
        length = _clamp((yield _integer(args[1])), len(text))
    return text[start : start + length]


def _change_case(this: Any, convert: Callable[[str], str]) -> Any:
    """Unicode's full default case conversion of the code points."""
    text = yield _this_string(this)
    _charge(len(text))
    result = to_code_units(convert(from_code_units(text)))
    check_string_length(len(result))
    return result


def to_lower_case(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.tolowercase``; also ``toLocaleLowerCase``."""
    return _change_case(this, str.lower)


def to_upper_case(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.touppercase``; also ``toLocaleUpperCase``."""
    return _change_case(this, str.upper)


def this_string_value(value: Any) -> str:
    """``ThisStringValue`` (``sec-thisstringvalue``)."""
    if type(value) is str:
        return value
    if isinstance(value, (StringObject, PrimitiveObject)):
        primitive = value.primitive
        if type(primitive) is str:
            return primitive
    raise throw_type_error("Not a string")


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.valueof`` and ``toString``."""
    return this_string_value(this)


def trim(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.trim``."""
    text = yield _this_string(this)
    _charge(len(text))
    return text.strip(_SPACE)


def trim_start(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.trimstart``."""
    text = yield _this_string(this)
    _charge(len(text))
    return text.lstrip(_SPACE)


def trim_end(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.trimend``."""
    text = yield _this_string(this)
    _charge(len(text))
    return text.rstrip(_SPACE)


def _create_html(tag: str, attribute: str) -> Callable[..., Any]:
    """An Annex B method that wraps the string in a tag (``sec-createhtml``)."""

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        text = yield _this_string(this)
        opening = f"<{tag}"
        if attribute:
            value = yield conversions.to_string(arg(args, 0))
            check_string_length(len(value) + 5 * value.count('"'))
            value = value.replace('"', "&quot;")
            opening = _concat(opening, f' {attribute}="', value, '"')
        return _concat(opening, ">", text, f"</{tag}>")

    return behaviour


# The iterator


class StringIterator(JSObject):
    """An iterator over the code points of a string."""

    __slots__ = ("position", "string")

    def __init__(self, prototype: Any, string: str) -> None:
        super().__init__(prototype)
        self.string: str | None = string
        self.position = 0


def iterator(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype-%symbol.iterator%``."""
    text = yield _this_string(this)
    prototype = current_realm().intrinsics["%StringIteratorPrototype%"]
    return StringIterator(prototype, text)


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%stringiteratorprototype%.next``."""
    if not isinstance(this, StringIterator):
        raise throw_type_error("Not a String Iterator")
    text = this.string
    if text is None or this.position >= len(text):
        this.string = None
        return (yield operations.create_iter_result_object(Undefined, True))
    position = this.position
    this.position = position + _code_point_at(text, position)[1]
    return (
        yield operations.create_iter_result_object(
            text[position : this.position], False
        )
    )


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%String.prototype%"]
    string = constructor(realm, "String", string_constructor, 1, prototype)
    method(realm, string, "fromCharCode", from_char_code, 1)
    method(realm, string, "fromCodePoint", from_code_point, 1)
    method(realm, string, "raw", raw, 1)
    for name, behaviour, length in (
        ("at", at, 1),
        ("charAt", char_at, 1),
        ("charCodeAt", char_code_at, 1),
        ("codePointAt", code_point_at, 1),
        ("concat", concat, 1),
        ("endsWith", ends_with, 1),
        ("includes", includes, 1),
        ("indexOf", index_of, 1),
        ("isWellFormed", is_well_formed, 0),
        ("lastIndexOf", last_index_of, 1),
        ("localeCompare", locale_compare, 1),
        ("normalize", normalize, 0),
        ("padEnd", pad_end, 1),
        ("padStart", pad_start, 1),
        ("repeat", repeat, 1),
        ("slice", slice_, 2),
        ("startsWith", starts_with, 1),
        ("substr", substr, 2),
        ("substring", substring, 2),
        ("toLocaleLowerCase", to_lower_case, 0),
        ("toLocaleUpperCase", to_upper_case, 0),
        ("toLowerCase", to_lower_case, 0),
        ("toString", value_of, 0),
        ("toUpperCase", to_upper_case, 0),
        ("toWellFormed", to_well_formed, 0),
        ("trim", trim, 0),
        ("valueOf", value_of, 0),
    ):
        method(realm, prototype, name, behaviour, length)
    # ``trimLeft`` and ``trimRight`` are the same function objects (Annex B).
    for name, alias, behaviour in (
        ("trimStart", "trimLeft", trim_start),
        ("trimEnd", "trimRight", trim_end),
    ):
        function = method(realm, prototype, name, behaviour, 0)
        prototype.define_hidden(alias, function)
    for name, tag, attribute in (
        ("anchor", "a", "name"),
        ("big", "big", ""),
        ("blink", "blink", ""),
        ("bold", "b", ""),
        ("fixed", "tt", ""),
        ("fontcolor", "font", "color"),
        ("fontsize", "font", "size"),
        ("italics", "i", ""),
        ("link", "a", "href"),
        ("small", "small", ""),
        ("strike", "strike", ""),
        ("sub", "sub", ""),
        ("sup", "sup", ""),
    ):
        method(
            realm, prototype, name, _create_html(tag, attribute), 1 if attribute else 0
        )
    method(realm, prototype, ITERATOR, iterator, 0)
    iterator_prototype = JSObject(realm.intrinsics["%IteratorPrototype%"])
    method(realm, iterator_prototype, "next", iterator_next, 0)
    iterator_prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "String Iterator", False, False, True
    )
    realm.intrinsics["%StringIteratorPrototype%"] = iterator_prototype
