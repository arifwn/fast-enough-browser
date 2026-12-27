"""Compiled patterns and matches: the interface the RegExp built-ins use."""

from __future__ import annotations

from fastenough.js.python.regexp.compiler import (
    CHAR,
    CODE_POINT,
    LINE_START,
    LITERAL,
    OPEN,
    REPEAT_CHAR,
    REPEAT_POINT,
    Program,
    compile_program,
)
from fastenough.js.python.regexp.matcher import (
    Budget,
    Machine,
    code_point_at,
    is_pair_at,
)
from fastenough.js.python.regexp.parser import parse, parse_flags

__all__ = ["Match", "Pattern", "compile_pattern"]

_SKIP_CHUNK = 16 * 1024


class Match:
    """A successful match; all offsets are code units.

    ``captures`` holds ``(start, end)`` or None for each group, item 0 being
    the whole match.
    """

    __slots__ = ("captures", "end", "start")

    def __init__(self, captures: tuple[tuple[int, int] | None, ...]) -> None:
        self.captures = captures
        self.start, self.end = captures[0]

    def __repr__(self) -> str:
        return f"Match({self.captures})"


class Pattern:
    """A compiled regular expression. It holds no state between calls."""

    __slots__ = (
        "_first",
        "_program",
        "_sticky",
        "_unicode",
        "flags",
        "group_count",
        "group_names",
        "source",
    )

    def __init__(self, source: str, flags: str) -> None:
        parsed_flags = parse_flags(flags)
        parsed = parse(source, parsed_flags)
        self.source = source
        self.flags = flags
        self.group_count = parsed.group_count
        self.group_names = parsed.group_names
        self._program = compile_program(parsed, parsed_flags)
        self._sticky = parsed_flags.sticky
        self._unicode = parsed_flags.either_unicode
        self._first = _first_instruction(self._program)

    def match(
        self, subject: str, index: int, *, budget: Budget | None = None
    ) -> Match | None:
        """Match starting exactly at ``index``.

        With ``u`` or ``v``, an ``index`` inside a surrogate pair stands for
        the start of the pair, as in RegExpBuiltinExec.
        """
        index = self._start(subject, index)
        if index is None:
            return None
        machine = Machine(self._program, subject, budget)
        end = machine.attempt(index)
        machine.finish()
        return None if end < 0 else self._result(machine, index, end)

    def exec(
        self, subject: str, last_index: int, *, budget: Budget | None = None
    ) -> Match | None:
        """The search loop of RegExpBuiltinExec (sec-regexpbuiltinexec).

        With the ``y`` flag only ``last_index`` is tried. The first match from
        ``last_index`` on is returned, without or with the ``g`` flag:
        ``lastIndex`` is the caller's business.
        """
        index = self._start(subject, last_index)
        if index is None:
            return None
        machine = Machine(self._program, subject, budget)
        length = len(subject)
        first = self._first
        while True:
            if first is not None and not self._sticky:
                # No script can tell: a match can only start where the first
                # instruction succeeds.
                index = self._skip(first, machine, index)
                if index < 0:
                    break
            end = machine.attempt(index)
            if end >= 0:
                machine.finish()
                return self._result(machine, index, end)
            if self._sticky or index >= length:
                break
            index += 2 if self._unicode and is_pair_at(subject, index) else 1
        machine.finish()
        return None

    def _start(self, subject: str, index: int) -> int | None:
        if index < 0:
            raise ValueError("index must not be negative")
        if index > len(subject):
            return None
        if self._unicode and index and is_pair_at(subject, index - 1):
            return index - 1
        return index

    def _skip(self, first: tuple, machine: Machine, index: int) -> int:
        """The next position from ``index`` where ``first`` can succeed, or -1.

        A position skipped costs a sixteenth of a step.
        """
        op = first[0]
        subject = machine.subject
        length = len(subject)
        if op == LINE_START:
            return index if index == 0 else -1
        if op == LITERAL:
            found = subject.find(first[1], index)
            machine.count(((length if found < 0 else found) - index) >> 4)
            return found
        test = first[1]
        while index < length:
            start = index
            end = min(length, index + _SKIP_CHUNK)
            if op in (CHAR, REPEAT_CHAR):
                while index < end and not test[subject[index]]:
                    index += 1
            else:
                while index < end:
                    char = code_point_at(subject, index)
                    if test[char]:
                        break
                    index += 2 if char > "\uffff" else 1
            machine.count((index - start) >> 4)
            if index < end:
                return index
        return -1

    def _result(self, machine: Machine, start: int, end: int) -> Match:
        captures = machine.registers[1 : self.group_count + 1]
        return Match(((start, end), *captures))


def _first_instruction(program: Program) -> tuple | None:
    """An instruction every match must begin by passing, if one is usable."""
    for instruction in program.code:
        op = instruction[0]
        if op == OPEN:
            continue
        if op == LITERAL:
            _, text, backward = instruction
            if not backward and not "\ud800" <= text[0] <= "\udfff":
                return instruction
        elif op in (CHAR, CODE_POINT):
            if not instruction[2]:
                return instruction
        elif op in (REPEAT_CHAR, REPEAT_POINT):
            _, _, minimum, _, _, backward = instruction
            if minimum and not backward:
                return instruction
        elif op == LINE_START and not instruction[1]:
            return instruction
        break
    return None


def compile_pattern(source: str, flags: str) -> Pattern:
    """Compile an engine string; raise ``RegExpSyntaxError`` if it is invalid."""
    return Pattern(source, flags)
