"""SVG path-data parsing, independent of the renderer."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

_NUMBER = re.compile(r"[+-]?(?:(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)")
_ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7}


@dataclass(frozen=True, slots=True)
class SVGPath:
    """Absolute SVG commands and their numeric arguments, in source order."""

    commands: tuple[tuple[str, tuple[float, ...]], ...]


def parse_path(text: str, *, partial: bool = False) -> SVGPath | None:
    """Parse SVG path data; attributes retain complete segments on error."""
    pos = 0
    n = len(text)
    commands = []
    command = None
    x = y = start_x = start_y = 0.0
    first = True
    error = False
    while True:
        while pos < n and text[pos] in " \t\r\n\f":
            pos += 1
        if pos == n:
            break
        ch = text[pos]
        explicit = False
        if ch.isascii() and ch.isalpha():
            explicit = True
            command = ch
            pos += 1
            upper = ch.upper()
            if upper == "Z":
                if first:
                    error = True
                    break
                commands.append(("Z", ()))
                x, y = start_x, start_y
                command = None
                continue
            if upper not in _ARITY or (first and upper != "M"):
                error = True
                break
        elif command is None:
            error = True
            break
        upper = command.upper()
        args = []
        for i in range(_ARITY[upper]):
            while pos < n and text[pos] in " \t\r\n\f":
                pos += 1
            if pos < n and text[pos] == ",":
                if i == 0 and explicit:
                    error = True
                    break
                pos += 1
                while pos < n and text[pos] in " \t\r\n\f":
                    pos += 1
            if upper == "A" and i in (3, 4):
                if pos == n or text[pos] not in "01":
                    error = True
                    break
                args.append(float(text[pos]))
                pos += 1
            else:
                match = _NUMBER.match(text, pos)
                if match is None:
                    error = True
                    break
                number = float(match.group())
                if not math.isfinite(number) or (upper == "A" and i < 2 and number < 0):
                    error = True
                    break
                args.append(number)
                pos = match.end()
        if error:
            break
        if command.islower():
            if upper == "H":
                args[0] += x
            elif upper == "V":
                args[0] += y
            elif upper == "A":
                args[5] += x
                args[6] += y
            else:
                for i in range(0, len(args), 2):
                    args[i] += x
                    args[i + 1] += y
        if not all(math.isfinite(number) for number in args):
            error = True
            break
        if upper == "H":
            x = args[0]
        elif upper == "V":
            y = args[0]
        else:
            x, y = args[-2:]
        if upper == "M":
            start_x, start_y = x, y
            command = "l" if command.islower() else "L"
        commands.append((upper, tuple(args)))
        first = False
    if error and not partial:
        return None
    return SVGPath(tuple(commands)) if commands else None
