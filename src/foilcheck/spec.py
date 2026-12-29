"""Check that the grader demands nothing that the instructions leave out."""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, replace
from functools import cached_property, partial
from pathlib import PurePosixPath
from typing import Any

from foilcheck import image, tolerances
from foilcheck.documents import Document, Files, as_number, change, documents, fields, leaves
from foilcheck.harbor import NO_ANSWER, Harbor, Submission
from foilcheck.report import NOTE, OK, PROBLEM, SKIPPED, Report, listed, plural
from foilcheck.submissions import MAX_FIELDS
from foilcheck.task import Task
from foilcheck.unpack import unpack
from foilcheck.wording import describes, gives_name, mentions, mentions_folder, paths

NEEDS = "What the grader demands, the instructions must say"

MAX_TRIES = 12  # demands to try, each in its own run
MAX_WORDS = 1000  # texts of a field or keys of an object, each looked up in all the input
MIN_WORD = 4  # letters; shorter ones turn up inside other words and in random bytes

_WORD = re.compile(r"[\w-]+")
_PART = re.compile(r"[^\W_]+")  # of a word such as santa_cruz
# One key per month, or an object that maps each town to its rain
_KEY_PER_ITEM = re.compile(
    r"\b(?:keys?|fields?|columns?|entr(?:y|ies))\b[^.`\n]{0,30}\b(?:per|for (?:each|every))\b"
    r"|\bkeyed by\b|\bkeys? (?:is|are) (?:the|its|their)\b|\b(?:each|every) key\b"
    r"|\bmap(?:s|ping)?\b[^.`\n]{0,40}\bto\b",
    re.I,
)
_FILE_PER_ITEM = re.compile(
    r"\bnamed? (?:after|for|by)\b|\bfiles? (?:per|for (?:each|every))\b", re.I
)
_NO_HEADER = re.compile(r"\b(?:no|without)\b[^.,;]{0,12}\bheader", re.I)
# "Named after the town, in lower case" changes the letters of a name that the agent can read.
_LETTERS = re.compile(
    r"\b(?:(?:lower|upper)[- ]?case|capital\w*|underscores?|hyphens?|dash(?:es)?|spaces)\b", re.I
)

ONLY_A_WORD = (
    "The grader insists on this name. The instructions have the word, but do not say that\n"
    "it is a name."
)
DISCOVERY = (
    "The grader wants exactly this, and nobody gave it to the agent. That is fine if\n"
    "finding it is the task. If it is a label, the instructions should list the options."
)


@dataclass(frozen=True)
class Demand:
    """Something in the right answer that the grader may insist on."""

    what: str
    told: bool  # whether the agent can know about it
    without: Callable[[], Files]  # the right answer with only this changed
    lesson: str
    status: str = PROBLEM


class Known:
    """What the agent is told, and what it can read in its container."""

    def __init__(self, task: Task, answer: Files):
        self.task = task
        texts = [PurePosixPath(path).stem for path in answer]
        for _, document in documents(answer):
            texts += (name for keys in _keys(document) for name in keys)
            texts += (leaf for _, leaf in leaves(document.value) if isinstance(leaf, str))
        self.asked = {word for text in texts for word in _WORD.findall(text)}

    @cached_property
    def files(self) -> list[bytes]:
        """All that it can read, except for installed software, where nearly every word is."""
        container = image.look_inside(self.task)
        contents = [
            data
            for path, content in container.files.items()
            if content and (not image.is_installed(path) or self.task.names(path))
            for _, data in unpack(path, content)
        ]
        return [container.variables.encode(), *contents]

    @cached_property
    def text(self) -> str:
        return "\n".join(content.decode(errors="replace") for content in self.files)

    @cached_property
    def words(self) -> set[str]:
        """The words of the answer that it can read. A long answer needs a quick way to tell."""
        return {word[0] for word in _WORD.finditer(self.text) if word[0] in self.asked}

    @cached_property
    def letters(self) -> str:
        return _letters(f"{self.task.instruction}\n{self.text}")

    @cached_property
    def closed(self) -> list[bytes]:
        return [content for content in self.files if image.as_text(content) is None]

    def has(self, word: str, as_a_name: bool = False) -> bool:
        told = gives_name if as_a_name else mentions
        instruction = self.task.instruction
        return told(instruction, word) or describes(instruction, word) or self.can_read(word)

    def can_read(self, word: str) -> bool:
        parts = _WORD.findall(word)
        if self.words.issuperset(parts) and (parts == [word] or mentions(self.text, word)):
            return True
        if _LETTERS.search(self.task.instruction) and _letters(word) in self.letters:
            return True
        # A database keeps texts side by side, with nothing between them.
        written = word.encode()
        return len(word) >= MIN_WORD and any(written in content for content in self.closed)


def _letters(text: str) -> str:
    """A text in lower case, with one space instead of anything between its words."""
    return f" {' '.join(_PART.findall(text.lower()))} "


def check(task: Task, harbor: Harbor) -> Report:
    report = Report(task.name, "spec")
    answer = harbor.answer(task)
    known = Known(task, answer)
    demands = [*_files(answer, known), *_names(answer, known), *_texts(answer, known)]
    told = [demand.what for demand in demands if demand.told]
    untold = [demand for demand in demands if not demand.told]
    missing = f"{len(untold)} never given to the agent" if untold else "all given to the agent"
    report.summary = f"{plural(len(demands), 'detail')} in the answer, {missing}"
    if told:
        report.add(NEEDS, OK, listed(told, 8))
    if not answer:
        report.add(NEEDS, SKIPPED, "files and names", NO_ANSWER)

    _try(report, task, harbor, answer, untold)
    _check_tolerances(report, task, answer)
    return report


def _try(report: Report, task: Task, harbor: Harbor, answer: Files, untold: list[Demand]) -> None:
    """Find out by experiment whether the grader insists on what the agent is never told."""
    if not untold:
        return
    tried, rest = untold[:MAX_TRIES], untold[MAX_TRIES:]
    control = Submission("the finished files", files=answer)
    changed = [Submission(demand.what, files=demand.without()) for demand in tried]
    graded = harbor.grade(task, [control, *changed])
    if not graded[control.name][0].passed:
        why = "The grader rejects the finished files unless the solution runs, so it looks at more."
        report.add(NEEDS, SKIPPED, listed([demand.what for demand in untold]), why)
        return
    for demand in tried:
        if graded[demand.what][0].passed:
            why = "The agent is never told about it, and the grader does not need it."
            report.add(NEEDS, OK, demand.what, why)
        else:
            report.add(NEEDS, demand.status, demand.what, demand.lesson)
    if rest:
        why = f"Only the first {MAX_TRIES} were tried."
        report.add(NEEDS, SKIPPED, listed([demand.what for demand in rest]), why)


def _files(answer: Files, known: Known) -> Iterator[Demand]:
    task = known.task
    named = paths(task.instruction)
    for path in answer:
        without = dict(answer)
        content = without.pop(path)
        lesson = "The grader rejects an answer without this file, and nobody asked for it."
        same_type = [other for other in named if _suffix(other) == _suffix(path)]
        similar = difflib.get_close_matches(path, same_type, n=1)
        if similar:
            lesson += f"\nThe instructions name {similar[0]} instead."
        told = task.names(path)
        if mentions_folder(task.instruction, path):
            without[str(PurePosixPath(path).with_stem("another-name"))] = content
            if not similar:
                only = "the instructions only name the folder"
                lesson = f"The grader insists on this name, and {only}."
            if not told and _FILE_PER_ITEM.search(task.instruction):
                told = known.can_read(PurePosixPath(path).stem)
        yield Demand(f"file {path}", told, partial(dict, without), lesson)


def _suffix(path: str) -> str:
    return PurePosixPath(path).suffix


def _names(answer: Files, known: Known) -> Iterator[Demand]:
    seen: set[str] = set()
    instruction = known.task.instruction
    for path, document in documents(answer):
        if _has_no_header(document, instruction):
            continue
        lesson = f"The grader rejects {path} without this name, and nobody mentioned it."
        for keys in _keys(document):
            new = [key for key in dict.fromkeys(keys) if key not in seen]
            seen.update(new)
            if _are_data(keys, document, instruction):
                found = {key: known.has(key) for key in new[:MAX_WORDS]}
                for told in True, False:
                    if group := {key for key in found if found[key] is told}:
                        what = f"names {listed(sorted(group), 3)}"
                        without = partial(_renamed, answer, document, group)
                        yield Demand(what, told, without, DISCOVERY, NOTE)
                continue
            for name in new:
                told = known.has(name, as_a_name=True)
                why = (ONLY_A_WORD, NOTE) if not told and known.has(name) else (lesson, PROBLEM)
                yield Demand(
                    f"name {name}", told, partial(_renamed, answer, document, {name}), *why
                )


def _has_no_header(document: Document, instruction: str) -> bool:
    """Whether the first line of a table is a row like the others."""
    if document.kind != "table":
        return False
    has_decimals = any(isinstance(as_number(name), float) for name in document.columns)
    return has_decimals or _NO_HEADER.search(instruction) is not None


def _are_data(keys: Collection[str], document: Document, instruction: str) -> bool:
    """Whether names that the instructions do not list are part of the data, like those of towns."""
    per_item = _KEY_PER_ITEM.search(instruction) is not None
    if document.kind != "table" and len(keys) > MAX_FIELDS:
        per_item = True
    return per_item and sum(mentions(instruction, key) for key in keys) < len(keys) / 2


def _texts(answer: Files, known: Known) -> Iterator[Demand]:
    for path, document in documents(answer):
        found: dict[str, dict[str, None]] = {}
        for field, leaf in leaves(document.value):
            if isinstance(leaf, str) and leaf.strip() and as_number(leaf) is None:
                found.setdefault(field, {})[leaf] = None
        for field, words in found.items():
            untold = [word for word in list(words)[:MAX_WORDS] if not known.has(word)]
            if untold:
                shown = listed([f'"{word}"' for word in untold], 3)
                without = partial(_swapped, answer, document, set(untold))
                yield Demand(f"text {shown} in {field or path}", False, without, DISCOVERY, NOTE)


def _swapped(answer: Files, document: Document, words: set[str]) -> Files:
    """The right answer with another text instead of some."""

    def swap(leaf: Any) -> Any:
        return "another text" if isinstance(leaf, str) and leaf in words else leaf

    return {**answer, document.path: document.write(change(document.value, swap))}


def _keys(document: Document) -> Iterator[Collection[str]]:
    """The columns of a table, or the keys of every object in a JSON file."""

    def walk(value: Any) -> Iterator[Collection[str]]:
        if isinstance(value, dict):
            yield value.keys()
        if isinstance(value, dict | list):
            for item in value.values() if isinstance(value, dict) else value:
                yield from walk(item)

    return iter([document.columns]) if document.kind == "table" else walk(document.value)


def _renamed(answer: Files, document: Document, names: Collection[str]) -> Files:
    """The right answer with some keys or columns of a file called something else."""

    def new(key: str) -> str:
        return f"{key}_x" if key in names else key

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {new(key): walk(item) for key, item in value.items()}
        return [walk(item) for item in value] if isinstance(value, list) else value

    columns = tuple(map(new, document.columns))
    written = replace(document, columns=columns).write(walk(document.value))
    return {**answer, document.path: written}


def _check_tolerances(report: Report, task: Task, answer: Files) -> None:
    graders = sorted((task.path / "tests").rglob("*.py"))
    if not graders:
        why = "They are only read from graders written in Python."
        report.add(NEEDS, SKIPPED, "tolerances", why)
    names = [field for _, document in documents(answer) for field in fields(document.value)]
    margins = tolerances.allowed(task.instruction, names or [""]).values()
    given = dict.fromkeys(tolerances.in_words(*margin) for margin in margins if any(margin))
    why = "The instructions do not give this number."
    why += f" They allow {listed(given)}." if given else ""
    for file in graders:
        told: dict[str, str] = {}
        untold: dict[str, str] = {}
        for tolerance in tolerances.applied(file):
            group = told if tolerance.is_in(task.instruction) else untold
            group.setdefault(tolerance.size, f"{tolerance.size} (line {tolerance.line})")
        for found, status, detail in ((told, OK, ""), (untold, NOTE, why)):
            if found:
                noun = "tolerance" if len(found) == 1 else "tolerances"
                what = f"{noun} {listed(found.values())} in {file.relative_to(task.path)}"
                report.add(NEEDS, status, what, detail)
