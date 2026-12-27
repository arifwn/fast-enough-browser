"""RegExp objects (``sec-regexp-regular-expression-objects``), and the
methods of ``String.prototype`` that take one (``match``, ``matchAll``,
``replace``, ``replaceAll``, ``search``, ``split``).

Matching is ``fastenough.js.python.regexp``'s; the running agent is its step
budget, so that a catastrophic pattern ends the script. ``lastIndex`` and the
result objects are this module's business.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python import regexp
from fastenough.js.python.regexp.matcher import is_pair_at
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import (
    throw_range_error,
    throw_syntax_error,
    throw_type_error,
)
from fastenough.js.python.runtime.functions import active_function, arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import (
    MATCH,
    MATCH_ALL,
    REPLACE,
    SEARCH,
    SPECIES,
    SPLIT,
    TO_STRING_TAG,
)

from ._install import constructor, getter, method

__all__ = ["RegExpObject", "advance_string_index", "is_regexp", "regexp_create"]

#: Compiled patterns by source and flags: a literal in a loop, and the copies
#: that ``split`` and ``matchAll`` make, compile once. ``Pattern`` holds no
#: state between calls, so sharing it between agents is safe.
_compile = lru_cache(maxsize=64)(regexp.compile_pattern)

#: Past this many template references or positions, look at the budget.
_CHARGE_EVERY = 1000


class RegExpObject(JSObject):
    """An object with ``[[RegExpMatcher]]``."""

    __slots__ = ("flags", "pattern", "source")
    builtin_tag = "RegExp"

    def __init__(self, prototype: Any) -> None:
        super().__init__(prototype)
        self.source = ""
        self.flags = ""
        self.pattern: regexp.Pattern | None = None
        self.properties["lastIndex"] = PropertyDescriptor(Undefined, True, False, False)


def is_regexp(value: Any) -> Any:
    """``IsRegExp`` (``sec-isregexp``)."""
    if not isinstance(value, JSObject):
        return False
    matcher = yield operations.get(value, MATCH)
    if matcher is not Undefined:
        return conversions.to_boolean(matcher)
    return isinstance(value, RegExpObject)


def advance_string_index(string: str, index: int, unicode: bool) -> int:
    """``AdvanceStringIndex`` (``sec-advancestringindex``)."""
    if unicode and index + 1 < len(string) and is_pair_at(string, index):
        return index + 2
    return index + 1


def _initialize(obj: RegExpObject, pattern: Any, flags: Any) -> Any:
    """``RegExpInitialize`` (``sec-regexpinitialize``)."""
    source = "" if pattern is Undefined else (yield conversions.to_string(pattern))
    text = "" if flags is Undefined else (yield conversions.to_string(flags))
    current_agent().charge(len(source) >> 6)
    try:
        compiled = _compile(source, text)
    except regexp.RegExpSyntaxError as error:
        raise throw_syntax_error(
            f"Invalid regular expression: {error.message}"
        ) from None
    obj.source, obj.flags, obj.pattern = source, text, compiled
    yield operations.set(obj, "lastIndex", 0.0)
    return obj


def _alloc(new_target: Any) -> Any:
    """``RegExpAlloc`` (``sec-regexpalloc``)."""
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%RegExp.prototype%"
    )
    return RegExpObject(prototype)


def regexp_create(pattern: Any, flags: Any) -> Any:
    """``RegExpCreate`` (``sec-regexpcreate``)."""
    obj = RegExpObject(current_realm().intrinsics["%RegExp.prototype%"])
    return (yield _initialize(obj, pattern, flags))


def regexp_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp-pattern-flags``."""
    pattern, flags = arg(args, 0), arg(args, 1)
    looks_like = yield is_regexp(pattern)
    if new_target is Undefined:
        new_target = active_function()
        if looks_like and flags is Undefined:
            other = yield operations.get(pattern, "constructor")
            if comparison.same_value(new_target, other):
                return pattern
    if isinstance(pattern, RegExpObject):
        source = pattern.source
        if flags is Undefined:
            flags = pattern.flags
    elif looks_like:
        source = yield operations.get(pattern, "source")
        if flags is Undefined:
            flags = yield operations.get(pattern, "flags")
    else:
        source = pattern
    obj = yield _alloc(new_target)
    return (yield _initialize(obj, source, flags))


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get RegExp [ %Symbol.species% ]``."""
    return this


# Matching


def _builtin_exec(obj: RegExpObject, string: str) -> Any:
    """``RegExpBuiltinExec`` (``sec-regexpbuiltinexec``). The search over the
    string is ``Pattern.exec``'s.
    """
    last_index = yield conversions.to_length((yield operations.get(obj, "lastIndex")))
    # Read after ``lastIndex``'s conversion, which may recompile the object.
    flags, pattern = obj.flags, obj.pattern
    assert pattern is not None
    global_, sticky = "g" in flags, "y" in flags
    if not global_ and not sticky:
        last_index = 0
    found = None
    if last_index <= len(string):
        found = pattern.exec(string, last_index, budget=current_agent())
    if found is None:
        if global_ or sticky:
            yield operations.set(obj, "lastIndex", 0.0)
        return Null
    if global_ or sticky:
        yield operations.set(obj, "lastIndex", float(found.end))
    return _match_array(string, pattern, found, "d" in flags)


def _match_array(
    string: str, pattern: regexp.Pattern, found: Any, has_indices: bool
) -> Any:
    """The result of ``RegExpBuiltinExec``, from its step 12 on."""
    realm = current_realm()
    captures = found.captures
    values: list[Any] = [
        Undefined if c is None else string[c[0] : c[1]] for c in captures
    ]
    array = operations.create_array_from_list(values, realm)
    named = {n: name for name, numbers in pattern.group_names for n in numbers}
    groups: Any = Undefined
    index_groups: Any = Undefined
    if named:
        groups = JSObject(Null)
        index_groups = JSObject(Null)
    pairs: list[Any] = []
    if has_indices:
        pairs = [
            Undefined
            if c is None
            else operations.create_array_from_list([float(c[0]), float(c[1])], realm)
            for c in captures
        ]
    matched: set[str] = set()
    for number in range(1, len(captures)):
        name = named.get(number)
        if name is None or name in matched:
            continue
        if captures[number] is not None:
            matched.add(name)
        groups.properties[name] = _data(values[number])
        if has_indices:
            index_groups.properties[name] = _data(pairs[number])
    array.properties["index"] = _data(float(found.start))
    array.properties["input"] = _data(string)
    array.properties["groups"] = _data(groups)
    if has_indices:
        indices = operations.create_array_from_list(pairs, realm)
        indices.properties["groups"] = _data(index_groups)
        array.properties["indices"] = _data(indices)
    return array


def _data(value: Any) -> PropertyDescriptor:
    return PropertyDescriptor(value, True, True, True)


def regexp_exec(obj: Any, string: str) -> Any:
    """``RegExpExec`` (``sec-regexpexec``)."""
    function = yield operations.get(obj, "exec")
    if comparison.is_callable(function):
        result = yield operations.call(function, obj, [string])
        if result is not Null and not isinstance(result, JSObject):
            raise throw_type_error("exec must return an object or null")
        return result
    if not isinstance(obj, RegExpObject):
        raise throw_type_error("Not a RegExp")
    return (yield _builtin_exec(obj, string))


def _object(value: Any) -> JSObject:
    if not isinstance(value, JSObject):
        raise throw_type_error("RegExp method called on a non-object")
    return value


def _regexp(value: Any) -> RegExpObject:
    if not isinstance(value, RegExpObject):
        raise throw_type_error("Not a RegExp")
    return value


def exec_method(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype.exec``."""
    obj = _regexp(this)
    string = yield conversions.to_string(arg(args, 0))
    return (yield _builtin_exec(obj, string))


def test(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype.test``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    return (yield regexp_exec(obj, string)) is not Null


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype.tostring``."""
    obj = _object(this)
    source = yield conversions.to_string((yield operations.get(obj, "source")))
    flags = yield conversions.to_string((yield operations.get(obj, "flags")))
    check_string_length(len(source) + len(flags) + 2)
    return f"/{source}/{flags}"


def compile_method(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype.compile`` (Annex B)."""
    obj = _regexp(this)
    pattern, flags = arg(args, 0), arg(args, 1)
    if isinstance(pattern, RegExpObject):
        if flags is not Undefined:
            raise throw_type_error("Cannot supply flags when compiling a RegExp")
        pattern, flags = pattern.source, pattern.flags
    return (yield _initialize(obj, pattern, flags))


# Accessors

#: The flag accessors, in the order ``flags`` reads them.
_FLAGS = (
    ("hasIndices", "d"),
    ("global", "g"),
    ("ignoreCase", "i"),
    ("multiline", "m"),
    ("dotAll", "s"),
    ("unicode", "u"),
    ("unicodeSets", "v"),
    ("sticky", "y"),
)


def _flag_getter(code: str) -> Any:
    def get(this: Any, args: list[Any], new_target: Any) -> Any:
        """``RegExpHasFlag`` (``sec-regexphasflag``)."""
        if isinstance(this, RegExpObject):
            return code in this.flags
        # The running realm is that of the getter.
        if this is current_realm().intrinsics["%RegExp.prototype%"]:
            return Undefined
        raise throw_type_error("Not a RegExp")

    return get


def flags_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-regexp.prototype.flags``."""
    obj = _object(this)
    found = []
    for name, code in _FLAGS:
        if conversions.to_boolean((yield operations.get(obj, name))):
            found.append(code)
    return "".join(found)


_LINE_TERMINATORS = {"\n": "n", "\r": "r", "\u2028": "u2028", "\u2029": "u2029"}


def escape_pattern(source: str, flags: str) -> str:
    """``EscapeRegExpPattern`` (``sec-escaperegexppattern``), as V8 writes it:
    ``/`` outside a class and line terminators are escaped, and an empty
    pattern is ``(?:)``.
    """
    if not source:
        return "(?:)"
    nests = "v" in flags
    out = []
    depth = 0
    escaped = False
    for char in source:
        terminator = _LINE_TERMINATORS.get(char)
        if terminator is not None:
            out.append(terminator if escaped else "\\" + terminator)
            escaped = False
            continue
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "[" and (nests or not depth):
            depth += 1
        elif char == "]" and depth:
            depth -= 1
        elif char == "/" and not depth:
            char = "\\/"
        out.append(char)
    return "".join(out)


def source_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-regexp.prototype.source``."""
    if isinstance(this, RegExpObject):
        current_agent().charge(len(this.source) >> 6)
        escaped = escape_pattern(this.source, this.flags)
        check_string_length(len(escaped))
        return escaped
    if this is current_realm().intrinsics["%RegExp.prototype%"]:
        return "(?:)"
    raise throw_type_error("Not a RegExp")


# The symbol methods


def _flags_of(obj: JSObject) -> Any:
    return (yield conversions.to_string((yield operations.get(obj, "flags"))))


def _is_unicode(flags: str) -> bool:
    return "u" in flags or "v" in flags


def _advance_past_empty(obj: JSObject, string: str, unicode: bool) -> Any:
    index = yield conversions.to_length((yield operations.get(obj, "lastIndex")))
    index = advance_string_index(string, index, unicode)
    yield operations.set(obj, "lastIndex", float(index))


def match_symbol(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype-%symbol.match%``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    flags = yield _flags_of(obj)
    if "g" not in flags:
        return (yield regexp_exec(obj, string))
    unicode = _is_unicode(flags)
    yield operations.set(obj, "lastIndex", 0.0)
    found: list[Any] = []
    while True:
        result = yield regexp_exec(obj, string)
        if result is Null:
            return operations.create_array_from_list(found) if found else Null
        match = yield conversions.to_string((yield operations.get(result, "0")))
        found.append(match)
        if len(found) > operations.MAX_ARGUMENTS:
            raise throw_range_error("Too many matches")
        if not match:
            yield _advance_past_empty(obj, string, unicode)


class RegExpStringIterator(JSObject):
    """A ``%RegExpStringIteratorPrototype%`` instance."""

    __slots__ = ("done", "global_", "matcher", "string", "unicode")

    def __init__(
        self,
        prototype: Any,
        matcher: Any,
        string: str,
        global_: bool,
        unicode: bool,
    ) -> None:
        super().__init__(prototype)
        self.matcher = matcher
        self.string = string
        self.global_ = global_
        self.unicode = unicode
        self.done = False


def match_all_symbol(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp-prototype-%symbol.matchall%``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    default = current_realm().intrinsics["%RegExp%"]
    kind = yield operations.species_constructor(obj, default)
    flags = yield _flags_of(obj)
    matcher = yield operations.construct(kind, [obj, flags])
    last = yield conversions.to_length((yield operations.get(obj, "lastIndex")))
    yield operations.set(matcher, "lastIndex", float(last))
    prototype = current_realm().intrinsics["%RegExpStringIteratorPrototype%"]
    return RegExpStringIterator(
        prototype, matcher, string, "g" in flags, _is_unicode(flags)
    )


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%regexpstringiteratorprototype%.next``."""
    if not isinstance(this, RegExpStringIterator):
        raise throw_type_error("Not a RegExp String Iterator")
    if this.done:
        return (yield operations.create_iter_result_object(Undefined, True))
    match = yield regexp_exec(this.matcher, this.string)
    if match is Null:
        this.done = True
        return (yield operations.create_iter_result_object(Undefined, True))
    if not this.global_:
        this.done = True
        return (yield operations.create_iter_result_object(match, False))
    text = yield conversions.to_string((yield operations.get(match, "0")))
    if not text:
        yield _advance_past_empty(this.matcher, this.string, this.unicode)
    return (yield operations.create_iter_result_object(match, False))


class _Builder:
    """Parts of a string, held to ``MAX_STRING_LENGTH`` as they are added."""

    __slots__ = ("length", "parts")

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0

    def add(self, part: str) -> None:
        self.length += len(part)
        check_string_length(self.length)
        self.parts.append(part)

    def text(self) -> str:
        return "".join(self.parts)


def _get_substitution(
    matched: str,
    string: str,
    position: int,
    captures: list[Any],
    named: Any,
    template: str,
) -> Any:
    """``GetSubstitution`` (``sec-getsubstitution``)."""
    agent = current_agent()
    result = _Builder()
    start = 0
    seen = 0
    length = len(template)
    while start < length:
        dollar = template.find("$", start)
        if dollar < 0:
            result.add(template[start:])
            break
        result.add(template[start:dollar])
        seen += 1
        if not seen % _CHARGE_EVERY:
            agent.charge(_CHARGE_EVERY)
        following = template[dollar + 1 : dollar + 2]
        start = dollar + 2
        if following == "$":
            result.add("$")
        elif following == "`":
            result.add(string[:position])
        elif following == "&":
            result.add(matched)
        elif following == "'":
            result.add(string[min(position + len(matched), len(string)) :])
        elif following and "0" <= following <= "9":
            digits = following
            second = template[dollar + 2 : dollar + 3]
            if second and "0" <= second <= "9":
                digits += second
            if int(digits) > len(captures) and len(digits) == 2:
                digits = digits[0]
            index = int(digits)
            start = dollar + 1 + len(digits)
            if 1 <= index <= len(captures):
                if captures[index - 1] is not Undefined:
                    result.add(captures[index - 1])
            else:
                result.add(template[dollar:start])
        elif following == "<":
            end = template.find(">", dollar + 2)
            if end < 0 or named is Undefined:
                result.add("$<")
            else:
                start = end + 1
                capture = yield operations.get(named, template[dollar + 2 : end])
                if capture is not Undefined:
                    result.add((yield conversions.to_string(capture)))
        else:
            result.add("$")
            start = dollar + 1
    return result.text()


def replace_symbol(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype-%symbol.replace%``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    replacer = arg(args, 1)
    functional = comparison.is_callable(replacer)
    if not functional:
        replacer = yield conversions.to_string(replacer)
    flags = yield _flags_of(obj)
    global_ = "g" in flags
    if global_:
        yield operations.set(obj, "lastIndex", 0.0)
    results = []
    while True:
        result = yield regexp_exec(obj, string)
        if result is Null:
            break
        results.append(result)
        if len(results) > operations.MAX_ARGUMENTS:
            raise throw_range_error("Too many matches")
        if not global_:
            break
        match = yield conversions.to_string((yield operations.get(result, "0")))
        if not match:
            yield _advance_past_empty(obj, string, _is_unicode(flags))
    built = _Builder()
    next_position = 0
    for result in results:
        count = yield operations.length_of_array_like(result)
        count = max(count - 1, 0)
        if count > operations.MAX_ARGUMENTS:
            raise throw_range_error("Too many captures")
        matched = yield conversions.to_string((yield operations.get(result, "0")))
        position = yield conversions.to_integer_or_infinity(
            (yield operations.get(result, "index"))
        )
        position = int(max(0.0, min(position, len(string))))
        captures = []
        for number in range(1, count + 1):
            capture = yield operations.get(result, str(number))
            if capture is not Undefined:
                capture = yield conversions.to_string(capture)
            captures.append(capture)
        named = yield operations.get(result, "groups")
        if functional:
            arguments = [matched, *captures, float(position), string]
            if named is not Undefined:
                arguments.append(named)
            value = yield operations.call(replacer, Undefined, arguments)
            replacement = yield conversions.to_string(value)
        else:
            if named is not Undefined:
                named = conversions.to_object(named)
            replacement = yield _get_substitution(
                matched, string, position, captures, named, replacer
            )
        if position >= next_position:
            built.add(string[next_position:position])
            built.add(replacement)
            next_position = position + len(matched)
    if next_position < len(string):
        built.add(string[next_position:])
    return built.text()


def search_symbol(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype-%symbol.search%``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    previous = yield operations.get(obj, "lastIndex")
    if not comparison.same_value(previous, 0.0):
        yield operations.set(obj, "lastIndex", 0.0)
    result = yield regexp_exec(obj, string)
    current = yield operations.get(obj, "lastIndex")
    if not comparison.same_value(current, previous):
        yield operations.set(obj, "lastIndex", previous)
    if result is Null:
        return -1.0
    return (yield operations.get(result, "index"))


def split_symbol(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-regexp.prototype-%symbol.split%``."""
    obj = _object(this)
    string = yield conversions.to_string(arg(args, 0))
    default = current_realm().intrinsics["%RegExp%"]
    kind = yield operations.species_constructor(obj, default)
    flags = yield _flags_of(obj)
    unicode = _is_unicode(flags)
    if "y" not in flags:
        flags += "y"
    splitter = yield operations.construct(kind, [obj, flags])
    limit = arg(args, 1)
    limit = 0xFFFFFFFF if limit is Undefined else (yield conversions.to_uint32(limit))
    if limit == 0:
        return operations.create_array_from_list([])
    size = len(string)
    if size == 0:
        found = yield regexp_exec(splitter, string)
        return operations.create_array_from_list([] if found is not Null else [""])
    parts: list[Any] = []
    last_end = 0
    search = 0
    while search < size:
        yield operations.set(splitter, "lastIndex", float(search))
        result = yield regexp_exec(splitter, string)
        if result is Null:
            search = advance_string_index(string, search, unicode)
            continue
        end = yield conversions.to_length((yield operations.get(splitter, "lastIndex")))
        end = min(end, size)
        if end == last_end:
            search = advance_string_index(string, search, unicode)
            continue
        parts.append(string[last_end:search])
        if len(parts) == limit:
            return operations.create_array_from_list(parts)
        last_end = end
        count = yield operations.length_of_array_like(result)
        for number in range(1, count):
            parts.append((yield operations.get(result, str(number))))
            if len(parts) == limit:
                return operations.create_array_from_list(parts)
            if len(parts) > operations.MAX_ARGUMENTS:
                raise throw_range_error("Invalid array length")
        search = last_end
    parts.append(string[last_end:])
    return operations.create_array_from_list(parts)


# String.prototype


def _delegate(value: Any, symbol: Any, this: Any, extra: list[Any]) -> Any:
    """Call ``value[symbol]`` if ``value`` is an object that has it; ``None``
    if not.
    """
    if not isinstance(value, JSObject):
        return None
    function = yield operations.get_method(value, symbol)
    if function is Undefined:
        return None
    return (yield operations.call(function, value, [this, *extra]))


def string_match(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.match``."""
    operations.require_object_coercible(this)
    value = arg(args, 0)
    result = yield _delegate(value, MATCH, this, [])
    if result is not None:
        return result
    string = yield conversions.to_string(this)
    obj = yield regexp_create(value, Undefined)
    return (yield operations.invoke(obj, MATCH, [string]))


def _require_global(value: Any) -> Any:
    flags = yield operations.get(value, "flags")
    operations.require_object_coercible(flags)
    if "g" not in (yield conversions.to_string(flags)):
        raise throw_type_error("The regular expression must have the g flag")


def string_match_all(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.matchall``."""
    operations.require_object_coercible(this)
    value = arg(args, 0)
    if isinstance(value, JSObject) and (yield is_regexp(value)):
        yield _require_global(value)
    result = yield _delegate(value, MATCH_ALL, this, [])
    if result is not None:
        return result
    string = yield conversions.to_string(this)
    obj = yield regexp_create(value, "g")
    return (yield operations.invoke(obj, MATCH_ALL, [string]))


def string_search(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.search``."""
    operations.require_object_coercible(this)
    value = arg(args, 0)
    result = yield _delegate(value, SEARCH, this, [])
    if result is not None:
        return result
    string = yield conversions.to_string(this)
    obj = yield regexp_create(value, Undefined)
    return (yield operations.invoke(obj, SEARCH, [string]))


def _string_replace(this: Any, args: list[Any], everywhere: bool) -> Any:
    operations.require_object_coercible(this)
    value, replacer = arg(args, 0), arg(args, 1)
    if everywhere and isinstance(value, JSObject) and (yield is_regexp(value)):
        yield _require_global(value)
    result = yield _delegate(value, REPLACE, this, [replacer])
    if result is not None:
        return result
    string = yield conversions.to_string(this)
    search = yield conversions.to_string(value)
    functional = comparison.is_callable(replacer)
    if not functional:
        replacer = yield conversions.to_string(replacer)
    agent = current_agent()
    built = _Builder()
    end = 0
    position = string.find(search)
    count = 0
    while position >= 0:
        if functional:
            replaced = yield operations.call(
                replacer, Undefined, [search, float(position), string]
            )
            replacement = yield conversions.to_string(replaced)
        else:
            replacement = yield _get_substitution(
                search, string, position, [], Undefined, replacer
            )
        built.add(string[end:position])
        built.add(replacement)
        end = position + len(search)
        count += 1
        if not count % _CHARGE_EVERY:
            agent.charge(_CHARGE_EVERY)
        if not everywhere:
            break
        position = string.find(search, position + max(1, len(search)))
    built.add(string[end:])
    return built.text()


def string_replace(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.replace``."""
    return _string_replace(this, args, False)


def string_replace_all(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.replaceall``. The positions are found as they are
    replaced, not all at first: a replacer cannot tell, as strings are
    immutable.
    """
    return _string_replace(this, args, True)


def string_split(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-string.prototype.split``."""
    operations.require_object_coercible(this)
    separator, limit = arg(args, 0), arg(args, 1)
    result = yield _delegate(separator, SPLIT, this, [limit])
    if result is not None:
        return result
    string = yield conversions.to_string(this)
    limit = 0xFFFFFFFF if limit is Undefined else (yield conversions.to_uint32(limit))
    text = yield conversions.to_string(separator)
    if limit == 0:
        return operations.create_array_from_list([])
    if separator is Undefined:
        return operations.create_array_from_list([string])
    if not text:
        size = min(limit, len(string))
    elif not string:
        return operations.create_array_from_list([string])
    else:
        size = min(limit, string.count(text) + 1)
    if size > operations.MAX_ARGUMENTS:
        raise throw_range_error("Invalid array length")
    current_agent().charge(size)
    if not text:
        return operations.create_array_from_list(list(string[:size]))
    return operations.create_array_from_list(string.split(text, size)[:size])


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Object.prototype%"])
    intrinsics["%RegExp.prototype%"] = prototype
    function = constructor(realm, "RegExp", regexp_constructor, 2, prototype)
    getter(realm, function, SPECIES, species)
    method(realm, prototype, "compile", compile_method, 2)
    method(realm, prototype, "exec", exec_method, 1)
    method(realm, prototype, "test", test, 1)
    method(realm, prototype, "toString", to_string, 0)
    for symbol, behaviour, length in (
        (MATCH, match_symbol, 1),
        (MATCH_ALL, match_all_symbol, 1),
        (REPLACE, replace_symbol, 2),
        (SEARCH, search_symbol, 1),
        (SPLIT, split_symbol, 2),
    ):
        method(realm, prototype, symbol, behaviour, length)
    for name, code in _FLAGS:
        getter(realm, prototype, name, _flag_getter(code))
    getter(realm, prototype, "flags", flags_getter)
    getter(realm, prototype, "source", source_getter)

    iterator = JSObject(intrinsics["%IteratorPrototype%"])
    method(realm, iterator, "next", iterator_next, 0)
    iterator.properties[TO_STRING_TAG] = PropertyDescriptor(
        "RegExp String Iterator", False, False, True
    )
    intrinsics["%RegExpStringIteratorPrototype%"] = iterator

    strings = intrinsics["%String.prototype%"]
    for name, behaviour, length in (
        ("match", string_match, 1),
        ("matchAll", string_match_all, 1),
        ("replace", string_replace, 2),
        ("replaceAll", string_replace_all, 2),
        ("search", string_search, 1),
        ("split", string_split, 2),
    ):
        method(realm, strings, name, behaviour, length)
