"""CompileSubpattern and CompileAtom: a parse tree to matcher instructions.

An instruction is a tuple whose first item is an opcode of this module; the
matcher (``matcher.py``) documents what each does. The flags that modifiers
can change (``i``, ``m``, ``s``) and the direction of matching are built into
each instruction. A lookbehind is compiled backwards: its terms in reverse
order, each reading to the left.
"""

from __future__ import annotations

from collections.abc import Generator

from fastenough.js.python.regexp.charsets import (
    LINE_TERMINATORS,
    CharTest,
    Matching,
    canonicalizer,
    character_test,
    class_contents,
    complement,
    literal_test,
    word_characters,
)
from fastenough.js.python.regexp.nodes import (
    Alternation,
    Assertion,
    Backreference,
    Char,
    Class,
    ClassEscape,
    Dot,
    Group,
    Look,
    Modifiers,
    Node,
    Property,
    Quantifier,
    Sequence,
)
from fastenough.js.python.regexp.parser import Flags, ParsedPattern
from fastenough.js.python.regexp.trampoline import run

__all__ = ["Program", "compile_program"]

# Opcodes, numbered in the order the matcher tests them.
(
    CHAR,  # (test, backward) one code unit
    LITERAL,  # (string, backward)
    REPEAT_CHAR,  # (test, min, max, greedy, backward) one code unit each
    SPLIT,  # (other)
    JUMP,  # (target)
    OPEN,  # (slot)
    CLOSE,  # (slot, open_slot, backward)
    LOOP,  # (slot, min, max, greedy, exit)
    BODY,  # (slot, first_capture, end_capture)
    AGAIN,  # (slot, min, loop)
    CODE_POINT,  # (test, backward) one code point
    REPEAT_POINT,  # (test, min, max, greedy, backward) one code point each
    START_LOOP,  # (slot)
    LINE_START,  # (multiline)
    LINE_END,  # (multiline)
    BOUNDARY,  # (word, negate)
    LOOK,  # (negate, after, first_capture, end_capture)
    LOOK_END,  # ()
    BACKREFERENCE,  # (groups, mapping or None, backward, code_points)
    STRINGS,  # (by_length, lengths, test, empty, mapping or None, backward)
    MATCH,  # ()
) = range(21)


class Program:
    """A compiled pattern: the instructions and the number of registers.

    Registers ``0..group_count`` hold the captures and the rest the starts of
    open groups and the counters and iteration starts of loops.
    """

    __slots__ = ("code", "registers")

    def __init__(self, code: list[tuple], registers: int) -> None:
        self.code = code
        self.registers = registers


class _State:
    """The flags in effect where a node is compiled, and the direction."""

    __slots__ = ("backward", "dot_all", "matching", "multiline")

    def __init__(
        self, matching: Matching, multiline: bool, dot_all: bool, backward: bool
    ) -> None:
        self.matching = matching
        self.multiline = multiline
        self.dot_all = dot_all
        self.backward = backward


def compile_program(parsed: ParsedPattern, flags: Flags) -> Program:
    """CompilePattern (sec-compilepattern)."""
    compiler = _Compiler(parsed.group_count)
    state = _State(
        Matching(flags.ignore_case, flags.either_unicode, flags.unicode_sets),
        flags.multiline,
        flags.dot_all,
        False,
    )
    run(compiler.compile(parsed.root, state))
    compiler.code.append((MATCH,))
    return Program(compiler.code, compiler.registers)


def _is_inert(node: Node) -> bool:
    """Whether ``node`` never consumes a character or sets a capture."""
    stack = [node]
    while stack:
        node = stack.pop()
        if isinstance(node, Sequence):
            stack.extend(node.terms)
        elif isinstance(node, Alternation):
            stack.extend(node.alternatives)
        elif isinstance(node, Modifiers):
            stack.append(node.body)
        elif not isinstance(node, Assertion):
            return False
    return True


class _Compiler:
    def __init__(self, group_count: int) -> None:
        self.code: list[tuple] = []
        self.group_count = group_count
        # Captures 0..n, then the start of each open group.
        self.registers = 2 * (group_count + 1)

    def emit(self, *instruction: object) -> int:
        self.code.append(instruction)
        return len(self.code) - 1

    def modified(self, node: Modifiers, state: _State) -> _State:
        """UpdateModifiers (sec-updatemodifiers)."""
        ignore_case = state.matching.ignore_case
        multiline = state.multiline
        dot_all = state.dot_all
        if "i" in node.remove:
            ignore_case = False
        elif "i" in node.add:
            ignore_case = True
        if "m" in node.remove:
            multiline = False
        elif "m" in node.add:
            multiline = True
        if "s" in node.remove:
            dot_all = False
        elif "s" in node.add:
            dot_all = True
        matching = Matching(ignore_case, state.matching.unicode, state.matching.sets)
        return _State(matching, multiline, dot_all, state.backward)

    def literal(self, node: Node, state: _State) -> str | None:
        """The string ``node`` matches as written, if that is all it matches."""
        if not isinstance(node, Char):
            return None
        code = node.code
        if state.matching.unicode and 0xD800 <= code <= 0xDFFF:
            return None  # must not match half of a surrogate pair
        test = literal_test(code, state.matching)
        if not isinstance(test, str):
            return None
        if code > 0xFFFF:
            code -= 0x10000
            return chr(0xD800 + (code >> 10)) + chr(0xDC00 + (code & 0x3FF))
        return test

    def character(self, node: Node, state: _State) -> CharTest | None:
        """The test of a node that matches exactly one character, else None."""
        matching = state.matching
        if isinstance(node, Char):
            test = literal_test(node.code, matching)
            if isinstance(test, str):
                return CharTest(test.__eq__)
            return test
        if isinstance(node, Dot):
            if state.dot_all:
                return CharTest(lambda char: True)
            return CharTest(lambda char: char not in LINE_TERMINATORS)
        if isinstance(node, ClassEscape | Property):
            charset, strings = class_contents(node, matching)
            return None if strings else character_test(charset, matching, False)
        if isinstance(node, Class):
            charset, strings = class_contents(node, matching)
            if strings:
                return None
            invert = node.negate
            if invert and matching.sets:
                charset, invert = complement(charset, matching), False
            return character_test(charset, matching, invert)
        return None

    def compile(self, node: Node, state: _State) -> Generator[Generator, None, None]:
        if isinstance(node, Sequence):
            yield self.sequence(node.terms, state)
        elif isinstance(node, Alternation):
            jumps = []
            for alternative in node.alternatives[:-1]:
                split = self.emit(SPLIT, None)
                yield self.compile(alternative, state)
                jumps.append(self.emit(JUMP, None))
                self.code[split] = (SPLIT, len(self.code))
            yield self.compile(node.alternatives[-1], state)
            for jump in jumps:
                self.code[jump] = (JUMP, len(self.code))
        elif isinstance(node, Char | Dot | Class | ClassEscape | Property):
            self.atom(node, state)
        elif isinstance(node, Assertion):
            if node.kind == "^":
                self.emit(LINE_START, state.multiline)
            elif node.kind == "$":
                self.emit(LINE_END, state.multiline)
            else:
                word = frozenset(map(chr, word_characters(state.matching)))
                self.emit(BOUNDARY, word, node.kind == "B")
        elif isinstance(node, Group):
            open_slot = self.group_count + 1 + node.index
            self.emit(OPEN, open_slot)
            yield self.compile(node.body, state)
            self.emit(CLOSE, node.index, open_slot, state.backward)
        elif isinstance(node, Modifiers):
            yield self.compile(node.body, self.modified(node, state))
        elif isinstance(node, Quantifier):
            yield self.quantifier(node, state)
        elif isinstance(node, Look):
            yield self.look(node, state)
        else:
            assert isinstance(node, Backreference)
            mapping = None
            if state.matching.ignore_case:
                mapping = canonicalizer(state.matching)[0]
            self.emit(
                BACKREFERENCE,
                tuple(node.indices),
                mapping,
                state.backward,
                state.matching.unicode,
            )

    def sequence(
        self, terms: list[Node], state: _State
    ) -> Generator[Generator, None, None]:
        """MatchSequence; adjacent literal characters are compared at once."""
        items: list[str | Node] = []
        run_of_literals: list[str] = []
        for term in terms:
            text = self.literal(term, state)
            if text is None:
                if run_of_literals:
                    items.append("".join(run_of_literals))
                    run_of_literals = []
                items.append(term)
            else:
                run_of_literals.append(text)
        if run_of_literals:
            items.append("".join(run_of_literals))
        if state.backward:
            items.reverse()
        for item in items:
            if isinstance(item, str):
                self.emit(LITERAL, item, state.backward)
            else:
                yield self.compile(item, state)

    def atom(self, node: Node, state: _State) -> None:
        text = self.literal(node, state)
        if text is not None:
            self.emit(LITERAL, text, state.backward)
            return
        test = self.character(node, state)
        if test is not None:
            opcode = CODE_POINT if state.matching.unicode else CHAR
            self.emit(opcode, test, state.backward)
            return
        self.strings(node, state)

    def strings(self, node: Node, state: _State) -> None:
        """A class that contains strings: longest first, then one character."""
        matching = state.matching
        assert isinstance(node, Class | ClassEscape | Property)
        charset, found = class_contents(node, matching)
        by_length: dict[int, set[tuple[int, ...]]] = {}
        for string in found:
            if string:
                by_length.setdefault(len(string), set()).add(string)
        mapping = canonicalizer(matching)[0] if matching.ignore_case else None
        self.emit(
            STRINGS,
            by_length,
            tuple(sorted(by_length, reverse=True)),
            character_test(charset, matching, False),
            () in found,
            mapping,
            state.backward,
        )

    def quantifier(
        self, node: Quantifier, state: _State
    ) -> Generator[Generator, None, None]:
        """RepeatMatcher (sec-runtime-semantics-repeatmatcher-abstract-operation).

        A body that matches one character needs no capture reset and no empty
        check, and is repeated by a single instruction with one backtracking
        entry for all its repetitions.
        """
        minimum, maximum = node.min, node.max
        if maximum == 0:
            return
        if _is_inert(node.body):
            # Every optional repetition fails the empty check, and a required
            # one does the same as the first, so no script can tell.
            if minimum:
                yield self.compile(node.body, state)
            return
        body = node.body
        inner = state
        while isinstance(body, Modifiers):
            inner = self.modified(body, inner)
            body = body.body
        test = self.character(body, inner)
        if test is not None:
            opcode = REPEAT_POINT if inner.matching.unicode else REPEAT_CHAR
            self.emit(opcode, test, minimum, maximum, node.greedy, state.backward)
            return
        slot = self.registers
        self.registers += 2  # the count, then the start of the iteration
        self.emit(START_LOOP, slot)
        loop = self.emit(LOOP, None)
        first = node.first_group + 1
        self.emit(BODY, slot, first, first + node.group_count)
        yield self.compile(node.body, state)
        self.emit(AGAIN, slot, minimum, loop)
        self.code[loop] = (LOOP, slot, minimum, maximum, node.greedy, len(self.code))

    def look(self, node: Look, state: _State) -> Generator[Generator, None, None]:
        start = self.emit(LOOK, None)
        inner = _State(state.matching, state.multiline, state.dot_all, node.behind)
        yield self.compile(node.body, inner)
        self.emit(LOOK_END)
        captures = _captures(node.body)
        self.code[start] = (LOOK, node.negate, len(self.code), *captures)


def _captures(node: Node) -> tuple[int, int]:
    """(first, end) of the group indices inside ``node``."""
    found = []
    stack = [node]
    while stack:
        node = stack.pop()
        if isinstance(node, Group):
            found.append(node.index)
            stack.append(node.body)
        elif isinstance(node, Sequence):
            stack.extend(node.terms)
        elif isinstance(node, Alternation):
            stack.extend(node.alternatives)
        elif isinstance(node, Modifiers | Look | Quantifier):
            stack.append(node.body)
    return (min(found), max(found) + 1) if found else (0, 0)
