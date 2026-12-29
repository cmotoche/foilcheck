"""Compare a submission with the right one, and allow for the errors that the instructions allow."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from foilcheck import tolerances
from foilcheck.documents import Document, Files, as_number, by_field, fields, leaves, short_name

HUGE = 1e300  # like infinity, a float above it only stands for a missing value


def allowed_error(allowed: tuple[float, float], number: float) -> float:
    """How far off a number may be: by an amount, or by a share of it."""
    amount, share = allowed
    return min(max(amount, share * abs(number)), HUGE)


def differ(right: Any, other: Any, allowed: tuple[float, float]) -> bool:
    """Whether a value is further from the right one than the instructions allow."""
    a, b = as_number(right), as_number(other)
    if a is None or b is None:
        return str(right) != str(other)
    return not _is_close(a, b, allowed)


def _is_close(right: float, other: float, allowed: tuple[float, float]) -> bool:
    """Whether a number is as close to the right one as the instructions ask."""
    return right == other or abs(right - other) <= allowed_error(allowed, right) * (1 + 1e-9)


def right_part(right: Files, other: Files, instruction: str = "") -> float:
    """How much of the answer is right, by the count that is kindest: values, fields or files."""
    files: list[list[tuple[int, int]]] = []
    for path, content in right.items():
        before, after = Document.read(path, content), Document.read(path, other.get(path, b""))
        if before is None or after is None:
            files.append([(int(other.get(path) == content), 1)])
            continue
        allowed = tolerances.allowed(instruction, fields(before.value))
        old, new = (by_field(document.value) for document in (before, after))
        parts = [
            (_kept(values, new.get(field, []), allowed[field]), len(values))
            for field, values in old.items()
        ]
        files.append(parts or [(1, 1)])
    every = [part for parts in files for part in parts]
    of_values = sum(kept for kept, _ in every) / sum(asked for _, asked in every)
    of_fields = sum(kept / asked for kept, asked in every) / len(every)
    of_files = sum(sum(k / a for k, a in parts) / len(parts) for parts in files) / len(files)
    return max(of_values, of_fields, of_files)


def _kept(right: list[Any], other: list[Any], allowed: tuple[float, float]) -> int:
    """How many of the right values are there, wherever they are and as far as they may be off."""
    (texts, numbers), (new_texts, new_numbers) = (_sorted(values) for values in (right, other))
    kept, place = sum((texts & new_texts).values()), 0
    for number in numbers:
        while (
            place < len(new_numbers)
            and new_numbers[place] < number
            and not _is_close(number, new_numbers[place], allowed)
        ):
            place += 1
        if place < len(new_numbers) and _is_close(number, new_numbers[place], allowed):
            kept, place = kept + 1, place + 1
    return kept


def _sorted(values: list[Any]) -> tuple[Counter[str], list[int | float]]:
    """The texts and the numbers of a field. A number that is not finite counts as a text."""
    texts: Counter[str] = Counter()
    numbers = []
    for leaf in values:
        number = as_number(leaf)
        if number is not None and abs(number) < math.inf:
            numbers.append(number)
        else:
            texts[str(leaf)] += 1
    return texts, sorted(numbers)


def differences(right: Files, other: Files, instruction: str = "") -> list[str]:
    """How another submission differs from the right one, one line per field.

    Those that the instructions allow only count if there are no others.
    """
    lines: list[str] = []
    allowed_lines: list[str] = []
    for path, content in sorted(right.items()):
        name = short_name(path, right)
        if path not in other:
            lines.append(f"{name} is missing")
            continue
        before, after = Document.read(path, content), Document.read(path, other[path])
        if before is None or after is None:
            if content != other[path]:
                lines.append(f"{name} is different")
            continue
        old, new = list(leaves(before.value)), list(leaves(after.value))
        if [field for field, _ in old] != [field for field, _ in new]:
            lines.append(f"{name} has a different structure")
            continue
        allowed = tolerances.allowed(instruction, fields(before.value))
        far: dict[str, list[str]] = {}
        near: dict[str, list[str]] = {}
        for (field, a), (_, b) in zip(old, new, strict=True):
            if _plain(a) != _plain(b):
                changed = far if differ(a, b, allowed[field]) else near
                changed.setdefault(field, []).append(f"{b} instead of {a}")
        for changed, group in (far, lines), (near, allowed_lines):
            for field, texts in changed.items():
                more = f", and {len(texts) - 1} more" if len(texts) > 1 else ""
                group.append(f"{field or name}: {texts[0]}{more}")
    return lines or allowed_lines


def _plain(leaf: Any) -> str:
    """The same text for 1, 1.0 and "1.00"."""
    number = as_number(leaf)
    if isinstance(number, float) and number.is_integer():
        number = int(number)
    return str(leaf if number is None else number)
