"""CSS Syntax Level 3 parser.

Implements "5. Parsing" from the Editor's Draft of CSS Syntax Level 3
(https://drafts.csswg.org/css-syntax-3/). Each public function is named after
a parser entry point ("5.4. Parser Entry Points") and its docstring says which
algorithm it wraps. The private ``consume_*`` functions mirror "5.5. Parser
Algorithms" step by step.

Two deliberate design points:

* A qualified rule's ``content`` is the raw list of component values of its
  ``{}`` block, not a parsed declaration list. ``parse_block_contents(content)``
  turns such a list into declarations and nested rules. The suite represents
  rule blocks this way, and the token extent of a block is the same whichever
  way it is interpreted (an opening ``{`` matches a closing ``}`` without
  looking at the contents), so no input is consumed differently. The cascade
  can parse the contents when it needs nested rules; see ``docs/modules/css.md``.
* Where the spec drops an invalid construct from a list, a :class:`ParseError`
  node is appended instead, so callers can see the recovery point. Entry
  points that return one item return a ``ParseError`` for "empty", "invalid"
  or "extra-input" input rather than raising.
* ``parse_block_contents`` tries each construct as a declaration first and
  reparses it as a rule on failure, exactly as "consume a block's contents"
  says. The declaration attempt is speculative: following the spec's
  implementation note, it stops as soon as the construct cannot be a
  declaration (not an ident, no colon, or a ``{}`` block where a
  declaration value cannot have one), because the mark is restored anyway.
  Without those exits every sibling rule would rescan the rest of the block.

Nested blocks and functions are built with an explicit stack, never by
recursion, so arbitrary nesting depth cannot overflow the interpreter stack.
"""

from __future__ import annotations

from .tokenizer import (
    FunctionToken,
    IdentToken,
    OpenCurlyToken,
    OpenParenToken,
    OpenSquareToken,
    ParseError,
    tokenize,
)

__all__ = [
    "AtRule",
    "Declaration",
    "Function",
    "ParseError",
    "QualifiedRule",
    "SimpleBlock",
    "TokenStream",
    "parse_block_contents",
    "parse_comma_separated_component_values",
    "parse_component_value",
    "parse_component_value_list",
    "parse_declaration",
    "parse_declaration_list",
    "parse_rule",
    "parse_rule_list",
    "parse_stylesheet",
    "parse_stylesheet_contents",
    "parse_unicode_range_descriptor",
    "source_text",
]

_OPEN_TOKENS = (OpenCurlyToken, OpenSquareToken, OpenParenToken)
_CLOSE_TYPE = {"{": "}", "[": "]", "(": ")"}


class QualifiedRule:
    """A qualified rule: a prelude followed by a ``{}`` block.

    ``content`` is the raw list of component values between the braces.
    """

    __slots__ = ("content", "prelude")

    type = "qualified rule"

    def __init__(self, prelude, content):
        self.prelude = prelude
        self.content = content

    def __repr__(self):
        return f"QualifiedRule({self.prelude!r}, {self.content!r})"


class AtRule:
    """An at-rule.

    ``content`` is ``None`` for a statement at-rule (``@import ...;``) and the
    raw list of component values of the block otherwise.
    """

    __slots__ = ("content", "name", "prelude")

    type = "at-rule"

    def __init__(self, name, prelude, content):
        self.name = name
        self.prelude = prelude
        self.content = content

    def __repr__(self):
        return f"AtRule({self.name!r}, {self.prelude!r}, {self.content!r})"


class Declaration:
    """A declaration, with its value as a list of component values."""

    __slots__ = ("important", "name", "value")

    type = "declaration"

    def __init__(self, name, value, important=False):
        self.name = name
        self.value = value
        self.important = important

    def __repr__(self):
        return f"Declaration({self.name!r}, {self.value!r}, {self.important!r})"


def _repr_component_values(values):
    """Build the repr of a component value list with an explicit stack.

    Calling ``repr()`` on nested blocks and functions would recurse; this
    walks the whole tree iteratively, so a deeply nested value cannot raise
    ``RecursionError``. Shallow output matches ``repr(list)`` exactly.
    """
    parts = []
    stack = []

    def push_sequence(items):
        stack.append(("text", "]"))
        for index in range(len(items) - 1, -1, -1):
            item = items[index]
            if isinstance(item, SimpleBlock):
                stack.append(("block", item))
            elif isinstance(item, Function):
                stack.append(("function", item))
            else:
                stack.append(("text", repr(item)))
            if index > 0:
                stack.append(("text", ", "))
        stack.append(("text", "["))

    push_sequence(values)
    while stack:
        kind, value = stack.pop()
        if kind == "text":
            parts.append(value)
        elif kind == "block":
            parts.append(f"SimpleBlock({value.type!r}, ")
            stack.append(("text", f", closed={value.closed!r})"))
            push_sequence(value.content)
        else:
            parts.append(f"Function({value.name!r}, ")
            stack.append(("text", f", closed={value.closed!r})"))
            push_sequence(value.arguments)
    return "".join(parts)


class SimpleBlock:
    """A ``{}``, ``[]`` or ``()`` block and its component values.

    ``closed`` is false when the input ended before the matching closing
    token; :func:`source_text` needs it to decide whether to write the closing
    character.
    """

    __slots__ = ("closed", "content", "type")

    def __init__(self, type, content, closed=True):
        self.type = type
        self.content = content
        self.closed = closed

    def __repr__(self):
        return (
            f"SimpleBlock({self.type!r}, "
            f"{_repr_component_values(self.content)}, closed={self.closed})"
        )


class Function:
    """A function and its argument component values.

    ``closed`` is false when the input ended before the closing ``)``.
    ``name_source_text`` is the name exactly as written, escapes included,
    without the ``(``; it defaults to ``name`` for functions built by hand.
    :func:`source_text` writes it, because the decoded ``name`` of
    ``\\28 x(`` is ``(x`` and would not read back as the same function.
    """

    __slots__ = ("arguments", "closed", "name", "name_source_text")

    type = "function-block"

    def __init__(self, name, arguments, closed=True, name_source_text=None):
        self.name = name
        self.arguments = arguments
        self.closed = closed
        self.name_source_text = name if name_source_text is None else name_source_text

    def __repr__(self):
        return (
            f"Function({self.name!r}, "
            f"{_repr_component_values(self.arguments)}, closed={self.closed})"
        )


def source_text(component_values):
    """Serialize a list of component values back to CSS text.

    Every token carries the exact slice of the preprocessed input it came
    from, so the result equals the input (after preprocessing) when the input
    has no comments: comments are dropped by the tokenizer. Blocks and
    functions write their brackets, and omit the closing character when the
    input ended before it. :class:`ParseError` nodes, which never appear in a
    component value list, are skipped.
    """
    parts = []
    # A stack of (items, position, closing character) frames. The closing
    # character is None for the top level and for an unclosed block or
    # function, which must not write a closing bracket.
    stack = [[component_values, 0, None]]
    while stack:
        items, position, closing = stack[-1]
        if position >= len(items):
            stack.pop()
            if closing is not None:
                parts.append(closing)
            continue
        stack[-1][1] += 1
        value = items[position]
        if isinstance(value, SimpleBlock):
            parts.append(value.type[0])
            stack.append([value.content, 0, value.type[1] if value.closed else None])
        elif isinstance(value, Function):
            parts.append(value.name_source_text)
            parts.append("(")
            stack.append([value.arguments, 0, ")" if value.closed else None])
        elif isinstance(value, ParseError):
            continue
        else:
            parts.append(value.source_text)
    return "".join(parts)


class TokenStream:
    """The spec's token stream ("5.3. Token Streams").

    This is a thin view over a list: ``index`` is the parsing progress and
    ``marks`` is the stack of saved indexes. A missing item (past the end) is
    the conceptual EOF token, represented by ``None``.
    """

    __slots__ = ("index", "marks", "tick", "tokens")

    def __init__(self, tokens):
        self.tokens = list(tokens)
        self.index = 0
        self.marks = []
        # Called at each rule and nested block, to report progress.
        self.tick = None

    @property
    def next_token(self):
        if self.index < len(self.tokens):
            return self.tokens[self.index]
        return None

    @property
    def empty(self):
        return self.index >= len(self.tokens)

    def consume(self):
        token = self.next_token
        if token is not None:
            self.index += 1
        return token

    def discard(self):
        if not self.empty:
            self.index += 1

    def mark(self):
        self.marks.append(self.index)

    def restore_mark(self):
        self.index = self.marks.pop()

    def discard_mark(self):
        self.marks.pop()

    def discard_whitespace(self):
        while not self.empty and self.next_token.type == "whitespace":
            self.index += 1


def _normalize(input):
    """Normalize ``input`` into a token stream.

    "Normalize into a token stream" accepts an existing token stream, a list
    of tokens and/or component values, or a string. Other types are a
    programming error, not a CSS input error, so they raise ``TypeError``.
    """
    if isinstance(input, TokenStream):
        return input
    if isinstance(input, str):
        return TokenStream(tokenize(input))
    if isinstance(input, (list, tuple)):
        return TokenStream(input)
    raise TypeError("expected a string, a list of tokens, or a TokenStream")


def _consume_component_value_list(stream, stop_type=None, nested=False):
    """Consume a list of component values.

    "5.5.7. Consume a list of component values", with two extensions used by
    the other algorithms: ``stop_type`` stops before a token of that type
    without consuming it, and ``close_type`` stops after consuming the matching
    closing token (used when building a simple block or function's contents).
    The loop uses an explicit stack for nested blocks and functions.
    """
    return _consume_values(stream, stop_type, nested, None)


def _consume_values(stream, stop_type, nested, close_type, container=None):
    """Consume component values into a list, tracking closed blocks.

    ``container`` is the :class:`SimpleBlock` or :class:`Function` whose
    contents are being consumed (when there is one); it is marked closed when
    the matching closing token is consumed at the top level. Nested blocks and
    functions are marked as they are popped from the stack.
    """
    result = []
    current = result
    stack = []

    while True:
        item = stream.next_token
        if item is None:
            return result

        if isinstance(item, _OPEN_TOKENS):
            stream.consume()
            block = SimpleBlock(item.type + _CLOSE_TYPE[item.type], [], closed=False)
            current.append(block)
            stack.append((current, _CLOSE_TYPE[item.type], block))
            current = block.content
            if stream.tick is not None:
                stream.tick()
            continue
        if isinstance(item, FunctionToken):
            stream.consume()
            function = Function(
                item.value, [], closed=False, name_source_text=item.source_text[:-1]
            )
            current.append(function)
            stack.append((current, ")", function))
            current = function.arguments
            continue

        if stack:
            if item.type == stack[-1][1]:
                stream.consume()
                parent, _, block = stack.pop()
                block.closed = True
                current = parent
                continue
        else:
            if stop_type is not None and item.type == stop_type:
                return result
            if close_type is not None:
                if item.type == close_type:
                    stream.consume()
                    if container is not None:
                        container.closed = True
                    return result
            elif nested and item.type == "}":
                return result

        current.append(stream.consume())


def _consume_one_component_value(stream):
    """Consume a single component value.

    "5.5.8. Consume a component value": an opening token builds a simple
    block, a function token builds a function, anything else is returned as
    is. A component value that was already parsed (when the input is a list)
    is returned unchanged.
    """
    item = stream.consume()
    if isinstance(item, _OPEN_TOKENS):
        block = SimpleBlock(item.type + _CLOSE_TYPE[item.type], [], closed=False)
        block.content = _consume_values(
            stream, None, False, _CLOSE_TYPE[item.type], block
        )
        return block
    if isinstance(item, FunctionToken):
        function = Function(
            item.value, [], closed=False, name_source_text=item.source_text[:-1]
        )
        function.arguments = _consume_values(stream, None, False, ")", function)
        return function
    return item


def _consume_remnants_of_bad_declaration(stream, nested):
    """Consume the remnants of a bad declaration.

    "Consume the remnants of a bad declaration": discard component values up
    to and including a semicolon. Inside a block, a ``}`` also ends the
    remnants, and is left for the enclosing block contents algorithm.
    """
    while True:
        item = stream.next_token
        if item is None:
            return
        if item.type == "semicolon":
            stream.consume()
            return
        if item.type == "}":
            if nested:
                return
            stream.consume()
            continue
        _consume_one_component_value(stream)


def _ascii_lower(value):
    if value.isascii():
        return value.lower()
    return value


def _looks_like_custom_property(prelude):
    """Whether the prelude starts with ``--name:``."""
    significant = [value for value in prelude if value.type != "whitespace"]
    return (
        len(significant) >= 2
        and isinstance(significant[0], IdentToken)
        and significant[0].value.startswith("--")
        and significant[1].type == "colon"
    )


def _consume_declaration(stream, nested=False, speculative=False):
    """Consume a declaration.

    "5.5.6. Consume a declaration". Returns ``None`` when the input is not a
    declaration; the caller decides whether that is an error.

    With ``speculative`` (used only by the mark/restore call in
    :func:`parse_block_contents`), a construct that cannot be a declaration
    is rejected as soon as that is known, without consuming remnants: the
    caller restores its mark either way. These are the early exits the spec's
    implementation note for "consume a block's contents" allows: the next
    token is not an ``<ident-token>``, the token after the name is not a
    ``<colon-token>``, and, for a non-custom property, a value that cannot
    pass the ``{}``-block check (see :func:`_value_rejects_declaration`).
    A custom property is always a declaration, so it keeps today's behavior.
    """
    item = stream.next_token
    if item is not None and isinstance(item, IdentToken):
        stream.consume()
        name = item.value
    else:
        if speculative:
            return None
        _consume_remnants_of_bad_declaration(stream, nested)
        return None

    stream.discard_whitespace()
    if stream.empty or stream.next_token.type != "colon":
        if speculative:
            return None
        _consume_remnants_of_bad_declaration(stream, nested)
        return None
    stream.consume()

    stream.discard_whitespace()
    if speculative and not name.startswith("--"):
        stream.mark()
        rejected = _value_rejects_declaration(stream, nested)
        stream.restore_mark()
        if rejected:
            return None
    value = _consume_values(stream, "semicolon", nested, None)

    # "If the last two non-<whitespace-token>s in decl's value are a
    # <delim-token> with the value "!" followed by an <ident-token> ..."
    last = _last_non_whitespace(value, len(value))
    before_last = _last_non_whitespace(value, last) if last is not None else None
    important = False
    if (
        last is not None
        and before_last is not None
        and value[last].type == "ident"
        and _ascii_lower(value[last].value) == "important"
        and value[before_last].type == "delim"
        and value[before_last].value == "!"
    ):
        important = True
        del value[last]
        del value[before_last]
    while value and value[-1].type == "whitespace":
        value.pop()

    # A top-level {} block is only allowed as the whole value of a
    # non-custom property. This is what lets block contents tell a nested
    # rule from a declaration.
    if not name.startswith("--"):
        has_curly_block = False
        has_other = False
        for component in value:
            if isinstance(component, SimpleBlock) and component.type == "{}":
                has_curly_block = True
            elif component.type != "whitespace":
                has_other = True
        if has_curly_block and has_other:
            return None

    return Declaration(name, value, important)


def _value_rejects_declaration(stream, nested):
    """Walk a declaration value, reporting whether only a rule can have it.

    This is the speculative pre-scan of :func:`_consume_declaration`. It
    mirrors the top level of :func:`_consume_values` with ``";"`` as the stop
    token, classifying only the top-level components; the contents of blocks
    and functions cannot change the verdict, so they are just walked through.
    A value is rejected as soon as it cannot pass the non-custom-property
    rule "a top-level ``{}`` block is only allowed as the entire value, with
    ``!important`` removed first":

    * a ``{}`` block after any other component of the value;
    * after a ``{}`` block, anything but whitespace, another ``{}`` block,
      or a ``!`` followed by an ident that ASCII-case-insensitively matches
      ``important`` and then only whitespace up to the stop token or the
      end (a trailing ``!`` without the ident is also rejected, because it
      is not removed and counts as another component).

    Blocks arrive as opening tokens (a string input) or as already-built
    simple blocks (a rule's ``content``); :func:`_is_curly_block` covers
    both. The stream is left wherever the walk stopped: the caller saves
    and restores its position around the scan.
    """
    # 0 no {}-block yet, 1 seen one, 2 seen "!" after it, 3 seen the
    # matching "important" (only whitespace may follow).
    state = 0
    seen_other = False
    stack = []
    while True:
        item = stream.next_token
        if item is None:
            return state == 2
        if stack:
            # Inside a block or function: find where it ends. An
            # already-built component value is one item, never a level.
            if isinstance(item, _OPEN_TOKENS):
                stack.append(_CLOSE_TYPE[item.type])
            elif isinstance(item, FunctionToken):
                stack.append(")")
            elif item.type == stack[-1]:
                stack.pop()
            stream.consume()
            continue
        if item.type == "semicolon":
            return state == 2
        if nested and item.type == "}":
            return state == 2
        if _is_curly_block(item):
            if seen_other or state in (2, 3):
                return True
            state = 1
            if isinstance(item, OpenCurlyToken):
                stack.append("}")
        elif item.type == "whitespace":
            stream.consume()
            continue
        elif item.type == "delim" and item.value == "!":
            if state == 1:
                state = 2
            elif state:
                return True
            else:
                seen_other = True
        elif item.type == "ident" and _ascii_lower(item.value) == "important":
            if state == 2:
                state = 3
            elif state:
                return True
            else:
                seen_other = True
        else:
            # Any other component: a function or a () / [] block (as a
            # token or already built), or a plain token.
            if state:
                return True
            seen_other = True
            if isinstance(item, _OPEN_TOKENS):
                stack.append(_CLOSE_TYPE[item.type])
            elif isinstance(item, FunctionToken):
                stack.append(")")
        stream.consume()


def _last_non_whitespace(values, end):
    """Index of the last non-whitespace item before ``end``, or ``None``."""
    index = end - 1
    while index >= 0:
        if values[index].type != "whitespace":
            return index
        index -= 1
    return None


def _is_curly_block(item):
    """Whether ``item`` starts a ``{}`` block.

    When the input is a string this is an opening ``{`` token; when it is a
    list of component values (a rule's raw content) the block was already
    built and is a :class:`SimpleBlock` with type ``"{}"``.
    """
    return isinstance(item, OpenCurlyToken) or (
        isinstance(item, SimpleBlock) and item.type == "{}"
    )


def _consume_at_rule(stream, nested=False):
    """Consume an at-rule.

    "5.5.2. Consume an at-rule". The block's contents are kept as raw
    component values, as explained in the module docstring.
    """
    token = stream.consume()
    rule = AtRule(token.value, [], None)
    while True:
        item = stream.next_token
        if item is None:
            return rule
        if item.type == "semicolon":
            stream.consume()
            return rule
        if item.type == "}":
            if nested:
                return rule
            stream.consume()
            rule.prelude.append(item)
            continue
        if _is_curly_block(item):
            stream.consume()
            if isinstance(item, SimpleBlock):
                rule.content = item.content
            else:
                rule.content = _consume_values(stream, None, False, "}")
            return rule
        rule.prelude.append(_consume_one_component_value(stream))


def _consume_qualified_rule(stream, stop_type=None, nested=False):
    """Consume a qualified rule.

    "5.5.3. Consume a qualified rule". Returns ``None`` when a stop token,
    ``}`` in a nested context, or EOF is reached before a ``{}`` block.
    """
    prelude = []
    while True:
        item = stream.next_token
        if item is None:
            return None
        if stop_type is not None and item.type == stop_type:
            return None
        if item.type == "}":
            if nested:
                return None
            stream.consume()
            prelude.append(item)
            continue
        if _is_curly_block(item):
            if _looks_like_custom_property(prelude):
                if nested:
                    _consume_remnants_of_bad_declaration(stream, True)
                    return None
                stream.consume()
                if not isinstance(item, SimpleBlock):
                    _consume_values(stream, None, False, "}")
                return None
            stream.consume()
            if isinstance(item, SimpleBlock):
                content = item.content
            else:
                content = _consume_values(stream, None, False, "}")
            return QualifiedRule(prelude, content)
        prelude.append(_consume_one_component_value(stream))


def _consume_rule_list(stream, top_level):
    """Consume a list of rules.

    "5.5.1. Consume a stylesheet's contents". At the top level, CDO and CDC
    tokens are ignored; in a nested rule list they are ordinary prelude
    component values, as in the suite's ``rule_list`` cases.
    """
    rules = []
    while True:
        item = stream.next_token
        if item is None:
            return rules
        if item.type == "whitespace":
            stream.consume()
            continue
        if top_level and item.type in ("CDO", "CDC"):
            stream.consume()
            continue
        if stream.tick is not None:
            stream.tick()
        if item.type == "at-keyword":
            rules.append(_consume_at_rule(stream))
            continue
        rule = _consume_qualified_rule(stream)
        if rule is None:
            rules.append(ParseError("invalid"))
        else:
            rules.append(rule)


def parse_stylesheet(input):
    """Parse a stylesheet, returning its list of rules.

    "Parse a stylesheet". The spec wraps the rules in a stylesheet object with
    a location; that object belongs to the cascade (roadmap step 3), so this
    entry point returns the rules, exactly what
    :func:`parse_stylesheet_contents` returns.
    """
    return _consume_rule_list(_normalize(input), top_level=True)


def parse_stylesheet_contents(input):
    """Parse a stylesheet's contents.

    "Parse a stylesheet's contents". Unlike :func:`parse_rule_list`, CDO and
    CDC tokens are ignored.
    """
    return _consume_rule_list(_normalize(input), top_level=True)


def parse_rule_list(input):
    """Parse a list of rules, without the stylesheet CDO/CDC quirk.

    The 2021 Candidate Recommendation's "parse a list of rules"; the current
    draft folds it into "consume a stylesheet's contents" with a nesting flag.
    Kept as an entry point because at-rule contents (``@media`` and friends)
    are rule lists, and the conformance suite tests it.
    """
    return _consume_rule_list(_normalize(input), top_level=False)


def parse_rule(input):
    """Parse a single rule, or return a :class:`ParseError`.

    "Parse a rule": whitespace, one at-rule or qualified rule, whitespace, and
    then EOF. Extra input gives a ``"extra-input"`` error.
    """
    stream = _normalize(input)
    stream.discard_whitespace()
    if stream.empty:
        return ParseError("empty")
    item = stream.next_token
    if item.type == "at-keyword":
        rule = _consume_at_rule(stream)
    else:
        rule = _consume_qualified_rule(stream)
    if rule is None:
        return ParseError("invalid")
    stream.discard_whitespace()
    if not stream.empty:
        return ParseError("extra-input")
    return rule


def parse_declaration(input):
    """Parse a single declaration, or return a :class:`ParseError`.

    "Parse a declaration": whitespace, one declaration, whitespace, and then
    EOF. Extra input gives an ``"extra-input"`` error.
    """
    stream = _normalize(input)
    stream.discard_whitespace()
    if stream.empty:
        return ParseError("empty")
    declaration = _consume_declaration(stream)
    if declaration is None:
        return ParseError("invalid")
    stream.discard_whitespace()
    if not stream.empty:
        return ParseError("extra-input")
    return declaration


def parse_declaration_list(input):
    """Parse a list of declarations.

    "Parse a list of declarations". Following the Editor's Draft, at-rules are
    consumed and dropped instead of being returned. Invalid declarations are
    dropped from the list but reported as :class:`ParseError` nodes.
    """
    stream = _normalize(input)
    declarations = []
    while not stream.empty:
        stream.discard_whitespace()
        if stream.empty:
            break
        item = stream.next_token
        if item.type == "semicolon":
            stream.consume()
        elif item.type == "at-keyword":
            _consume_at_rule(stream)
        else:
            declaration = _consume_declaration(stream)
            if declaration is None:
                declarations.append(ParseError("invalid"))
            else:
                declarations.append(declaration)
    return declarations


def parse_block_contents(input):
    """Parse the contents of a ``{}`` block.

    "Consume a block's contents": the returned list mixes declarations,
    at-rules and nested qualified rules, with :class:`ParseError` nodes where
    an invalid construct was dropped. ``input`` is the block's contents, not
    the braces themselves; a rule's ``content`` attribute can be passed
    directly.

    The draft returns a list that also splits the declarations into separate
    lists (one list of declarations, then rules); flattening them preserves
    the order and is what tinycss2 and the conformance suite expect. A
    consumer that needs the split (CSSOM nested declarations rules) can group
    adjacent declarations itself.
    """
    stream = _normalize(input)
    result = []
    while not stream.empty:
        item = stream.next_token
        if item.type == "}":
            break
        if item.type in ("whitespace", "semicolon"):
            stream.consume()
            continue
        if stream.tick is not None:
            stream.tick()
        if item.type == "at-keyword":
            result.append(_consume_at_rule(stream, nested=True))
            continue

        stream.mark()
        declaration = _consume_declaration(stream, nested=True, speculative=True)
        if declaration is not None:
            stream.discard_mark()
            result.append(declaration)
            continue
        stream.restore_mark()
        rule = _consume_qualified_rule(stream, stop_type="semicolon", nested=True)
        if rule is not None:
            result.append(rule)
        elif stream.next_token is not None and stream.next_token.type == "}":
            break
        else:
            result.append(ParseError("invalid"))
    return result


def parse_component_value(input):
    """Parse one component value, or return a :class:`ParseError`.

    "Parse a component value".
    """
    stream = _normalize(input)
    stream.discard_whitespace()
    if stream.empty:
        return ParseError("empty")
    value = _consume_one_component_value(stream)
    stream.discard_whitespace()
    if not stream.empty:
        return ParseError("extra-input")
    return value


def parse_component_value_list(input, *, unicode_ranges_allowed=False):
    """Parse a list of component values.

    "Parse a list of component values". ``unicode_ranges_allowed`` is an
    extension for "consume the value of a unicode-range descriptor"; the
    entry point itself always tokenizes with the flag false, so ``u+1`` is an
    ident and a number unless the caller asks otherwise.
    """
    if isinstance(input, str):
        stream = TokenStream(
            tokenize(input, unicode_ranges_allowed=unicode_ranges_allowed)
        )
    else:
        stream = _normalize(input)
    return _consume_component_value_list(stream)


def parse_comma_separated_component_values(input):
    """Parse a comma-separated list of component values.

    "Parse a comma-separated list of component values". Each returned group is
    the list of component values between commas.
    """
    stream = _normalize(input)
    groups = []
    while not stream.empty:
        groups.append(_consume_values(stream, "comma", False, None))
        stream.discard()
    return groups


def parse_unicode_range_descriptor(text):
    """Consume the value of a ``unicode-range`` descriptor.

    "Consume the value of a unicode-range descriptor": tokenize with unicode
    ranges allowed and consume a component value list. This is the only place
    the draft produces <unicode-range-token>s.
    """
    return parse_component_value_list(text, unicode_ranges_allowed=True)
