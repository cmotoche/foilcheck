"""Look for the numbers of an answer in a file, and tell a leak from a coincidence.

A leaked number is rarely a perfect copy: it may be rounded, written with an
exponent or as a percentage. A loose search finds those copies, but it also finds
chance matches in any large table. So every match is weighed against the numbers
around it: one that agrees to six digits in a short note means a lot, and one that
agrees to four digits among ten thousand similar values means nothing.
"""

from __future__ import annotations

import math
import re
import struct
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import NamedTuple

MIN_DIGITS = 4  # agreeing on fewer significant digits proves nothing
MAX_DIGITS = 12  # two computers can disagree on the digits after these
NEARBY = 500  # units of the last shared digit, on each side of the answer
YEARS = range(1900, 2101)

_END = r"(?=%|(?:[^\W\d_]{1,6}\d?)?\b)"  # a unit can touch the number: 69.42km2
_TOKEN = re.compile(rf"(?<![\w.])[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?{_END}")
_GROUPED = re.compile(rf"(?<![\w.,])\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?(?!,?\d){_END}")
_IN_BINARY = re.compile(rb"\d+\.\d+|\d{4,}")  # there, other text can touch a number


@dataclass(frozen=True)
class Answer:
    """One number to look for. `decimals` is how many of its decimals are reliable."""

    label: str
    value: float
    decimals: int

    @classmethod
    def read(cls, label: str, text: str) -> Answer | None:
        """None when the number would be found anywhere, because it has few digits or is a year."""
        value = float(text)
        if value == 0 or not math.isfinite(value) or value in YEARS:
            return None
        most = MAX_DIGITS - 1 - math.floor(math.log10(abs(value)))
        answer = cls(label, value, min(decimals_of(text), most))
        return answer if answer.decimals >= answer.coarsest else None

    @cached_property
    def coarsest(self) -> int:
        """The fewest decimals that are still recognisable."""
        return MIN_DIGITS - 1 - math.floor(math.log10(abs(self.value)))

    @cached_property
    def forms(self) -> list[Answer]:
        """The number itself and, for a fraction, the same number as a percentage."""
        if abs(self.value) >= 1:
            return [self]
        return [self, Answer(self.label, self.value * 100, self.decimals - 2)]


@dataclass(frozen=True)
class Matches:
    """The answers found in one file."""

    found: dict[str, str] = field(default_factory=dict)  # label -> how the file writes it
    chance: float = 1.0  # probability that coincidence alone explains them
    alone: dict[str, float] = field(default_factory=dict)  # the same, label by label

    def certain(self, chance: float) -> set[str]:
        """The labels that need no other match to be believed."""
        return {label for label, alone in self.alone.items() if alone < chance}


class _Evidence(NamedTuple):
    label: str
    match: str | None
    expected: float  # number of matches to expect by chance


def decimals_of(text: str) -> int:
    mantissa, _, exponent = text.lower().partition("e")
    return len(mantissa.partition(".")[2]) - int(exponent or 0)


def in_text(text: str, grouped: bool = True) -> list[str]:
    """Every number as it is written. `grouped` also reads 4,180 as one number."""
    text = text.replace("\u2212", "-")  # the minus sign of a typeset text
    tokens = _TOKEN.findall(text)
    return tokens + _GROUPED.findall(text) if grouped else tokens


def search(tokens: Iterable[str], answers: Sequence[Answer]) -> Matches:
    """Find answers among written numbers, whose digits say how exact they are."""
    plain = [(token.replace(",", ""), token) for token in tokens]
    values = sorted(float(number) for number, _ in plain)

    def slice_of(low: float, high: float) -> slice:
        return slice(bisect_left(values, low), bisect_right(values, high))

    def is_near(form: Answer) -> bool:
        unit = 10.0**-form.coarsest
        return bool(values[slice_of(form.value - unit, form.value + unit)])

    if not any(is_near(form) for answer in answers for form in answer.forms):
        return Matches()  # true of nearly every file, and quick to see

    numbers = sorted((float(number), decimals_of(number), token) for number, token in plain)
    evidence = []
    for answer in answers:
        for form in answer.forms:
            similar = [
                (value, token, min(decimals, form.decimals))
                for value, decimals, token in numbers[
                    slice_of(*sorted((form.value / 2, form.value * 2)))
                ]
                if decimals >= form.coarsest
            ]
            matches = [
                (shared, token)
                for value, token, shared in similar
                if abs(value - form.value) < 10.0**-shared * (1 - 1e-6)
            ]
            shared, match = max(matches, default=(form.coarsest, None))
            rivals = [value for value, _, digits in similar if digits >= shared]
            as_exact = sum(digits == shared for digits, _ in matches)
            expected = _expected(rivals, form.value, 10.0**-shared, as_exact)
            evidence.append(_Evidence(answer.label, match, expected))
    return _weigh(evidence)


def almost(token: str, answers: Sequence[Answer]) -> Answer | None:
    """The answer that a written number misses by a little, as after a typing slip.

    The answers must be sorted by value.
    """
    value, decimals = float(token), decimals_of(token)
    after = bisect_left(answers, value, key=lambda answer: answer.value)
    around = answers[max(after - 1, 0) : after + 1]
    close = [
        answer
        for answer in around
        if decimals >= answer.coarsest and abs(value / answer.value - 1) < 2e-3
    ]
    for answer in close:
        if abs(value - answer.value) < 10.0 ** -min(decimals, answer.decimals) * (1 - 1e-6):
            return None  # the same number, perhaps rounded
    return min(close, key=lambda answer: abs(value - answer.value), default=None)


def search_raw(content: bytes, answers: Sequence[Answer]) -> Matches:
    """Find answers in a binary file, as text or as raw numbers at any position.

    This is how pickles, SQLite tables, NumPy arrays and compiled Python files
    keep them.
    """
    results = [search((token.decode() for token in _IN_BINARY.findall(content)), answers)]
    for code, name, digits in (("d", "a raw 8-byte number", 12), ("f", "a raw 4-byte number", 6)):
        evidence = []
        for answer in answers:
            value = answer.value
            unit = max(10.0**-answer.decimals, abs(value) * 10.0**-digits)
            near = _raw_numbers(content, code, value - unit, value + unit)
            matches = [number for number in near if abs(number - value) < unit]
            by_accident = _in_random_bytes(len(content), code, value - unit, value + unit)
            rivals: list[float] = []
            if matches and by_accident < 1:  # else the match means nothing, and counting is slow
                around = NEARBY * unit
                rivals = list(_raw_numbers(content, code, value - around, value + around))
            expected = max(by_accident, _expected(rivals, value, unit, len(matches)))
            evidence.append(_Evidence(answer.label, name if matches else None, expected))
        results.append(_weigh(evidence))
    return min(results, key=lambda matches: matches.chance)


def _edges(code: str, low: float, high: float) -> list[bytes]:
    """Two values of the same sign as they are stored, the smaller one first."""
    try:
        return [struct.pack(f">{code}", edge) for edge in sorted((low, high), key=abs)]
    except OverflowError:  # too large to be stored in four bytes
        return []


def _in_random_bytes(size: int, code: str, low: float, high: float) -> float:
    """How many numbers between two values that many random bytes would hold."""
    if not (edges := _edges(code, low, high)):
        return 0.0
    first, last = (int.from_bytes(edge, "big") for edge in edges)
    return 2 * size * (last - first) / 256 ** len(edges[0])  # in either byte order


def _raw_numbers(content: bytes, code: str, low: float, high: float) -> Iterator[float]:
    """Raw numbers between two values of the same sign, found through their first bytes."""
    size = struct.calcsize(code)
    if not (edges := _edges(code, low, high)):
        return
    for length in (4, 3, 2):  # the longer the beginning, the fewer places have it
        first, last = (int.from_bytes(edge[:length], "big") for edge in edges)
        if last - first < 2:
            break
    low, high = sorted((low, high))
    for beginning in range(first, last + 1):
        big = beginning.to_bytes(length, "big")
        for order, pattern, shift in ((">", big, 0), ("<", big[::-1], size - length)):
            start = content.find(pattern, shift)
            while start != -1:
                if start - shift + size <= len(content):
                    (number,) = struct.unpack_from(order + code, content, start - shift)
                    if low <= number <= high:
                        yield number
                start = content.find(pattern, start + 1)


def _expected(rivals: Sequence[float], value: float, unit: float, matches: int) -> float:
    """How many of the numbers around a value would agree with it by chance.

    A match spans two units. The numbers are counted twice, close to the value and
    from half to twice its size, and the denser of the two counts is used.
    """
    close = sum(abs(rival - value) <= NEARBY * unit for rival in rivals) - matches
    wide = len(rivals) - matches + 1
    return max(2 * close / (2 * NEARBY), 2 * wide * unit / (1.5 * abs(value)))


def _weigh(evidence: Sequence[_Evidence]) -> Matches:
    """Judge each match next to the answers that are no easier to hit by chance."""
    found: dict[str, str] = {}
    alone: dict[str, float] = {}
    chance = 1.0
    for item in evidence:
        if item.match:
            peers = [other for other in evidence if other.expected <= item.expected]
            hits = len({other.label for other in peers if other.match})
            chance = min(chance, _at_least(hits, sum(other.expected for other in peers)))
            found[item.label] = item.match
            alone[item.label] = min(_at_least(1, item.expected), alone.get(item.label, 1.0))
    return Matches(found, chance, alone)


def _at_least(count: int, expected: float) -> float:
    """Poisson probability of `count` or more events when `expected` are expected."""

    def exactly(k: int) -> float:
        return math.exp(k * math.log(expected) - expected - math.lgamma(k + 1))

    if expected == 0:
        return 0.0
    if expected < 1e-3:
        return exactly(count)  # the difference below would round to zero
    return max(0.0, 1.0 - sum(exactly(k) for k in range(count)))
