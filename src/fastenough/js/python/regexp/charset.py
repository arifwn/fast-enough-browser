"""Sets of code points (or code units) as sorted, disjoint, inclusive ranges."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable

__all__ = ["CharSet"]


class CharSet:
    """An immutable set of integers, stored as ranges."""

    __slots__ = ("_highs", "_lows")

    def __init__(self, ranges: Iterable[tuple[int, int]] = ()) -> None:
        lows: list[int] = []
        highs: list[int] = []
        for low, high in sorted(ranges):
            if highs and low <= highs[-1] + 1:
                highs[-1] = max(highs[-1], high)
            else:
                lows.append(low)
                highs.append(high)
        self._lows = lows
        self._highs = highs

    def __contains__(self, code: int) -> bool:
        i = bisect_right(self._lows, code) - 1
        return i >= 0 and code <= self._highs[i]

    def __bool__(self) -> bool:
        return bool(self._lows)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CharSet):
            return NotImplemented
        return self._lows == other._lows and self._highs == other._highs

    def __hash__(self) -> int:
        return hash((tuple(self._lows), tuple(self._highs)))

    def ranges(self) -> list[tuple[int, int]]:
        return list(zip(self._lows, self._highs, strict=True))

    def __len__(self) -> int:
        """The number of ranges (not of members)."""
        return len(self._lows)

    def union(self, *others: CharSet) -> CharSet:
        ranges = self.ranges()
        for other in others:
            ranges.extend(other.ranges())
        return CharSet(ranges)

    def complement(self, maximum: int) -> CharSet:
        """The integers from 0 to ``maximum`` that are not members."""
        result = []
        start = 0
        for low, high in self.ranges():
            if low > maximum:
                break
            if low > start:
                result.append((start, low - 1))
            start = high + 1
        if start <= maximum:
            result.append((start, maximum))
        return CharSet(result)

    def intersection(self, other: CharSet) -> CharSet:
        result = []
        mine = self.ranges()
        theirs = other.ranges()
        i = j = 0
        while i < len(mine) and j < len(theirs):
            low = max(mine[i][0], theirs[j][0])
            high = min(mine[i][1], theirs[j][1])
            if low <= high:
                result.append((low, high))
            if mine[i][1] < theirs[j][1]:
                i += 1
            else:
                j += 1
        return CharSet(result)

    def difference(self, other: CharSet) -> CharSet:
        return self.intersection(other.complement(0x10FFFF))

    def map(self, mapping: dict[int, int]) -> CharSet:
        """The set of ``mapping.get(c, c)`` for every member ``c``.

        The work is proportional to the size of ``mapping``, not of the set.
        """
        moved = [(c, to) for c, to in mapping.items() if c in self]
        if not moved:
            return self
        removed = CharSet((c, c) for c, _ in moved)
        added = CharSet((to, to) for _, to in moved)
        return self.difference(removed).union(added)
