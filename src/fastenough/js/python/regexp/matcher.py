"""The backtracking matcher (sec-pattern-semantics) on an explicit stack.

The specification describes a Matcher as a function that receives the rest of
the match as a continuation. Here the continuation is simply the instructions
that follow, and what a Matcher would return to is a stack of backtracking
entries, so nothing recurses on the Python stack: not per character, not per
repetition and not per level of nesting.

Registers hold the captures, the start of each open group and, for each loop,
its count and where its current iteration started. A change to a register
pushes an undo entry, so backtracking restores the MatchState of the choice it
returns to. Each entry is its values followed by its tag, in one flat list:

- ``pos, pc, CHOICE``: resume at ``pc``.
- ``old, slot, RESTORE``: undo a register change.
- ``pos, pc, BARRIER``: the start of the lookaround at ``pc``.
- ``limit, pos, pc, GIVE_BACK``: a greedy single-character repeat that
  matched up to ``pos`` and may give characters back as far as ``limit``.
- ``count, pos, pc, TAKE_MORE``: a lazy one that may take one more.

A step is one instruction executed, one backtracking entry popped, or one
character taken by a single-character repeat (a sixteenth of one for text
compared or skipped all at once). ``budget.charge`` is called with the steps
done at least every ``CHARGE_EVERY`` of them and once when a call ends. A
backreference compared character by character (with ``i``) and the characters
read for a class with strings cost a step each.
"""

from __future__ import annotations

from typing import Protocol

from fastenough.js.python.regexp.compiler import (
    AGAIN,
    BACKREFERENCE,
    BODY,
    BOUNDARY,
    CHAR,
    CLOSE,
    CODE_POINT,
    JUMP,
    LINE_END,
    LINE_START,
    LITERAL,
    LOOK,
    LOOK_END,
    LOOP,
    MATCH,
    OPEN,
    REPEAT_CHAR,
    REPEAT_POINT,
    SPLIT,
    START_LOOP,
    STRINGS,
    Program,
)

__all__ = ["CHARGE_EVERY", "Budget", "Machine"]

CHARGE_EVERY = 1024

CHOICE, RESTORE, BARRIER, GIVE_BACK, TAKE_MORE = range(5)


class Budget(Protocol):
    def charge(self, steps: int) -> None:
        """Count ``steps``; raise to stop the match."""


def is_pair_at(text: str, pos: int) -> bool:
    """Whether a surrogate pair starts at ``pos``."""
    return (
        0 <= pos
        and pos + 1 < len(text)
        and "\ud800" <= text[pos] <= "\udbff"
        and "\udc00" <= text[pos + 1] <= "\udfff"
    )


def code_point_at(text: str, pos: int) -> str:
    """The code point starting at ``pos``, as a one-character string."""
    char = text[pos]
    if "\ud800" <= char <= "\udbff" and is_pair_at(text, pos):
        low = ord(text[pos + 1])
        return chr(0x10000 + ((ord(char) - 0xD800) << 10) + (low - 0xDC00))
    return char


def code_point_before(text: str, pos: int) -> str:
    """The code point ending at ``pos``, as a one-character string."""
    if "\udc00" <= text[pos - 1] <= "\udfff" and is_pair_at(text, pos - 2):
        return code_point_at(text, pos - 2)
    return text[pos - 1]


class Machine:
    """The state of the attempts to match one program on one subject."""

    __slots__ = ("budget", "program", "registers", "stack", "steps", "subject")

    def __init__(
        self, program: Program, subject: str, budget: Budget | None = None
    ) -> None:
        self.program = program
        self.subject = subject
        self.budget = budget
        self.registers: list = [None] * program.registers
        self.stack: list = []
        self.steps = 1  # every call costs something, so every call charges

    def count(self, steps: int) -> None:
        self.steps += steps
        if self.steps >= CHARGE_EVERY:
            self.finish()

    def finish(self) -> None:
        """Charge the steps not yet charged."""
        steps, self.steps = self.steps, 0
        if steps and self.budget is not None:
            self.budget.charge(steps)

    def attempt(self, start: int) -> int:
        """Match at ``start``; return the end of the match, or -1.

        After a failure the machine is as new (every change was undone); after
        a success the registers hold the captures.
        """
        code = self.program.code
        subject = self.subject
        length = len(subject)
        registers = self.registers
        stack = self.stack
        looks: list[int] = []  # the stack height at each open lookaround
        pc = 0
        pos = start
        steps = self.steps
        while True:
            steps += 1
            if steps >= CHARGE_EVERY:
                self.steps = steps
                self.finish()
                steps = 0
            instruction = code[pc]
            op = instruction[0]
            if op == CHAR:
                _, test, backward = instruction
                if backward:
                    if pos > 0 and test[subject[pos - 1]]:
                        pos -= 1
                        pc += 1
                        continue
                elif pos < length and test[subject[pos]]:
                    pos += 1
                    pc += 1
                    continue
            elif op == LITERAL:
                _, text, backward = instruction
                size = len(text)
                steps += size >> 4
                if backward:
                    if pos >= size and subject.startswith(text, pos - size):
                        pos -= size
                        pc += 1
                        continue
                elif subject.startswith(text, pos):
                    pos += size
                    pc += 1
                    continue
            elif op == REPEAT_CHAR or op == REPEAT_POINT:
                _, test, minimum, maximum, greedy, backward = instruction
                point = op == REPEAT_POINT
                wanted = maximum if greedy else minimum
                if wanted is None:
                    wanted = length + 1
                taken = 0
                limit = pos if minimum == 0 else -1
                while taken < wanted:
                    batch = wanted - taken
                    if batch > CHARGE_EVERY:  # noqa: PLR1730 (hot, no call)
                        batch = CHARGE_EVERY
                    done = 0
                    if point:
                        while done < batch:
                            if backward:
                                if pos <= 0:
                                    break
                                char = code_point_before(subject, pos)
                                width = -2 if char > "\uffff" else -1
                            else:
                                if pos >= length:
                                    break
                                char = code_point_at(subject, pos)
                                width = 2 if char > "\uffff" else 1
                            if not test[char]:
                                break
                            pos += width
                            done += 1
                            if taken + done == minimum:
                                limit = pos
                    else:
                        if backward:
                            end = pos - batch if pos > batch else 0
                            at = pos
                            while at > end and test[subject[at - 1]]:
                                at -= 1
                            done = pos - at
                        else:
                            end = pos + batch
                            if end > length:  # noqa: PLR1730 (hot, no call)
                                end = length
                            at = pos
                            while at < end and test[subject[at]]:
                                at += 1
                            done = at - pos
                        if taken < minimum <= taken + done:
                            step = minimum - taken
                            limit = pos - step if backward else pos + step
                        pos = at
                    taken += done
                    steps += done
                    if steps >= CHARGE_EVERY:
                        self.steps = steps
                        self.finish()
                        steps = 0
                    if done < batch:
                        break
                if taken >= minimum:
                    if greedy:
                        if pos != limit:
                            stack += (limit, pos, pc, GIVE_BACK)
                    elif maximum is None or taken < maximum:
                        stack += (taken, pos, pc, TAKE_MORE)
                    pc += 1
                    continue
            elif op == SPLIT:
                stack += (pos, instruction[1], CHOICE)
                pc += 1
                continue
            elif op == JUMP:
                pc = instruction[1]
                continue
            elif op == OPEN:
                slot = instruction[1]
                if registers[slot] != pos:
                    stack += (registers[slot], slot, RESTORE)
                    registers[slot] = pos
                pc += 1
                continue
            elif op == CLOSE:
                _, slot, open_slot, backward = instruction
                other = registers[open_slot]
                capture = (pos, other) if backward else (other, pos)
                stack += (registers[slot], slot, RESTORE)
                registers[slot] = capture
                pc += 1
                continue
            elif op == LOOP:
                _, slot, minimum, maximum, greedy, after = instruction
                count = registers[slot]
                if count < minimum:
                    pc += 1
                elif maximum is not None and count >= maximum:
                    pc = after
                elif greedy:
                    stack += (pos, after, CHOICE)
                    pc += 1
                else:
                    stack += (pos, pc + 1, CHOICE)
                    pc = after
                continue
            elif op == BODY:
                _, slot, first, end = instruction
                stack += (registers[slot + 1], slot + 1, RESTORE)
                registers[slot + 1] = pos
                for capture in range(first, end):
                    if registers[capture] is not None:
                        stack += (registers[capture], capture, RESTORE)
                        registers[capture] = None
                steps += (end - first) >> 4
                pc += 1
                continue
            elif op == AGAIN:
                _, slot, minimum, loop = instruction
                count = registers[slot]
                # An optional repetition that matched nothing fails.
                if count < minimum or pos != registers[slot + 1]:
                    stack += (count, slot, RESTORE)
                    registers[slot] = count + 1
                    pc = loop
                    continue
            elif op == CODE_POINT:
                _, test, backward = instruction
                if backward:
                    if pos > 0:
                        char = code_point_before(subject, pos)
                        if test[char]:
                            pos -= 2 if char > "\uffff" else 1
                            pc += 1
                            continue
                elif pos < length:
                    char = code_point_at(subject, pos)
                    if test[char]:
                        pos += 2 if char > "\uffff" else 1
                        pc += 1
                        continue
            elif op == START_LOOP:
                slot = instruction[1]
                stack += (registers[slot], slot, RESTORE)
                registers[slot] = 0
                pc += 1
                continue
            elif op == LINE_START:
                if pos == 0 or (instruction[1] and subject[pos - 1] in _NEWLINES):
                    pc += 1
                    continue
            elif op == LINE_END:
                if pos == length or (instruction[1] and subject[pos] in _NEWLINES):
                    pc += 1
                    continue
            elif op == BOUNDARY:
                _, word, negate = instruction
                before = pos > 0 and subject[pos - 1] in word
                after = pos < length and subject[pos] in word
                if (before != after) != negate:
                    pc += 1
                    continue
            elif op == LOOK:
                stack += (pos, pc, BARRIER)
                looks.append(len(stack))
                pc += 1
                continue
            elif op == LOOK_END:
                height = looks.pop()
                _, negate, after, first, end = code[stack[height - 2]]
                captures = registers[first:end]
                steps += (end - first) >> 4
                steps += self._unwind(height)
                pos = stack[height - 3]
                del stack[height - 3 :]
                if not negate:
                    # Keep what the lookaround captured, undoably.
                    for slot, value in enumerate(captures, first):
                        if registers[slot] != value:
                            stack += (registers[slot], slot, RESTORE)
                            registers[slot] = value
                    pc = after
                    continue
            elif op == BACKREFERENCE:
                end, cost = self._backreference(instruction, pos)
                steps += cost
                if end >= 0:
                    pos = end
                    pc += 1
                    continue
            elif op == STRINGS:
                ends, read = self._strings(instruction, pos)
                steps += read
                if ends:
                    pc += 1
                    for end in reversed(ends[1:]):
                        stack += (end, pc, CHOICE)
                    pos = ends[0]
                    continue
            else:
                assert op == MATCH
                self.steps = steps
                return pos

            # The instruction failed: return to the latest choice.
            while True:
                if not stack:
                    self.steps = steps
                    return -1
                steps += 1
                if steps >= CHARGE_EVERY:
                    self.steps = steps
                    self.finish()
                    steps = 0
                tag = stack.pop()
                if tag == RESTORE:
                    slot = stack.pop()
                    registers[slot] = stack.pop()
                    continue
                if tag == CHOICE:
                    pc = stack.pop()
                    pos = stack.pop()
                    break
                if tag == GIVE_BACK:
                    pc = stack.pop()
                    pos = stack.pop()
                    limit = stack.pop()
                    instruction = code[pc]
                    point = instruction[0] == REPEAT_POINT
                    if instruction[5]:  # backward
                        wide = point and pos + 2 <= limit and is_pair_at(subject, pos)
                        pos += 2 if wide else 1
                    else:
                        wide = (
                            point and pos - 2 >= limit and is_pair_at(subject, pos - 2)
                        )
                        pos -= 2 if wide else 1
                    if pos != limit:
                        stack += (limit, pos, pc, GIVE_BACK)
                    pc += 1
                    break
                if tag == TAKE_MORE:
                    pc = stack.pop()
                    pos = stack.pop()
                    taken = stack.pop()
                    op, test, _, maximum, _, backward = code[pc]
                    if pos <= 0 if backward else pos >= length:
                        continue
                    if op == REPEAT_CHAR:
                        char = subject[pos - 1] if backward else subject[pos]
                    elif backward:
                        char = code_point_before(subject, pos)
                    else:
                        char = code_point_at(subject, pos)
                    if not test[char]:
                        continue
                    width = 2 if char > "\uffff" else 1
                    pos += -width if backward else width
                    taken += 1
                    if maximum is None or taken < maximum:
                        stack += (taken, pos, pc, TAKE_MORE)
                    pc += 1
                    break
                assert tag == BARRIER
                # The body of a lookaround has failed.
                looks.pop()
                look = code[stack.pop()]
                pos = stack.pop()
                if look[1]:  # negated, so this is success
                    pc = look[2]
                    break

    def _unwind(self, height: int) -> int:
        """Drop the entries above ``height``, undoing register changes."""
        stack = self.stack
        registers = self.registers
        dropped = 0
        while len(stack) > height:
            dropped += 1
            tag = stack.pop()
            if tag == RESTORE:
                slot = stack.pop()
                registers[slot] = stack.pop()
            elif tag == CHOICE or tag == BARRIER:
                del stack[-2:]
            else:
                del stack[-3:]
        return dropped

    def _backreference(self, instruction: tuple, pos: int) -> tuple[int, int]:
        """BackreferenceMatcher: the new position or -1, and the steps it cost."""
        _, groups, mapping, backward, code_points = instruction
        looked = 0  # many groups can share a name
        for group in groups:
            capture = self.registers[group]
            if capture is not None:
                break
            looked += 1
        else:
            return pos, looked >> 4
        subject = self.subject
        start, stop = capture
        size = stop - start
        end = pos - size if backward else pos + size
        if end < 0 or end > len(subject):
            return -1, looked >> 4
        low = min(pos, end)
        if mapping is None:
            if not subject.startswith(subject[start:stop], low):
                return -1, (looked + size) >> 4
            cost = (looked + size) >> 4
        else:
            # One character at a time, so that a long reference that differs
            # early does not cost its whole length.
            offset = 0
            while offset < size:
                if code_points:
                    first = code_point_at(subject, start + offset)
                    second = code_point_at(subject, low + offset)
                else:
                    first = subject[start + offset]
                    second = subject[low + offset]
                if first != second:
                    one = ord(first)
                    other = ord(second)
                    if mapping.get(one, one) != mapping.get(other, other):
                        return -1, offset + (looked >> 4)
                offset += 2 if first > "\uffff" else 1
            cost = size + (looked >> 4)  # a Python loop: a step for each
        # With u or v the input is code points: no match splits a pair.
        if code_points and is_pair_at(subject, end - 1):
            return -1, cost
        return end, cost

    def _strings(self, instruction: tuple, pos: int) -> tuple[list[int], int]:
        """Where a class with strings can end, in the order to try them.

        Also return the steps it cost: one for each character read, and a
        sixteenth for each compared.
        """
        _, by_length, lengths, test, empty, mapping, backward = instruction
        subject = self.subject
        longest = max(lengths[0] if lengths else 1, 1)
        codes: list[int] = []
        ends: list[int] = []
        at = pos
        while len(codes) < longest and (at > 0 if backward else at < len(subject)):
            if backward:
                char = code_point_before(subject, at)
                at -= 2 if char > "\uffff" else 1
            else:
                char = code_point_at(subject, at)
                at += 2 if char > "\uffff" else 1
            code = ord(char)
            codes.append(code if mapping is None else mapping.get(code, code))
            ends.append(at)
        found = []
        cost = len(codes)
        for size in lengths:
            if size <= len(codes):
                cost += size >> 4
                string = codes[:size]
                if backward:
                    string.reverse()
                if tuple(string) in by_length[size]:
                    found.append(ends[size - 1])
        if ends:
            first = (
                code_point_before(subject, pos)
                if backward
                else code_point_at(subject, pos)
            )
            if test[first]:
                found.append(ends[0])
        if empty:
            found.append(pos)
        return found, cost


_NEWLINES = frozenset("\n\r\u2028\u2029")
