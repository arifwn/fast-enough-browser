"""Parse SVG transform attributes into CSS transform syntax."""

from __future__ import annotations

import math
import re

_NUMBER = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z]+")
_COUNTS = {
    "matrix": (6,),
    "translate": (1, 2),
    "scale": (1, 2),
    "rotate": (1, 3),
    "skewX": (1,),
    "skewY": (1,),
}


def transform_css(text: str) -> str | None:
    pos = 0
    n = len(text)
    result = []
    while True:
        while pos < n and text[pos] in " \t\r\n\f":
            pos += 1
        if pos == n:
            return " ".join(result) if result else None
        if text[pos] == "," and result:
            pos += 1
            while pos < n and text[pos] in " \t\r\n\f":
                pos += 1
        match = _NAME.match(text, pos)
        if match is None or match.group() not in _COUNTS:
            return None
        name = match.group()
        pos = match.end()
        while pos < n and text[pos] in " \t\r\n\f":
            pos += 1
        if pos == n or text[pos] != "(":
            return None
        pos += 1
        args = []
        while True:
            begin = pos
            while pos < n and text[pos] in " \t\r\n\f":
                pos += 1
            separated = pos > begin
            if pos < n and text[pos] == ")":
                pos += 1
                break
            if args and pos < n and text[pos] == ",":
                pos += 1
                while pos < n and text[pos] in " \t\r\n\f":
                    pos += 1
            elif args and not separated:
                return None
            match = _NUMBER.match(text, pos)
            if match is None or not math.isfinite(float(match.group())):
                return None
            args.append(match.group())
            pos = match.end()
        if len(args) not in _COUNTS[name]:
            return None
        if name == "rotate" and len(args) == 3:
            angle, x, y = args
            result.extend(
                (
                    f"translate({x}px, {y}px)",
                    f"rotate({angle}deg)",
                    f"translate({-float(x)}px, {-float(y)}px)",
                )
            )
        elif name == "translate":
            result.append("translate(" + ", ".join(arg + "px" for arg in args) + ")")
        elif name in ("rotate", "skewX", "skewY"):
            result.append(f"{name}({args[0]}deg)")
        else:
            result.append(name + "(" + ", ".join(args) + ")")
