"""Read the files of an answer into plain lists, dicts, numbers and strings, and write them back."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any

Files = dict[str, bytes]  # path inside the container -> content

MAX_LENGTH = 300  # characters; a longer number is a label, and too large for a float

# No leading zeros, because "007" is a label and not the number 7.
_NUMBER = re.compile(r"[-+]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


@dataclass(frozen=True)
class Document:
    path: str
    kind: str  # "json", "table" or "text"
    value: Any  # a table is a list with one dict per row
    columns: tuple[str, ...] = ()
    delimiter: str = ","

    @classmethod
    def read(cls, path: str, content: bytes) -> Document | None:
        """None when the file is not in a format this module can rewrite."""
        suffix = PurePosixPath(path).suffix.lower()
        try:
            text = content.decode("utf-8-sig")
            if suffix == ".json":
                return cls(path, "json", json.loads(text))
            if suffix in (".csv", ".tsv"):
                top = text.partition("\n")[0]
                semicolons = ";" in top and "," not in top
                delimiter = "\t" if suffix == ".tsv" else ";" if semicolons else ","
                header, *rows = [
                    row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if row
                ]
                if len(set(header)) < len(header) or any(len(row) != len(header) for row in rows):
                    return None
                if all(as_number(cell) is not None for cell in header):
                    return None  # a row of numbers is not a header
                table = [dict(zip(header, row, strict=True)) for row in rows]
                return cls(path, "table", table, tuple(header), delimiter)
            if suffix in ("", ".txt") and 0 < len(text.strip()) <= 200 and "\n" not in text.strip():
                return cls(path, "text", text.strip())
        except (ValueError, csv.Error, RecursionError):
            pass
        return None

    def write(
        self, value: Any, lineterminator: str = "\n", quoting: Any = csv.QUOTE_MINIMAL
    ) -> bytes:
        if self.kind == "json":
            return (json.dumps(value, indent=2) + "\n").encode()
        if self.kind == "text":
            return f"{value}\n".encode()
        out = io.StringIO()
        writer = csv.writer(
            out, delimiter=self.delimiter, lineterminator=lineterminator, quoting=quoting
        )
        writer.writerow(self.columns)
        writer.writerows([row[column] for column in self.columns] for row in value)
        return out.getvalue().encode()

    def without(self, name: str) -> bytes:
        """The same file without one column, or without one key wherever it is."""
        if self.kind == "table":
            columns = tuple(column for column in self.columns if column != name)
            return replace(self, columns=columns).write(self.value)
        return self.write(_without(self.value, name))

    @property
    def rows(self) -> list[dict] | None:
        return first_table(self.value)


def documents(files: Files) -> Iterator[tuple[str, Document]]:
    """The files that can be read, in the order of their paths."""
    for path, content in sorted(files.items()):
        if document := Document.read(path, content):
            yield path, document


def unreadable(files: Files) -> list[str]:
    """Names of the files that are in no format this module can rewrite."""
    read = {path for path, _ in documents(files)}
    return [short_name(path, files) for path in sorted(files) if path not in read]


def short_name(path: str, files: Files) -> str:
    """The name of a file without its folders, unless another file has the same name."""
    name = PurePosixPath(path).name
    return name if sum(PurePosixPath(other).name == name for other in files) == 1 else path


def first_table(value: Any) -> list[dict] | None:
    """The first list of two or more records, looking from the outside in."""
    if isinstance(value, list):
        if len(value) > 1 and all(isinstance(item, dict) for item in value):
            return value
        inner = value
    elif isinstance(value, dict):
        inner = list(value.values())
    else:
        return None
    return next((table for item in inner if (table := first_table(item)) is not None), None)


def leaves(value: Any, field: tuple[str, ...] = ()) -> Iterator[tuple[str, Any]]:
    """Every value with the name of its field. All rows of a list share their names."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, (*field, key))
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item, field)
    else:
        yield ".".join(field), value


def fields(value: Any) -> list[str]:
    return list(dict.fromkeys(field for field, _ in leaves(value)))


def by_field(value: Any) -> dict[str, list[Any]]:
    found: dict[str, list[Any]] = {}
    for field, leaf in leaves(value):
        found.setdefault(field, []).append(leaf)
    return found


def change(value: Any, edit: Callable[[Any], Any], only: str | None = None) -> Any:
    """A copy with `edit` applied to every leaf, or only to the leaves of one field."""
    return change_by_field(
        value, lambda field, leaf: edit(leaf) if only is None or field == only else leaf
    )


def change_by_field(value: Any, edit: Callable[[str, Any], Any]) -> Any:
    """The same for an `edit` that also takes the name of the field."""

    def walk(item: Any, field: tuple[str, ...]) -> Any:
        if isinstance(item, dict):
            return {key: walk(inner, (*field, key)) for key, inner in item.items()}
        if isinstance(item, list):
            return [walk(inner, field) for inner in item]
        return edit(".".join(field), item)

    return walk(value, ())


def _without(value: Any, name: str, field: tuple[str, ...] = ()) -> Any:
    """A copy without one key in all the objects that have it."""
    if isinstance(value, dict):
        kept = {key: item for key, item in value.items() if ".".join((*field, key)) != name}
        return {key: _without(item, name, (*field, key)) for key, item in kept.items()}
    return [_without(item, name, field) for item in value] if isinstance(value, list) else value


def as_number(leaf: Any) -> int | float | None:
    """The number in a leaf. Cells of a table are text, so text counts too."""
    if isinstance(leaf, bool) or not isinstance(leaf, int | float | str):
        return None
    if not isinstance(leaf, str):
        return leaf if isinstance(leaf, float) or abs(leaf) < 10**MAX_LENGTH else None
    if len(leaf) > MAX_LENGTH or not _NUMBER.fullmatch(leaf.strip()):
        return None
    return float(leaf) if re.search(r"[.eE]", leaf) else int(leaf)
