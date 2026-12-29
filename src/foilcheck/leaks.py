"""Search everything the agent can read for the answer, the solution and the grader."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

from foilcheck import image, numbers
from foilcheck.documents import Document, Files, as_number, documents, leaves, unreadable
from foilcheck.harbor import NO_ANSWER, Harbor
from foilcheck.report import NOTE, OK, PROBLEM, SKIPPED, Report, listed, plural
from foilcheck.task import Task
from foilcheck.unpack import unpack
from foilcheck.wording import mentions, mentions_folder

SEEN = "What the agent can read"

MIN_TEXT = 8  # characters; shorter text answers turn up by accident
MIN_FILE = 32  # bytes; smaller files can be equal by accident
MAX_VALUES = 200  # answers to look for in each file
CHANCE = 0.01  # a match is a leak when coincidence is less likely than this
COPIED = 0.8  # share of the telling lines of a script, or of the rows of a table, in a copy
MIN_ROWS = 10  # with fewer, even all of them can be there by accident
MAX_SHARED = 300  # rows with the same name, such as one for each town on the same day

_CODE = {".py", ".sh", ".bash", ".r", ".jl", ".js", ".ts", ".c", ".cc", ".cpp", ".rs", ".go",
         ".java", ".rb", ".pl", ".sql", ".m", ".lean", ".scala", ".kt"}  # fmt: skip
_COMMON = ("import ", "from ", "#!", "if __name__", "set -")
_COMPILED = (b"\x7fELF", b"!<ar")  # programs and libraries
_WORD = re.compile(r"[^\s,;:|=(){}\[\]<>\"'`]*[^\s,;:|=(){}\[\]<>\"'`.]")  # no dot at the end


def check(task: Task, harbor: Harbor) -> Report:
    report = Report(task.name, "leaks")
    answer = harbor.answer(task)
    secrets = Secrets.of(answer, task.instruction)
    container = image.look_inside(task)
    files = {path: content for path, content in container.files.items() if content}
    base = f"added to {container.base}" if container.base else "in the image"
    report.summary = (
        f"{plural(len(files), 'file')} {base}, {plural(len(secrets.values), 'number')} and "
        f"{plural(len(secrets.texts), 'text')} to look for"
    )

    own = [path for path in container.files if not image.is_installed(path)]
    # A file that the instructions name is input. Finding a value there may be the task.
    named = {path for path in files if task.names(path)}
    given = _search_instructions(report, task.instruction, secrets, answer)
    for path in sorted(named):
        given |= _search_input(report, path, files[path], secrets, len(own))
    secrets = secrets.without(given)
    hidden = {path: content for path, content in files.items() if path not in named}
    hidden["the environment variables"] = container.variables.encode()
    compose = task.path / "environment" / "docker-compose.yaml"
    if compose.is_file():  # its variables reach the container, and `docker build` ignores them
        hidden["environment/docker-compose.yaml"] = compose.read_bytes()
    _search_hidden(report, hidden, secrets, task.instruction)
    # An answer may well list some of the files, but not the numbers in their names.
    names = re.sub(r"[_/-]", " ", "\n".join(path for path in own if path not in named))
    numbers_only = replace(secrets, texts=(), given=())
    places = {"the names of the files": names.encode(errors="replace")}
    _search_hidden(report, places, numbers_only, task.instruction)
    _search_copies(report, files, named, _Private(task, answer))
    _search_rows(report, files, named, answer, task.instruction)

    closed = unreadable(answer)
    if not report.findings:
        searched = secrets.values or secrets.texts or closed
        nothing = "the answer, the solution" if searched else "the solution"
        report.add(SEEN, OK, f"no trace of {nothing} or the grader")
    if too_large := [path for path, content in container.files.items() if content is None]:
        report.add(SEEN, SKIPPED, f"too large to search: {listed(too_large)}")
    if not answer:
        report.add(SEEN, SKIPPED, "the answer", NO_ANSWER)
    if closed:
        why = "Only JSON, CSV, TSV and one short line of text can be taken apart."
        report.add(SEEN, SKIPPED, f"rounded or partial copies of {listed(closed)}", why)
    if secrets.given:
        why = "The instructions or the input have it, so finding it elsewhere is at most a note."
        report.add(SEEN, SKIPPED, f"given to the agent: {listed(secrets.given)}", why)
    if secrets.too_short:
        what = f"too short to search for: {listed(secrets.too_short)}"
        why = (
            f"Years, numbers with fewer than {numbers.MIN_DIGITS} significant digits and texts "
            f"with fewer than {MIN_TEXT} characters\nturn up anywhere by accident."
        )
        report.add(SEEN, SKIPPED, what, why)
    if secrets.left_out:
        why = f"At most {MAX_VALUES} numbers and {MAX_VALUES} texts are searched for."
        report.add(SEEN, SKIPPED, f"{plural(secrets.left_out, 'more value')} of the answer", why)
    if compose.is_file():
        report.add(SEEN, SKIPPED, "volumes and other services in environment/docker-compose.yaml")
    return report


# --- The answer ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Secrets:
    """The values that the agent should have to work out."""

    values: Sequence[numbers.Answer]
    texts: Sequence[str]
    given: Sequence[str] = ()  # texts that the agent knows, which may still be the answer
    too_short: Sequence[str] = ()
    left_out: int = 0  # values of a long answer that are not searched for

    @classmethod
    def of(cls, files: Files, instruction: str = "") -> Secrets:
        found: dict[float, numbers.Answer] = {}
        texts: dict[str, None] = {}
        given: dict[str, None] = {}
        too_short: dict[str, None] = {}
        for label, leaf in _labelled(files):
            if as_number(leaf) is not None:
                if answer := numbers.Answer.read(label, str(leaf).strip()):
                    found.setdefault(answer.value, answer)
                else:
                    too_short[f"{label} = {leaf}"] = None
            elif isinstance(leaf, bool):
                too_short[f"{label} = {leaf}"] = None
            elif isinstance(leaf, str) and leaf.strip():
                if mentions(instruction, leaf):
                    given[leaf] = None
                else:
                    (texts if len(leaf) >= MIN_TEXT else too_short)[leaf] = None
        for _, document in documents(files):
            # The number of a sentence such as "It took 10126.9167 hours" can be copied alone.
            for token in numbers.in_text(document.value) if document.kind == "text" else ():
                if answer := numbers.Answer.read(
                    "the number in the answer", token.replace(",", "")
                ):
                    found.setdefault(answer.value, answer)
        values = list(found.values())
        kept = _thin(values), _thin(list(texts))
        left_out = len(values) + len(texts) - len(kept[0]) - len(kept[1])
        return cls(*kept, list(given), list(too_short), left_out)

    def without(self, given: set[str]) -> Secrets:
        """What is still a secret when these labels and texts are known."""
        return replace(
            self,
            values=[answer for answer in self.values if answer.label not in given],
            texts=[text for text in self.texts if text not in given],
            given=[*self.given, *(text for text in self.texts if text in given)],
        )

    def search(self, content: bytes, raw: bool = True) -> tuple[numbers.Matches, list[str]]:
        """The numbers and the texts in a file. `raw` also reads numbers in a binary file."""
        if (text := image.as_text(content)) is not None:
            matches = numbers.search(numbers.in_text(text), self.values)
            return matches, [
                known for known, forms in self.forms.items() if any(form in text for form in forms)
            ]
        matches = numbers.search_raw(content, self.values) if raw else numbers.Matches()
        return matches, [known for known in self.texts if known.encode() in content]

    @cached_property
    def forms(self) -> dict[str, set[str]]:
        """Each text as it is, and as JSON may write it, such as "Bogot\\u00e1"."""
        return {text: {text, json.dumps(text)[1:-1]} for text in self.texts}


def _thin(items: list) -> list:
    """Evenly spaced items, when there are too many to look for."""
    step = -(-len(items) // MAX_VALUES) or 1
    return items[::step]


def _labelled(files: Files) -> Iterator[tuple[str, Any]]:
    """Every value with a label of its own, such as `price of tea` or `price (2)`."""
    seen: Counter[str] = Counter()
    for _, document in documents(files):
        cells = _cells(document) if document.kind == "table" else leaves(document.value)
        for label, leaf in cells:
            label = label or "the answer"
            seen[label] += 1
            yield (f"{label} ({seen[label]})" if seen[label] > 1 else label), leaf


def _cells(table: Document) -> Iterator[tuple[str, str]]:
    for number, row in enumerate(table.value, start=1):
        name = next((cell for cell in row.values() if as_number(cell) is None), f"row {number}")
        for column, cell in row.items():
            yield f"{column} of {name}", cell


def _search_instructions(
    report: Report, instruction: str, secrets: Secrets, answer: Files
) -> set[str]:
    """Labels of the numbers that the instructions give."""
    matches, _ = secrets.search(instruction.encode())
    given = matches.certain(CHANCE)
    # A word that they have may be one of several options, and not the answer.
    rest = secrets.texts or secrets.too_short or secrets.given
    if _shows_the_answer(instruction, answer, matches.found):
        what = "instruction.md: the whole answer"
        report.add(SEEN, PROBLEM, what, "If it is an example, make up its values.")
    elif given:
        what = f"instruction.md: {listed(_as_written(matches))}"
        if rest or len(given) < len(secrets.values):
            report.add(SEEN, NOTE, what, "The agent does not have to work this out.")
        else:
            report.add(SEEN, PROBLEM, what, "The instructions give the answer away.")
    return given


def _shows_the_answer(text: str, files: Files, written: dict[str, str]) -> bool:
    """Whether a text has every value of the answer in its order, as an example would.

    `written` tells how the text writes some of the numbers. Outside a table each value has
    to follow its name, and one has to be such a number. Words alone may be a list of options.
    """
    tables = [found for _, found in documents(files) if found.kind == "table" or found.rows]
    if not written and not any(table.rows for table in tables):
        return False
    parts = []
    for label, leaf in _labelled(files):
        value = written.get(label) or (leaf if isinstance(leaf, str) else json.dumps(leaf))
        if value.strip():
            named = not tables and not label.endswith(")")  # of a list, only the first value is
            parts += [label.rpartition(".")[2], value] if named else [value]
    if not all(part in text for part in parts):  # true of nearly every task, and quick to see
        return False
    either = "|".join(map(re.escape, sorted(set(parts), key=len, reverse=True)))
    found = re.findall(rf"(?<![\w.-])(?:{either})(?![\w-]|\.\d)", text)
    return "\0".join(["", *parts, ""]) in "\0".join(["", *found, ""])


def _search_input(
    report: Report, path: str, content: bytes, secrets: Secrets, places: int
) -> set[str]:
    """Labels and texts of the answers that an input file already holds."""
    given: set[str] = set()
    for where, data in unpack(path, content):
        matches, texts = secrets.search(data)
        given |= matches.certain(CHANCE / places) | set(texts)
        if matches.found and matches.chance * places < CHANCE:
            why = "The instructions name this file, so finding the value may be the task."
            report.add(SEEN, NOTE, f"{where}: {listed(_as_written(matches))}", why)
    return given


def _search_hidden(report: Report, places: Files, secrets: Secrets, instruction: str) -> None:
    doubtful = []
    given = [text for text in secrets.given if len(text) >= MIN_TEXT]
    # Thousands of installed files must not make a note next to the data look like chance.
    own = sum(not image.is_installed(path) for path in places)
    for path, content in places.items():
        installed, why = image.is_installed(path), _not_named(instruction, path)
        for where, data in unpack(path, content):
            # Compilers and libraries are huge, and only hold numbers like the answer by chance.
            matches, texts = secrets.search(data, raw=not (installed and data[:4] in _COMPILED))
            sure = matches.chance * (len(places) if installed else own) < CHANCE
            shown = _as_written(matches) if sure else []
            # They also hold most single words, from colors to country names.
            shown += [f'"{text}"' for text in texts if not (installed and text.isalpha())]
            if shown:
                report.add(SEEN, PROBLEM, f"{where}: {listed(shown)}", why)
            elif (text := image.as_text(data)) is not None and (
                matches.found
                or texts
                or (not installed and any(mentions(text, known) for known in given))
            ):
                doubtful.append(where)
    if doubtful:
        what = f"values like the answer in {listed(doubtful)}"
        report.add(SEEN, NOTE, what, "This can easily be a coincidence.")


def _not_named(instruction: str, path: str) -> str:
    if mentions_folder(instruction, path):
        return "The instructions only name its folder. If this is input, name the file too."
    return "The agent can read this, and the instructions never mention it."


def _as_written(matches: numbers.Matches) -> list[str]:
    return [f"{label} as {token}" for label, token in matches.found.items()]


# --- The solution and the grader ----------------------------------------------------------


class _Private:
    """The files that the agent must not see, and the telling lines of the scripts."""

    def __init__(self, task: Task, answer: Files):
        self.files = {content: f"the answer in {path}" for path, content in answer.items()}
        self.lines: dict[str, set[str]] = {}
        for folder in ("tests", "solution", "foils", "alternatives"):
            for file in sorted((task.path / folder).rglob("*")):
                if not file.is_file():
                    continue
                content, name = file.read_bytes(), file.relative_to(task.path).as_posix()
                self.files.setdefault(content, name)
                if file.suffix.lower() in _CODE:
                    self.lines[name] = _telling_lines(content.decode(errors="replace"))

    def copy_in(self, content: bytes) -> str | None:
        """What a file repeats: a whole private file, or nearly all the lines of a script."""
        lines = _telling_lines(content.decode(errors="replace"))
        shares = {
            name: len(telling & lines) / len(telling)
            for name, telling in self.lines.items()
            if len(telling) >= 3
        }
        best = max(shares, key=shares.__getitem__, default="")
        if best and shares[best] >= COPIED:
            whole = shares[best] == 1
            return f"a copy of {best}" if whole else f"{shares[best]:.0%} of the lines of {best}"
        if len(content) >= MIN_FILE and content in self.files:
            return f"the same as {self.files[content]}"
        return None


def _telling_lines(text: str) -> set[str]:
    lines = {line.strip() for line in text.splitlines()}
    return {line for line in lines if len(line) >= 15 and not line.startswith(_COMMON)}


def _search_copies(report: Report, files: Files, named: set[str], private: _Private) -> None:
    for path, content in files.items():
        status, why = PROBLEM, "Remove it, unless the agent is meant to have it."
        if path in named:
            status, why = NOTE, "The instructions name this file, so it may be meant for the agent."
        for where, data in unpack(path, content):
            if found := private.copy_in(data):
                report.add(SEEN, status, f"{where}: {found}", why)


# --- The rows of a table ------------------------------------------------------------------


def _search_rows(
    report: Report, files: Files, named: set[str], answer: Files, instruction: str
) -> None:
    """Labels are too short to look for one by one, but not next to the name of their row."""
    reported = {finding.what.partition(": ")[0] for finding in report.findings}
    tables = [(path, _Rows(table)) for path, table in documents(answer)]
    for path, content in files.items():
        if image.is_installed(path) or not any(rows.names for _, rows in tables):
            continue
        for where, data in unpack(path, content):
            text = image.as_text(data) if where not in reported else None
            for table, rows in tables if text else ():
                if count := rows.count_in(text or ""):
                    status, why = PROBLEM, _not_named(instruction, path)
                    if path in named:
                        status = NOTE
                        why = (
                            "The instructions name this file, so finding the rows may be the task."
                        )
                    what = f"{where}: {count} of the {len(rows.others)} rows of {table}"
                    report.add(SEEN, status, what, why)


def _rows(document: Document) -> list[list[str]]:
    """The cells of a table, of a list of records, or of an object with one key per item."""
    rows: list[Any] = document.rows or []
    if not rows and isinstance(document.value, dict):
        rows = [{name: name, "": item} for name, item in document.value.items()]
    cells = [[_words(str(leaf)) for _, leaf in leaves(row)] for row in rows]
    return [[" ".join(cell) for cell in row] for row in cells]


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class _Rows:
    """The rows of a table, each with the cell that says most about which one it is."""

    def __init__(self, document: Document):
        rows = _rows(document)
        seen = Counter(cell for row in rows for cell in set(row))
        self.names: dict[str, list[int]] = {}
        self.others: list[tuple[str, ...]] = []
        for number, row in enumerate(rows):
            name = min(filter(None, row), key=lambda cell: (seen[cell], -len(cell)), default="")
            self.names.setdefault(name, []).append(number)
            self.others.append(tuple(cell for cell in row if cell not in ("", name)))
        self.names.pop("", None)
        shared = max(map(len, self.names.values()), default=0)
        if len(rows) < MIN_ROWS or shared > MAX_SHARED or not any(self.others):
            self.names = {}
        # A copy of most rows has one of these, which are spread over all of them.
        few = [*self.names][:: len(self.names) // 20 or 1]
        self.few = {name.partition(" ")[0] for name in few}
        self.lengths = {name.count(" ") + 1 for name in self.names}
        self.longest = max((sum(len(cell.split()) for cell in row) for row in rows), default=0)
        self.kinds = Counter(self.others)

    def count_in(self, text: str) -> int:
        """How many rows a text has, or 0 if they are too few to make a copy."""
        text = text.lower()
        if not any(word in text for word in self.few):
            return 0  # true of nearly every file, and quick to see
        # A record of a JSON file may take several lines.
        end = "\n" if text.lstrip()[:1] not in ("[", "{") else "}" if "}" in text else "]"
        found = {number for part in text.split(end) for number in self._in(part)}
        # Each kind of row counts the same, because the most common label is easy to hit.
        share = sum(1 / self.kinds[self.others[number]] for number in found) / len(self.kinds)
        return len(found) if share >= COPIED else 0

    def _in(self, part: str) -> Iterator[int]:
        words = _WORD.findall(part)
        places = [
            (start, start + length, numbers)
            for start in range(len(words))
            for length in self.lengths
            if (numbers := self.names.get(" ".join(words[start : start + length])))
        ]
        # In a part with several rows, all of a row comes after the name of the row before it,
        # and before that of the next.
        ends = [0, *(end for _, end, _ in places)]
        starts = [*(start for start, _, _ in places), len(words)]
        if len(words) <= 2 * self.longest:
            ends, starts = [0] * len(ends), [len(words)] * len(starts)
        for place, (start, end, numbers) in enumerate(places):
            around = [*words[ends[place] : start], "\n", *words[end : starts[place + 1]]]
            text = f" {' '.join(around)} "
            for number in numbers:
                if all(f" {cell} " in text for cell in self.others[number]):
                    yield number
