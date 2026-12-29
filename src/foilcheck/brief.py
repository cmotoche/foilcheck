"""Read a brief: the TOML file that a task is made from.

It has the text of the request, the output and its tolerances, and it names the
files next to it: the data, the answer, the solution and at least one wrong
method.
"""

from __future__ import annotations

import difflib
import math
import re
import tomllib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from foilcheck.documents import Document, as_number
from foilcheck.task import FoilcheckError
from foilcheck.wording import mentions_file

DATA_FOLDER = "/app/data"
RUNNERS = {".py": "python3", ".sh": "bash", ".r": "Rscript", ".jl": "julia", ".js": "node"}

_KEYS = ("name", "description", "data", "ask", "reference", "answer", "trap", "foils",
         "alternatives", "output", "environment")  # fmt: skip
_SLUG = r"[a-z0-9][a-z0-9._-]*"


@dataclass(frozen=True)
class Field:
    """One value of the answer: a key of a JSON object or a column of a table."""

    name: str
    means: str
    kind: str  # "integer", "number", "text" or "true or false"
    tolerance: dict[str, float]  # {"rel": 0.01, "abs": 0} or {"abs": 0.5}, empty for an exact match

    @property
    def limit(self) -> str:
        for kind, value in self.tolerance.items():
            size = f"{value * 100:g}%" if kind == "rel" else f"{value:g}"
            return f"It must be within {size} of the correct value."
        return "It must match exactly."


@dataclass(frozen=True)
class Brief:
    name: str
    description: str
    data: tuple[Path, ...]
    ask: str
    reference: Path
    answer: Path
    trap: str
    foils: dict[str, Path]
    alternatives: dict[str, Path]
    output: str
    key: str  # the column that names each row of a table, empty for JSON
    fields: tuple[Field, ...]
    image: str
    packages: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Brief:
        try:
            raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        except OSError as error:
            raise FoilcheckError(f"cannot read {path}: {error.strerror}") from error
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise FoilcheckError(f"{path} is not valid TOML: {error}") from error
        reader = _Reader(raw, Path(path).parent)
        brief = reader.brief()
        if reader.mistakes:
            raise FoilcheckError(f"{path} is not ready:\n  - " + "\n  - ".join(reader.mistakes))
        return brief


class _Reader:
    """Collects every mistake in a brief, so that they can all be fixed in one go."""

    def __init__(self, raw: dict[str, Any], folder: Path):
        self.raw, self.folder = raw, folder
        self.mistakes: list[str] = []

    def brief(self) -> Brief:
        self.only(self.raw, _KEYS)
        name, ask = self.text("name"), self.text("ask")
        if name and not re.fullmatch(f"{_SLUG}/{_SLUG}", name):
            self.mistakes.append("name must look like my-org/my-task, in lower case")

        data = [self.file("data", item) for item in self.items("data", self.raw) or [None]]
        for file in data:
            if file.name and not mentions_file(ask, f"{DATA_FOLDER}/{file.name}"):
                self.mistakes.append(f"ask never mentions {DATA_FOLDER}/{file.name}")
        if len({file.name for file in data}) < len(data):
            self.mistakes.append("data has two files with the same name")

        reference = self.script("reference", self.raw.get("reference"))
        foils = self.scripts("foils")
        if not foils:
            self.mistakes.append("foils needs at least one credible wrong method")

        output = self.table("output", self.raw)
        self.only(output, ("path", "one_row_per", "fields"), "output.")
        target, key = str(output.get("path", "")), str(output.get("one_row_per", ""))
        if not re.fullmatch(r"/.+\.(json|csv)", target) or target.startswith(
            (f"{DATA_FOLDER}/", "/logs/", "/tests/", "/solution/")
        ):
            self.mistakes.append(
                "output.path must be an absolute path to a .json or .csv file, "
                "outside the folders of the data, the grader and the logs"
            )
        answer = self.file("answer", self.raw.get("answer"))

        environment = self.table("environment", self.raw)
        self.only(environment, ("image", "packages"), "environment.")
        packages = tuple(map(str, self.items("packages", environment)))
        for package in packages:
            if "==" not in package:
                self.mistakes.append(f"environment.packages: pin the version, {package}==...")
        return Brief(
            name=name,
            description=self.text("description"),
            data=tuple(data),
            ask=ask,
            reference=reference,
            answer=answer,
            trap=str(self.raw.get("trap", "")).strip(),
            foils=foils,
            alternatives=self.scripts("alternatives"),
            output=target,
            key=key,
            fields=self.fields(self.table("fields", output), self.rows(answer, target, key), key),
            image=environment.get("image", "python:3.12-slim"),
            packages=packages,
        )

    def only(self, table: dict[str, Any], known: Iterable[str], prefix: str = "") -> None:
        for key in table:
            if key not in known:
                close = difflib.get_close_matches(key, known, n=1)
                hint = f", did you mean {prefix}{close[0]}?" if close else ""
                self.mistakes.append(f"{prefix}{key} is not part of a brief{hint}")

    def text(self, key: str) -> str:
        value = self.raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        self.mistakes.append(f"{key} is missing")
        return ""

    def table(self, key: str, parent: dict[str, Any]) -> dict[str, Any]:
        value = parent.get(key, {})
        if isinstance(value, dict):
            return value
        self.mistakes.append(f"{key} must be a table, {{ ... }}")
        return {}

    def items(self, key: str, table: dict[str, Any]) -> list[Any]:
        value = table.get(key, [])
        if isinstance(value, list):
            return value
        self.mistakes.append(f"{key} must be a list, [...]")
        return []

    def file(self, label: str, value: Any) -> Path:
        """The file, or an empty path after noting what is wrong with it."""
        if not isinstance(value, str) or not value:
            self.mistakes.append(f"{label} is missing")
        elif not (self.folder / value).is_file():
            self.mistakes.append(f"{label}: there is no file {value}")
        else:
            return self.folder / value
        return Path()

    def script(self, label: str, value: Any) -> Path:
        script = self.file(label, value)
        if script.name and script.suffix.lower() not in RUNNERS:
            known = ", ".join(RUNNERS)
            self.mistakes.append(f"{label}: {script.name} must be one of {known}")
        return script

    def scripts(self, key: str) -> dict[str, Path]:
        table = self.table(key, self.raw)
        for name in table:
            if not re.fullmatch(_SLUG, name):
                self.mistakes.append(f"{key}.{name}: use only a-z, 0-9 and hyphens")
        return {name: self.script(f"{key}.{name}", value) for name, value in table.items()}

    def rows(self, answer: Path, target: str, key: str) -> list[dict[str, Any]]:
        """The right answer as a list of rows. A JSON object is a single row."""
        if not answer.name:
            return []
        document = Document.read(answer.name, answer.read_bytes())
        if answer.suffix != PurePosixPath(target).suffix or document is None:
            self.mistakes.append("answer must be a file like the one in output.path")
            return []
        if document.kind == "json":
            if key:
                self.mistakes.append("output.one_row_per is only for a .csv file")
            if isinstance(document.value, dict):
                return [document.value]
            self.mistakes.append("answer must hold one JSON object")
            return []
        rows = [
            {
                name: cell if as_number(cell) is None else as_number(cell)
                for name, cell in row.items()
            }
            for row in document.value
        ]
        if key not in document.columns:
            self.mistakes.append("output.one_row_per must be the column that names each row")
        elif not rows:
            self.mistakes.append(f"answer must have one row for each {key}")
        else:
            name, count = Counter(row[key] for row in rows).most_common(1)[0]
            if count > 1:
                self.mistakes.append(f"answer has {count} rows for {key} {name}")
        return rows

    def fields(
        self, table: dict[str, Any], rows: list[dict[str, Any]], key: str
    ) -> tuple[Field, ...]:
        found = list(rows[0]) if rows else list(table)
        for name in sorted(set(found) ^ set(table)):
            where, other = (
                ("answer", "output.fields") if name in found else ("output.fields", "answer")
            )
            self.mistakes.append(f"{where} has {name}, and {other} does not")
        fields = []
        for name, options in table.items():
            label = f"output.fields.{name}"
            if not isinstance(options, dict):
                self.mistakes.append(f"{label} must be a table, {{ means = ..., within = ... }}")
                continue
            self.only(options, ("means", "within"), f"{label}.")
            if not options.get("means"):
                self.mistakes.append(f"{label}.means is missing")
            values = [row[name] for row in rows if name in row]
            kind = _kind(values)
            if not kind:
                self.mistakes.append(f"answer: {name} must be a number, a text or true/false")
            tolerance, mistake = _tolerance(options.get("within"), kind, values, name == key)
            if mistake:
                self.mistakes.append(f"{label}.within {mistake}")
            fields.append(Field(name, str(options.get("means")).strip(" ."), kind, tolerance))
        return tuple(fields)


def _kind(values: list[Any]) -> str:
    kinds = {type(value) for value in values}
    if kinds & {list, dict, type(None)}:
        return ""
    if any(isinstance(value, float) and not math.isfinite(value) for value in values):
        return ""
    if kinds == {bool}:
        return "true or false"
    if kinds == {int}:
        return "integer"
    return "number" if kinds and kinds <= {int, float} else "text"


def _tolerance(
    within: Any, kind: str, values: list[Any], is_key: bool
) -> tuple[dict[str, float], str]:
    """The tolerance in the form that `pytest.approx` takes, and what is wrong with it."""
    if within == "exact" and (kind != "number" or is_key):
        return {}, ""
    if is_key:
        return {}, 'must be "exact", because this column names the rows'
    if kind not in ("integer", "number"):
        return {}, 'must be "exact", because the answer is not a number'
    if within == "exact":
        return {}, 'cannot be "exact", because two right methods round decimals differently'
    percent = re.fullmatch(r"(\d*\.?\d+) ?%", within) if isinstance(within, str) else None
    size = round(float(percent[1]) / 100, 12) if percent else within
    if isinstance(size, bool) or not isinstance(size, int | float) or not 0 < size < 1e300:
        exact = '"exact", ' if kind == "integer" else ""
        return {}, f'must be {exact}a percentage such as "1%" or a number'
    if percent and 0 in values:
        return {}, "must be a number, because a percentage of an answer of 0 allows nothing"
    # Without "abs", `pytest.approx` would accept 0 for an answer as small as 1e-13.
    return {"rel": float(size), "abs": 0} if percent else {"abs": float(size)}, ""
