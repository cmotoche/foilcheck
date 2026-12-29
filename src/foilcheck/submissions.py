"""Turn one right submission into wrong ones, and into rewritten copies of itself."""

from __future__ import annotations

import csv
import json
import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, ROUND_UP, Context, Decimal
from functools import partial
from typing import Any

from foilcheck import tolerances
from foilcheck.compare import HUGE, allowed_error, differ
from foilcheck.documents import (
    MAX_LENGTH,
    Document,
    Files,
    as_number,
    by_field,
    change,
    change_by_field,
    documents,
    fields,
    leaves,
    short_name,
)
from foilcheck.numbers import decimals_of
from foilcheck.report import listed
from foilcheck.wording import mentions, place, sentences, wants_a_score, wants_an_order

MAX_FIELDS = 12  # per file, so that a wide table does not turn into a hundred runs
MAX_FILES = 12
MAX_LISTS = 3  # lists of names, per file
MAX_ROUNDED = 10  # digits; a number with more was not rounded

_ROUNDING = r"round|decimal|digit"
_OPTIONAL = re.compile(r"\b(?:optional(?:ly)?|omit(?:s|ted)?|left out|if (?:any|known))\b", re.I)
_ALLOWED = "The instructions allow an error this large. Is that much meant?"
# Rejecting one of these rewritten forms is only worth a note when the instructions may
# rule it out, because they speak of such things, or when the form is unusual anyway.
_RULED_OUT = {
    "JSON on one line": r"indent|pretty|compact|(one|single) line",
    "JSON keys in another order": r"\b(order|sort)",
    "JSON lists in reverse order": r"\b(path|route|tour|sequence|steps?|chain|schedule|timeline"
    r"|moves|top|first|last|next|before|after)\b",
    "Windows line endings": r"line ending|newline|\b(CR)?LF\b",
    "no newline at the end": r"line ending|newline",
    "every value in quotes": r"quot",
    "a byte-order mark at the start": r"",
    "a space after each comma": r"",
    "numbers like 1.5E-1": r"",
    "numbers off by a trillionth": rf"{_ROUNDING}|exact",
    "numbers off by half of what the instructions allow": r"\b(add|sum)s? (up )?to\b",
}


@dataclass(frozen=True)
class Case:
    """One submission to grade, and what it means if the grader gets it wrong."""

    name: str
    files: Files
    lesson: str
    should_pass: bool = False
    minor: bool = False  # not worth more than a note
    small: bool = False  # one field or row, which may cost as little as the grader wants
    field: str = ""  # the only one that is wrong
    path: str = ""  # the only file that is different, or that is missing


def _replaced(value: Any, field: str | None, column: Iterable[Any]) -> Any:
    """A copy with other values in one field, in the order in which `leaves` gives them."""
    new = iter(column)
    return change(value, lambda _: next(new), only=field)


def _numbers(edit: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Lift a change of numbers to a change of leaves. Text stays text."""

    def apply(leaf: Any) -> Any:
        number = as_number(leaf)
        if number is None:
            return leaf
        return str(edit(number)) if isinstance(leaf, str) else edit(number)

    return apply


class Column:
    """All the values of one field, to make wrong ones that look right."""

    def __init__(
        self, values: list[Any], allowed: tuple[float, float] = (0, 0), sure: bool = False
    ):
        self.values = values
        numbers = [number for leaf in values if (number := as_number(leaf)) is not None]
        whole = [number for number in numbers if isinstance(number, int)]
        self.labels = sorted(set(whole)) if len(set(whole)) < len(whole) else []
        # Among numbers, a text only says that one is missing. The later of two equals comes first.
        known = [
            leaf
            for leaf in reversed(values)
            if (as_number(leaf) is not None if numbers else isinstance(leaf, str | bool))
        ]
        self.counts = Counter(known)
        self.samples = [leaf for leaf, _ in self.counts.most_common(2)]
        self.allowed = allowed if numbers else (0, 0)
        size = max((abs(number) for number in numbers if abs(number) < HUGE), default=0) or 1
        self.step = 0.4 * size
        # Where the instructions allow an error like that, a wrong value has to be further off.
        error = self.error(size)
        self.is_allowed = error >= self.step
        self.leap = 10 * error if self.is_allowed else self.step
        self.has_a_margin = sure and 0 < 10 * error < self.step
        self.far_side = ""
        if any(numbers) and not self.labels:
            self.far_side = "high" if min(numbers) >= 0 else "low" if max(numbers) <= 0 else ""

    def error(self, leaf: Any) -> float:
        """How far off a value may be."""
        return allowed_error(self.allowed, as_number(leaf) or 0)

    def differ(self, leaf: Any, other: Any) -> bool:
        return differ(leaf, other, self.allowed)

    def other(self, leaf: Any, by: float, away: bool = False) -> Any:
        """A wrong value that looks right: a word or label of the column, or a number close by.

        A number moves towards zero if there is room, or else `away` from it.
        """
        if isinstance(leaf, bool):
            return not leaf
        number = as_number(leaf)
        if number is None:
            unlike = [sample for sample in self.samples if sample != leaf]
            return unlike[0] if unlike else "right" if leaf == "wrong" else "wrong"
        if isinstance(number, int):
            by = int(by) + 1
            if (label := self._label(number, by)) is not None:
                return type(leaf)(label)
        if not abs(number) < HUGE:
            return type(leaf)(by)
        is_up = number >= 0 if away else number < by
        return _moved(leaf, by if is_up else -by, _places(leaf, by), ROUND_UP)

    def _label(self, number: int, by: int) -> int | None:
        """The closest label that is wrong enough, unless it is much further off."""
        below = bisect_right(self.labels, number - by) - 1
        above = bisect_left(self.labels, number + by)
        near = [self.labels[n] for n in (below, above) if 0 <= n < len(self.labels)]
        near = [label for label in near if abs(label - number) <= 2 * by]
        return min(near, key=lambda label: abs(label - number), default=None)

    def spoiled(self, by: float, away: bool = False) -> list[Any]:
        """The column with wrong values, except for one."""
        return self._but_one([self.other(leaf, by, away) for leaf in self.values])

    def beyond(self, times: float) -> list[Any]:
        """The same with an error that is so many times the one that the instructions allow."""
        return self._but_one(
            [self.other(leaf, times * self.error(leaf) or self.step) for leaf in self.values]
        )

    def _but_one(self, found: list[Any]) -> list[Any]:
        """These values, except for the last one of the most common kind, which stays right.

        The same change in all of them might still be right: groups with other numbers are
        the same groups. So might the same values in another order.
        """
        if len(found) == 1:
            return found
        texts = [str(leaf) for leaf in self.values]
        [(common, _)] = Counter(reversed(texts)).most_common(1)
        kept = max(n for n, text in enumerate(texts) if text == common)
        found[kept] = self.values[kept]
        changed = [n for n, leaf in enumerate(found) if str(leaf) != texts[n]]
        if changed and sorted(map(str, found)) == sorted(texts):
            found[changed[-1]] = self.values[changed[-1]]
        return found

    def flat(self, by: float) -> list[Any]:
        """The same wrong value everywhere."""
        [(common, _)] = self.counts.most_common(1)
        return [self.other(common, by)] * len(self.values)


def _places(leaf: Any, by: float) -> int:
    """Enough decimals for a number like this one to show a change like that."""
    if isinstance(as_number(leaf), int):
        return 0
    return max(0, decimals_of(str(leaf).strip()), -math.floor(math.log10(by)))


def _moved(leaf: Any, by: float, places: int, rounding: str) -> Any:
    """A number moved by an error that is rounded to so many decimals."""
    error = Decimal(f"{by:.12g}").scaleb(places).to_integral_value(rounding).scaleb(-places)
    return type(leaf)(Context(prec=2 * MAX_LENGTH).add(Decimal(str(leaf).strip()), error))


def _values(value: Any, instruction: str) -> dict[str, list[Any]] | dict[None, list[Any]]:
    """The values of each field.

    If a score decides, an object with one key per item is a single field, called None.
    The instructions do not name such keys, as they would name the fields of a report.
    """
    found = by_field(value)
    if isinstance(value, dict) and wants_a_score(instruction):
        items = [name for name in found if _last(name) not in instruction]
        if len(items) > MAX_FIELDS and all(len(values) == 1 for values in found.values()):
            return {None: [values[0] for values in found.values()]}
    return found


def _columns(value: Any, instruction: str) -> dict[str | None, Column]:
    found = _values(value, instruction)
    names = [field or "" for field in found]
    allowed = tolerances.allowed(instruction, names)
    sure = tolerances.allowed(instruction, names, sure=True)
    return {
        field: Column(values, allowed[name], any(sure[name]))
        for (field, values), name in zip(found.items(), names, strict=True)
    }


def wrong(document: Document, instruction: str = "") -> Iterator[Case]:
    """Submissions that no grader should accept."""

    def write(changed: Any) -> Files:
        return {document.path: document.write(changed)}

    empty = {document.path: b""}
    yield Case("an empty file", empty, "The grader accepts a file with nothing in it.")

    value = document.value
    if document.kind == "table" and value:
        lesson = "A check that loops over the submitted rows passes when there are none."
        yield Case("the header without any rows", write([]), lesson)
    elif document.kind == "json" and value:
        name = f"an empty JSON {'list' if isinstance(value, list) else 'object'}"
        lesson = "The right file name and valid JSON are enough to pass."
        yield Case(name, write([] if isinstance(value, list) else {}), lesson)

    columns = _columns(value, instruction)
    numbers = [number for _, leaf in leaves(value) if (number := as_number(leaf)) is not None]
    if any(numbers):
        zeros = change(value, _numbers(lambda number: type(number)(0)))
        close = not any(
            as_number(leaf) is not None and column.differ(leaf, 0)
            for column in columns.values()
            for leaf in column.values
        )
        lesson = _ALLOWED if close else "The right format is enough to pass."
        yield Case("every number set to 0", write(zeros), lesson, minor=close)
    if numbers:
        # Counts stay as they are when there are decimals, to keep the trap believable.
        keep = int if any(isinstance(number, float) for number in numbers) else ()
        to_nan = _numbers(lambda number: number if isinstance(number, keep) else float("nan"))
        lesson = "NaN is never greater than a tolerance, so `not abs(x - y) > tol` accepts it."
        yield Case("every number set to NaN", write(change(value, to_nan)), lesson)

    several = len(columns) > 1
    rest_right = ", the rest right" if several else ""
    for field, column in list(columns.items())[:MAX_FIELDS]:
        name = field or "the value"
        for damage, values, lesson, minor in _wrong_columns(name, column, instruction):
            files = write(_replaced(value, field, values))
            yield Case(damage + rest_right, files, lesson, minor=minor, small=several, field=name)

    for name in _names_to_leave_out(document):
        files = {document.path: document.without(name)}
        lesson = f"The grader only checks {name} when it is there."
        minor = any(mentions(text, _last(name)) for text in _sentences_with(_OPTIONAL, instruction))
        if minor:
            lesson += "\nOnly a note, because the instructions may call it optional."
        case = Case(
            f"{name} missing, the rest right", files, lesson, minor=minor, small=True, field=name
        )
        yield _unless_a_score(case, instruction)
    for field, names in list(_lists_of_names(value))[:MAX_LISTS]:
        everything = (
            "The grader ignores names that nobody asked for, so a list of everything passes."
        )
        for what, changed, lesson in (
            ("missing", names[:-1], "The grader accepts a missing name."),
            ("too many", [*names, _another(names[-1], 0)], everything),
        ):
            files = write(_with_list(value, names, changed))
            name = f"one name {what}{f' in {field}' if field else ''}"
            case = Case(name, files, lesson, small=True, field=field)
            yield _unless_a_score(case, instruction)

    for name, changed, lesson, small in _wrong_rows(document, instruction):
        yield _unless_a_score(Case(name, write(changed), lesson, small=small), instruction)
    if wants_an_order(instruction):  # but it may be the order of something else
        name = f"{_lists(document)} in the opposite order"
        lesson = "The instructions speak of an order, and the grader does not check it."
        yield Case(name, write(_reversed_lists(value)), lesson, minor=True)


def _wrong_columns(
    name: str, column: Column, instruction: str
) -> Iterator[tuple[str, list[Any], str, bool]]:
    """Name, values, lesson and weight of the damage to try in a column, the largest first."""
    lesson = f"The grader does not check {name}, or accepts a value far from the right one."
    if len(column.counts) > 1 and wants_a_score(instruction):
        # A score of ranks or groups does not change when all the values move alike.
        lesson = f"The grader does not check {name}, or one value for everything is enough."
        yield f"{name} always the same", column.flat(column.leap), lesson, False
    elif column.is_allowed:
        yield f"{name} wrong", column.spoiled(column.step), _ALLOWED, True
        yield f"{name} very wrong", column.spoiled(column.leap), lesson, False
    else:
        yield f"{name} wrong", column.spoiled(column.step), lesson, False
        if column.far_side:
            why = f"The grader only checks {name} in one direction."
            yield f"{name} too {column.far_side}", column.spoiled(column.step, True), why, False
        if column.has_a_margin:
            why = "The grader allows more than the instructions say."
            what = f"{name} off by ten times what the instructions allow"
            yield what, column.beyond(10), why, False
    if all(isinstance(leaf, str) and as_number(leaf) is None for leaf in column.values):
        why = "A search for the right text also accepts a list of all the options."
        # It does no harm if nobody can guess the text.
        known = all(leaf.lower() in instruction.lower() for leaf in column.values)
        yield f"{name} inside a denial", [f"not {leaf}" for leaf in column.values], why, not known


def _unless_a_score(case: Case, instruction: str) -> Case:
    """One bad row may be fine if the answer only has to reach a score as a whole."""
    if not (goal := wants_a_score(instruction)):
        return case
    why = f'{case.lesson}\nOnly a note, because the instructions ask for a score: "{goal}"'
    return replace(case, lesson=why, minor=True)


def _names_to_leave_out(document: Document) -> list[str]:
    """The columns or keys to try without, but not those that say which row is which."""
    if len(document.columns) == 1:
        return []
    names = [name for name in document.columns if any(row[name] for row in document.value)]
    key = _key(document.rows) if document.rows else []
    found = names or dict.fromkeys(_all_names(document.value))
    return [name for name in found if _last(name) not in key][:MAX_FIELDS]


def _all_names(value: Any, field: tuple[str, ...] = ()) -> Iterator[str]:
    """The keys of all objects but the largest, whose keys are data like names of towns."""
    if isinstance(value, dict) and len(value) <= MAX_FIELDS:
        for key, item in value.items():
            # No key says as much as one without a value.
            if any(leaf is not None and leaf != "" for _, leaf in leaves(item)):
                yield ".".join((*field, key))
                yield from _all_names(item, (*field, key))
    elif isinstance(value, list):
        for item in value:
            yield from _all_names(item, field)


def _sentences_with(words: re.Pattern, text: str) -> list[str]:
    return [found for part in sentences(text) for found in part if words.search(found)]


def _lists_of_names(value: Any, field: str = "") -> Iterator[tuple[str, list[str]]]:
    """The lists of two or more different words, which say what belongs to a group."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _lists_of_names(item, f"{field}.{key}" if field else key)
    elif isinstance(value, list):
        words = {item for item in value if isinstance(item, str) and as_number(item) is None}
        if 1 < len(value) == len(words):
            yield field, value


def _key(rows: list[dict]) -> list[str]:
    """The first columns that together tell the rows apart, such as a name or a date."""

    def measured(name: str) -> bool:
        return any(
            isinstance(cell, float | str) and isinstance(as_number(cell), float)
            for cell in (row.get(name) for row in rows)
        )

    names = list(rows[0])
    if any(isinstance(cell, str) and as_number(cell) is None for cell in rows[0].values()):
        names.sort(key=measured)  # a name says more than the measurement in front of it
    for count in range(1, len(names)):
        if len({str([row.get(name) for name in names[:count]]) for row in rows}) == len(rows):
            return names[:count]
    return []


def _wrong_rows(document: Document, instruction: str) -> Iterator[tuple[str, Any, str, bool]]:
    """Name, value and lesson of the damage to try in the rows, and whether it is a small one."""
    if not (rows := document.rows):
        return
    key = _key(rows)
    columns = _columns(rows, instruction)

    def rest(row: dict) -> dict:
        return {name: item for name, item in row.items() if name not in key}

    def spoiled(row: dict) -> dict:
        """The same row with wrong values, but still about the same thing."""
        numeric = {name for name, leaf in leaves(rest(row)) if as_number(leaf) is not None}

        def edit(name: str, leaf: Any) -> Any:
            is_kept = numeric and name not in numeric
            return leaf if is_kept else columns[name].other(leaf, columns[name].leap)

        return row | change_by_field(rest(row), edit)

    def one_more() -> dict:
        """A row about something that nobody asked for."""
        extra = dict(rows[-1])
        for name in [name for name in key if name in extra] or list(extra):
            cells = [as_number(leaf) for row in rows for _, leaf in leaves(row.get(name))]
            largest = max((n for n in cells if n is not None and abs(n) < HUGE), default=0)
            extra[name] = change(extra[name], partial(_another, largest=largest))
        return extra

    first, last = spoiled(rows[0]), spoiled(rows[-1])
    ignored = "The grader ignores rows that nobody asked for, so a list of everything passes."
    hedge = "The grader accepts two answers for the same row, so a submission can hedge."
    for name, changed, lesson in (
        ("last row wrong, the rest right", [*rows[:-1], last], "The grader accepts a wrong row."),
        ("last row missing", rows[:-1], "The grader accepts a missing row."),
        ("one row too many", [*rows, one_more()], ignored),
        ("first row twice, wrong and then right", [first, *rows], hedge),
        ("first row twice, right and then wrong", [rows[0], first, *rows[1:]], hedge),
    ):
        yield name, _with_list(document.value, rows, changed), lesson, True

    # Every row gets the values of the next one, and keeps its own name.
    moved = [
        {name: item if name in key else other.get(name, item) for name, item in row.items()}
        for row, other in zip(rows, rows[1:] + rows[:1], strict=True)
    ]
    before, after = (leaves([rest(row) for row in table]) for table in (rows, moved))
    pairs = zip(before, after, strict=False)
    if key and any(columns[name].differ(old, new) for (name, old), (_, new) in pairs):
        lesson = "The grader does not check which row a value belongs to."
        changed = _with_list(document.value, rows, moved)
        yield "right values in the wrong rows", changed, lesson, False


def _another(leaf: Any, largest: float) -> Any:
    """A name that no row has yet: `Oslo-2`, or a number larger than all the others."""
    number = as_number(leaf)
    new = f"{leaf}-2" if number is None else type(number)(largest + 1)
    return str(new) if isinstance(leaf, str) else new


def _with_list(value: Any, old: list, new: list) -> Any:
    """A copy with other items in one of its lists."""

    def walk(item: Any) -> Any:
        if item is old:
            return new
        if isinstance(item, dict):
            return {key: walk(inner) for key, inner in item.items()}
        return [walk(inner) for inner in item] if isinstance(item, list) else item

    return walk(value)


def rewritten(document: Document, instruction: str, copied: Collection[str] = ()) -> Iterator[Case]:
    """The same answer written in another way, or with an error that is allowed."""
    same = "The same answer is rejected. Accept it, or rule it out in the instructions."
    half = "The grader allows less than the instructions say."
    forms = [(name, content, same) for name, content in _other_forms(document, instruction, copied)]
    moved = document.write(_within_the_margins(document, instruction))
    forms.append(("numbers off by half of what the instructions allow", moved, half))
    for name, content, lesson in forms:
        topic = rf"byte[- ]for[- ]byte|{_RULED_OUT.get(name, '$^')}"
        minor = re.search(topic, instruction, re.I) is not None
        yield Case(name, {document.path: content}, lesson, should_pass=True, minor=minor)


def _other_forms(
    document: Document, instruction: str, copied: Collection[str]
) -> Iterator[tuple[str, bytes]]:
    value, write = document.value, document.write
    if document.kind == "json":
        yield "JSON on one line", json.dumps(value, separators=(",", ":")).encode()
        yield "JSON keys in another order", write(_reversed_keys(value))
    elif document.kind == "table":
        yield "Windows line endings", write(value, lineterminator="\r\n")
        if document.delimiter != "\t":  # a quote is a character like any other there
            yield "every value in quotes", write(value, quoting=csv.QUOTE_ALL)
        yield "no newline at the end", write(value).rstrip(b"\n")
        yield "a byte-order mark at the start", b"\xef\xbb\xbf" + write(value)
        if document.delimiter == "," and len(document.columns) > 1:
            rows = [document.columns, *(row.values() for row in value)]
            lines = [", ".join(map(_quoted, row)) + "\n" for row in rows]
            yield "a space after each comma", "".join(lines).encode()
    else:
        yield "no newline at the end", str(value).encode()
    if not wants_an_order(instruction):
        yield f"{_lists(document)} in reverse order", write(_reversed_lists(value, instruction))
    yield "numbers like 1.5E-1", _with_exponents(document)
    names = _key(document.rows) if document.rows else []

    def nearly(field: str, leaf: Any) -> Any:
        stays = _last(field) in names or str(leaf).strip() in copied
        return leaf if stays else _nearly(leaf)

    yield "numbers off by a trillionth", write(change_by_field(value, nearly))


def _nearly(leaf: Any) -> Any:
    """Two right programs rarely print the same last digits. A rounded number stays."""
    number = as_number(leaf)
    if not isinstance(number, float) or not _is_long(leaf):
        return leaf
    return type(leaf)(number * (1 - 1e-12))


def _is_long(leaf: Any) -> bool:
    return len(Decimal(str(leaf).strip()).as_tuple().digits) > MAX_ROUNDED


def long_numbers(files: Files) -> set[str]:
    """The numbers of an answer that were worked out, or copied from the input."""
    return {
        str(leaf).strip()
        for _, document in documents(files)
        for _, leaf in leaves(document.value)
        if isinstance(as_number(leaf), float) and _is_long(leaf)
    }


def _within_the_margins(document: Document, instruction: str) -> Any:
    """The same answer with up to half of the error that the instructions allow."""
    names = _key(document.rows) if document.rows else []
    margins = tolerances.allowed(instruction, fields(document.value), sure=True)
    moved = {
        field: _with_errors(values, margins[field], instruction)
        for field, values in by_field(document.value).items()
        if any(margins[field]) and _last(field) not in names
    }
    return change_by_field(
        document.value, lambda field, leaf: next(moved[field]) if field in moved else leaf
    )


def _with_errors(
    values: list[Any], allowed: tuple[float, float], instruction: str
) -> Iterator[Any]:
    """The values of a field, each a bit off, in the same order and with the same sign."""
    amount, share = allowed
    error, moved = amount / 2, list(values)
    numbers = {
        n: number
        for n, leaf in enumerate(values)
        if (number := as_number(leaf)) is not None and abs(number) < HUGE
    }
    lowest, highest = min(numbers.values(), default=0), max(numbers.values(), default=0)
    mean = sum(numbers.values()) / (len(numbers) or 1)
    furthest = max(highest - mean, mean - lowest)
    is_down = lowest > error or (lowest < 0 and -error <= highest <= 0)
    is_whole = all(isinstance(number, int) for number in numbers.values())
    texts = {n: str(values[n]).strip() for n in numbers}
    decimals = max(map(decimals_of, texts.values()), default=0)
    is_rounded = is_whole or re.search(_ROUNDING, instruction, re.I) is not None
    for n, number in numbers.items():
        if share * max(highest, -lowest) > amount:
            by = number / (1 + share / 2) - number
        elif furthest > amount:
            by = error * (mean - number) / furthest  # closer together, so the sum is the same
        else:
            by = -error if is_down else error
        if by and not mentions(instruction, texts[n]):  # because they may give a number
            places = decimals if is_rounded else max(decimals, 6 - math.floor(math.log10(abs(by))))
            leaf = values[n] if is_whole or isinstance(values[n], str) else float(values[n])
            moved[n] = _moved(leaf, by, max(places, 0), ROUND_DOWN)
    return iter(moved)


def _last(field: str) -> str:
    """The name of a field without those of the objects around it."""
    return field.rpartition(".")[2]


def _quoted(cell: str) -> str:
    """A cell of a CSV file, in quotes only if it needs them."""
    return '"' + cell.replace('"', '""') + '"' if re.search(r'[,"\r\n]', cell) else cell


def _reversed_keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _reversed_keys(value[key]) for key in reversed(value)}
    return [_reversed_keys(item) for item in value] if isinstance(value, list) else value


def _lists(document: Document) -> str:
    return "rows" if document.kind == "table" else "JSON lists"


def _reversed_lists(value: Any, instruction: str | None = None) -> Any:
    """The same lists, last item first. With instructions, only those that may be in any order."""
    nearby = [] if instruction is None else list(_lists_of(value))
    # A list of names stays as it is if another list has a value for each of them.
    fixed = {len(items) for items in nearby if not _is_free(items, instruction or "")}

    def walk(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: walk(inner) for key, inner in item.items()}
        if not isinstance(item, list):
            return item
        is_turned = instruction is None or (len(item) not in fixed and _is_free(item, instruction))
        return [
            _reversed_lists(inner, instruction) for inner in (item[::-1] if is_turned else item)
        ]

    return walk(value)


def _lists_of(value: Any) -> Iterator[list]:
    """The lists in an object and in the objects that it holds, but not those within lists."""
    if isinstance(value, list):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _lists_of(item)


def _is_free(items: list[Any], instruction: str) -> bool:
    """Whether a list seems to be a set of names or records, which has no order of its own."""
    if not any(all(isinstance(item, kind) for item in items) for kind in (str, dict)):
        return False
    if len(set(map(str, items))) < len(items):
        return False  # the place of a label that repeats may say what it is about
    names = [
        next(
            (leaf for _, leaf in leaves(item) if isinstance(leaf, str) and as_number(leaf) is None),
            "",
        )
        for item in items
    ]
    # The instructions may list the same names in the same order.
    places = [place(instruction, name) for name in dict.fromkeys(names)]
    return len(places) < 2 or -1 in places or places != sorted(places)


def _with_exponents(document: Document) -> bytes:
    text_stays = document.kind == "json"  # "3.10" may be a version there

    def edit(leaf: Any) -> Any:
        if not isinstance(as_number(leaf), float) or (text_stays and isinstance(leaf, str)):
            return leaf
        text = f"{Decimal(str(leaf).strip()):E}"
        return text if isinstance(leaf, str) else f"\0{text}"

    written = document.write(change(document.value, edit)).decode()
    return re.sub(r'"\\u0000([^"]+)"', r"\1", written).encode()  # JSON would write 0.15 again


def _cases(
    path: str, content: bytes, instruction: str, copied: Collection[str] = ()
) -> Iterator[Case]:
    """Everything to try with one file. A change that changes nothing is left out."""
    document = Document.read(path, content)
    if document is None:
        if content:
            yield Case("an empty file", {path: b""}, "The grader does not look inside.")
        return
    seen = {document.write(document.value)}
    for case in [*wrong(document, instruction), *rewritten(document, instruction, copied)]:
        if case.files[path] not in seen:
            seen.add(case.files[path])
            yield case


def derive(
    files: Files, instruction: str, named: Collection[str] = (), copied: Collection[str] = ()
) -> list[Case]:
    """Every wrong and every rewritten submission that these right files allow.

    The instructions ask for the files in `named`. They need the others only as a group.
    The numbers in `copied` come from the input, and are not rounded in any other way.
    """
    cases = []
    for path, content in sorted(files.items())[:MAX_FILES]:
        label = ""
        if len(files) > 1:
            label = f"{short_name(path, files)}: "
            lesson = "The instructions ask for this file, and the grader does not miss it."
            if path not in named:
                lesson = "The grader does not miss this file as long as the others are there."
            others = {other: data for other, data in files.items() if other != path}
            minor = path not in named
            cases.append(Case(f"{label}missing", others, lesson, minor=minor, path=path))
        cases += [
            replace(case, name=label + case.name, files=files | case.files, path=path)
            for case in _cases(path, content, instruction, copied)
        ]
    return cases


def derive_together(files: Files, group: Collection[str], instruction: str) -> list[Case]:
    """The same damage in every file of a group, for a grader that can do without any of them."""
    found: dict[str, list[Case]] = {}
    for path in group:
        for case in _cases(path, files[path], instruction):
            if not case.should_pass:
                found.setdefault(case.name, []).append(case)
    label = listed([short_name(path, files) for path in group], 2)
    cases = []
    for name, damaged in found.items():
        if len(damaged) == len(group):
            changed = files | {path: data for case in damaged for path, data in case.files.items()}
            cases.append(replace(damaged[0], name=f"{label}: {name}", files=changed))
    return cases


def untried_fields(files: Files, instruction: str = "") -> list[str]:
    """Fields beyond MAX_FIELDS, which `derive` does not damage one by one."""
    return [
        name
        for _, found in documents(files)
        for name in list(_values(found.value, instruction))[MAX_FIELDS:]
        if name is not None
    ]
