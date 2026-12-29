"""Find the tolerances that a Python grader applies, and the ones that a text states."""

from __future__ import annotations

import ast
import math
import re
import warnings
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

from foilcheck.wording import gives_name, mentions, sentences

TINY = 1e-6  # anything smaller only absorbs rounding, and needs no explanation

_TOLERANCE = re.compile(r"tol|margin|slack|epsilon|\beps\b", re.I)
_DISTANCE = re.compile(r"err|diff|delta|dist|resid|rms|mae", re.I)
_CLOSE_CALLS = ("approx", "isclose", "allclose", "assert_allclose", "assertAlmostEqual")
_ABS_CALLS = ("abs", "fabs", "absolute")
_RELATIVE = re.compile(r"(?<![a-z])rel(?:ative|_|tol|$)|rtol", re.I)  # rel=, REL_TOL, rtol=
_ABSOLUTE = re.compile(r"(?<![a-z])abs(?:olute|_|tol|$)|atol|delta", re.I)
_STATED = re.compile(r"(\d+(?:\.\d+)?(?:e[-+]?\d+)?)\s*(%|per ?cent\b)?", re.I)
# must be within 0.005, differ by at most 1%, ± 2.5% or within a factor of 2, but not 10^-8
_MARGIN = re.compile(
    r"(?:\bwithin|\bby (?:at most|no more than|up to|less than)|±|\+/-|(?P<another>\bor)"
    r"|\btolerances?\b[^\d\n.]{0,40}?)(?P<factor>(?: an?)? factor of)?[ `$±+/-]*"
    r"(?P<number>(?>\d+(?:,\d{3})*(?:\.\d+)?(?:e-?\d+)?))(?!\^|\*\*|⁻| ?[\xd7x*] ?10)"
    r"(?P<percent> ?(?:%|per ?cent\b))?",
    re.I,
)
_UNIT = re.compile(
    r"[` ]*(?:°|(?!(?:of|or|and|from|for|in|on|at|if|when|either|absolute|relative)\b)[^\W\d_])"
)
# within 2 decimal places, 3 sigma, or 5 and 10
_NO_AMOUNT = re.compile(
    r"[` ]*(?:(?:decimal|significant|digit|place|sigma|std|standard)|(?:and|to|-) ?\d)", re.I
)
_TRUTH = re.compile(
    r"\bof (?:the |its )?(?:right|correct|true|exact|expected|actual"
    r"|reference (?:value|answer|result|solution))\b"
)
# What may come between two tolerances: within 1% of the correct value or 0.05
_BETWEEN = re.compile(rf"\W*(?:(?:absolute|relative)\b\W*)?(?:{_TRUTH.pattern}(?: \w+)?\W*)?", re.I)
_THE_SMALLER = re.compile(r"\bwhichever (?:one )?is (?:the )?(?:small|low|less|strict|tight)", re.I)
# All that may stand between a field and its tolerance, as in: `depth` (m) must be within 5 m
_LINK = re.compile(
    r"(?>\([^)]*\)|\W|(?:must|may|should|has|have|needs?|is|are|be|to|differ|right|correct|accurate"
    r"|accepted|compared|checked|counts?|as|if|when|it|they|the|an?|and|or|with|values?|numbers?"
    r"|answers?|results?|your|all|both|each|every|within|by|at|most|up|no|more|less|than"
    r"|tolerance|factor|relative|absolute|error|of)\b)*+",
    re.I,
)
_RULE = re.compile(
    r"(?!\W*(?:if|when)\b).*\b(?:must|may|should|needs?|has|have|is|are|differ)\b", re.I
)
_NEXT = re.compile(r"\d| (?:and|or) (?:an?|the)\b")
_FOR = re.compile(r"\W*(?:of (?:the |its )?\w+(?: \w+)? )?for\b", re.I)  # within 5 for `depth`
_ALL = re.compile(r"\b(?:all|every|each|any)\b(?: \w+)? (?:value|number|figure|result)s?\b", re.I)
# `n` must match exactly, but not: within 1% of the exact value, or exactly two decimals
_EXACT = re.compile(
    r"[^,;.]*(?:\b(?:be|is|are|match|matches|agree|compared|checked|equal)\b[^,;.]{0,20}"
    r"\bexact(?:ly)?(?=\W*(?:$|[,;.:)]|(?:and|but|while|right|correct|equal|integer|count)))"
    r"|\bexact(?:ly)? (?:match|equal|for\b[^,;.]*)|\([^()]*\bexact\))",
    re.I,
)
_IT = re.compile(r"\W*(?:(?:and|but) )?(?:it|they|this|these|both|which)\b", re.I)
_SOME = re.compile(r"\b(?:counts?|integers?|numbers? of|rest|others?|else)\b", re.I)
_EXCEPT = re.compile(r"\b(?:except|unless|apart from|other than|excluding|but not)\b(.*)", re.I)


class Tolerance(NamedTuple):
    line: int
    value: float
    relative: bool | None  # a share of the right value, an amount, or None if the code hides it

    @property
    def size(self) -> str:
        return in_words(0, self.value) if self.relative else in_words(self.value, 0)

    def is_in(self, text: str) -> bool:
        """Whether a text gives the same number, as a percentage if it is a share."""
        numbers = [(float(number), sign) for number, sign in _STATED.findall(text)]
        plain = {number for number, sign in numbers if not sign}
        shares = {number / 100 for number, sign in numbers if sign}
        if re.search(r"\brelative\b", text, re.I):
            shares |= plain
        either = shares.union(number for number, _ in numbers)
        known = {True: shares, False: plain, None: either}[self.relative]
        return any(math.isclose(self.value, number, rel_tol=1e-9) for number in known)


def in_words(amount: float, share: float) -> str:
    """0.5, or 1%, or 0.5 or 1%."""
    return " or ".join([f"{amount:g}"] * bool(amount) + [f"{share * 100:g}%"] * bool(share))


def allowed(text: str, fields: Iterable[str], sure: bool = False) -> dict[str, tuple[float, float]]:
    """How far off each field may be: by an amount, and by a share of the right value.

    A tolerance is about the fields that its sentence names in front of it. If there are none,
    it is about those of the sentence before, or those behind it, or else about all of them,
    except for those that must be exact.
    This can go wrong. With `sure`, only sentences as plain as "`x` must be within 5%" count,
    and only if there is no other that says something else.
    """
    for words, number in ("order of magnitude", "factor of 10"), ("factor of two", "factor of 2"):
        text = text.replace(words, number)
    stated = _Stated(fields)
    for paragraph in sentences(text):
        about: list[str] = []
        if any("exact" in sentence.lower() or _MARGIN.search(sentence) for sentence in paragraph):
            for sentence in paragraph:
                about = stated.read(sentence, about)
    return {field: stated.of(field, sure) for field in stated.own}


class _Margin(NamedTuple):
    amount: float
    share: float
    is_plain: bool


class _Stated:
    """What a text says about the errors of some fields."""

    def __init__(self, fields: Iterable[str]):
        self.own: dict[str, list[_Margin]] = {field: [] for field in fields}
        self.general: list[_Margin] = []
        self.exact: set[str] = set()
        self.others_are_exact = False  # some that it does not name

    def of(self, field: str, sure: bool) -> tuple[float, float]:
        found, general = self.own[field], [] if field in self.exact else self.general
        if not sure:
            found = found + general
        elif not found and not self.others_are_exact:
            found = [margin for margin in general if margin.is_plain]
        if sure and (len(set(found)) > 1 or not all(margin.is_plain for margin in found)):
            return 0, 0
        amounts, shares = [margin.amount for margin in found], [margin.share for margin in found]
        return max(amounts, default=0), max(shares, default=0)

    def read(self, sentence: str, about: list[str]) -> list[str]:
        """Take in the tolerances of a sentence, and return the fields that it names."""
        margins = _margins(sentence)
        cuts = [cut for margin in margins for cut in (margin.start("number"), margin.end())]
        cuts = [0, *cuts, len(sentence)]
        fronts = [sentence[start:end] for start, end in zip(cuts[::2], cuts[1::2], strict=True)]
        exact, is_vague = self._exceptions(fronts, about)
        named = [
            [name for name in _given(front, self.own) if name not in exact] for front in fronts
        ]
        about = [] if _ALL.search(fronts[0]) else [name for name in about if name not in exact]
        behind = not about and not named[0]
        is_vague |= _THE_SMALLER.search(sentence) is not None
        found: dict[tuple[str, ...], _Margin] = {}
        link, is_direct, is_rule = "", False, False
        for place, margin in enumerate(margins):
            front, after = fronts[place], named[place + 1]
            if not margin["another"]:  # which is about the same as the one before
                is_behind = bool(after) and (behind or _FOR.match(fronts[place + 1]) is not None)
                about = (
                    after if is_behind else named[place] or ([] if _ALL.search(front) else about)
                )
                link = _after_name(front, about)
                is_direct = not is_behind and _LINK.fullmatch(link) is not None
                is_rule = is_rule or link != front or _RULE.match(front) is not None
            rest, before = sentence[margin.end() :], found.get(tuple(about), _Margin(0, 0, True))
            is_number = not (margin["factor"] or margin["percent"])
            has_unit = is_number and _UNIT.match(rest) and not _TRUTH.search(rest[:40])
            if _NO_AMOUNT.match(rest) or (has_unit and not is_direct):
                continue  # it is about the data: the shops within 5 km of the center
            error = float(margin["number"].replace(",", ""))
            kind = link if re.search("absolute|relative", link, re.I) else _NEXT.split(rest)[0][:25]
            is_share = is_number and "relative" in kind.lower()
            amount = error if is_number and (not is_share or "absolute" in kind.lower()) else 0
            share = error - 1 if margin["factor"] else error / 100 if margin["percent"] else 0
            found[tuple(about)] = _Margin(
                max(before.amount, amount),
                max(before.share, error if is_share else share),
                before.is_plain and is_direct and is_rule and not has_unit and not is_vague,
            )
        for fields, stated in found.items():
            for group in [self.own[field] for field in fields] or [self.general]:
                group.append(stated)
        return [field for fields in named for field in fields] or about

    def _exceptions(self, fronts: list[str], about: list[str]) -> tuple[set[str], bool]:
        """The fields that a sentence makes an exception of, and whether it leaves some unnamed."""
        found: list[str] = []
        is_vague = False
        for front in fronts:
            for clause in _EXACT.finditer(front) if "exact" in front.lower() else ():
                fields = _given(clause[0], self.own)
                if not fields and _IT.match(clause[0]):
                    fields = _given(front[: clause.start()], self.own)[-1:] or about
                found += fields
                self.others_are_exact |= not fields and _SOME.search(clause[0]) is not None
        for front in fronts[1:]:
            if exception := _EXCEPT.search(front):
                fields = _given(exception[1], self.own)
                found += fields
                is_vague |= not fields
        self.exact.update(found)
        return set(found), is_vague


def _margins(sentence: str) -> list[re.Match]:
    """The tolerances of a sentence. "Or 0.05" is one only if it follows another."""
    found: list[re.Match] = []
    for margin in _MARGIN.finditer(sentence):
        follows = found and _BETWEEN.fullmatch(sentence, found[-1].end(), margin.start())
        if follows or not margin["another"]:
            found.append(margin)
    return found


def _given(text: str, fields: Iterable[str]) -> list[str]:
    """The fields that a text names. "`hours`: the hours of those shifts" only names `hours`."""
    found = [field for field in fields if mentions(text, _last(field))]
    return [field for field in found if gives_name(text, _last(field))] or found


def _after_name(front: str, fields: list[str]) -> str:
    """What comes after the last of these fields in a text, or all of it if it has none."""
    either = "|".join(re.escape(_last(field)) for field in fields) or "$^"
    ends = [name.end() for name in re.finditer(rf"(?<![\w-])(?:{either})(?![\w-])", front)]
    return front[ends[-1] :] if ends else front


def _last(field: str) -> str:
    """The name of a field without those of the objects around it."""
    return field.rpartition(".")[2]


def applied(file: Path) -> list[Tolerance]:
    """Every tolerance in a Python file, judged by how the code uses it."""
    try:
        with warnings.catch_warnings():  # about its style, which is not our business
            warnings.simplefilter("ignore")
            tree = ast.parse(file.read_text(encoding="utf-8"))
    except (SyntaxError, ValueError):  # not Python 3, or not text
        return []
    finder = _Finder(tree)
    finder.visit(tree)
    return [
        Tolerance(line, value, kinds.pop() if len(kinds := used - {None}) == 1 else None)
        for (line, value), used in sorted(finder.found.items())
    ]


class _Finder(ast.NodeVisitor):
    def __init__(self, tree: ast.Module):
        self.found: dict[tuple[int, float], set[bool | None]] = {}
        self.taken: set[tuple[ast.AST, bool | None]] = set()
        self.constants = {
            target.id: node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }

    def take(self, expression: ast.AST | None, relative: bool | None = None) -> None:
        """Collect the numbers of an expression that is used as a tolerance."""
        if isinstance(expression, ast.Name):
            relative = _is_relative(expression.id) if relative is None else relative
            expression = self.constants.get(expression.id)
        # TOL = TOL * 2 leads back to itself
        if expression is None or (expression, relative) in self.taken:
            return
        self.taken.add((expression, relative))
        kinds = dict.fromkeys(ast.walk(expression), relative)
        for item in ast.walk(expression):
            for name, value in _named(item):
                if (kind := _is_relative(name)) is not None:
                    kinds.update(dict.fromkeys(ast.walk(value), kind))
            if isinstance(item, ast.Constant) and isinstance(item.value, int | float):
                if TINY < abs(item.value) < 1e300 and not isinstance(item.value, bool):
                    place = item.lineno, float(abs(item.value))
                    self.found.setdefault(place, set()).add(kinds[item])
            elif isinstance(item, ast.Name) and _TOLERANCE.search(item.id):
                self.take(item, kinds[item])

    def visit_Assign(self, node: ast.Assign) -> None:  # TOLERANCE = 0.01
        for target in node.targets:
            if isinstance(target, ast.Name) and _TOLERANCE.search(target.id):
                self.take(node.value, _is_relative(target.id))
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:  # {"tolerance": 0.01}
        for name, value in _named(node):
            if _TOLERANCE.search(name):
                self.take(value, _is_relative(name))
        self.generic_visit(node)

    def visit_arguments(self, node: ast.arguments) -> None:  # def close(a, b, tol=0.01)
        names = [*node.posonlyargs, *node.args]
        with_default = names[len(names) - len(node.defaults) :]
        for name, value in [
            *zip(with_default, node.defaults, strict=True),
            *zip(node.kwonlyargs, node.kw_defaults, strict=True),
        ]:
            if _TOLERANCE.search(name.arg):
                self.take(value, _is_relative(name.arg))
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # approx(x, rel=0.01), allclose(a, b, rtol=0.01)
        close = _called(node) in _CLOSE_CALLS
        for name, value in _named(node):
            if _TOLERANCE.search(name) or (close and name in ("rel", "abs", "delta")):
                self.take(value, _is_relative(name))
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:  # abs(x - y) <= 0.01
        if len(node.ops) == 1 and isinstance(node.ops[0], ast.Lt | ast.LtE | ast.Gt | ast.GtE):
            one, other = node.left, node.comparators[0]
            for distance, limit in (one, other), (other, one):
                if _is_distance(distance) and not _is_distance(limit):
                    self.take(limit, _is_quotient(distance))
        self.generic_visit(node)


def _named(node: ast.AST) -> Iterator[tuple[str, ast.AST]]:
    """The values that have a name in {"rel": 0.01} or in f(rel=0.01)."""
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant):
                yield str(key.value), value
    elif isinstance(node, ast.Call):
        for keyword in node.keywords:
            yield keyword.arg or "", keyword.value


def _is_relative(name: str) -> bool | None:
    """Whether a name such as `rtol` or `abs` says that a tolerance is relative."""
    return True if _RELATIVE.search(name) else False if _ABSOLUTE.search(name) else None


def _called(node: ast.AST) -> str:
    function = node.func if isinstance(node, ast.Call) else None
    return getattr(function, "attr", getattr(function, "id", ""))


def _is_distance(node: ast.AST) -> bool:
    """Whether an expression says how far apart two values are: abs(x - y) / y, or max_error."""
    if isinstance(node, ast.Name):
        return _DISTANCE.search(node.id) is not None
    return any(_called(item) in _ABS_CALLS for item in ast.walk(node))


def _is_quotient(distance: ast.AST) -> bool | None:
    """True for abs(x - y) / y, abs((x - y) / y) and rel_error. Others do not tell."""
    if isinstance(distance, ast.Name):
        return _is_relative(distance.id)
    if isinstance(distance, ast.Call) and _called(distance) in _ABS_CALLS and distance.args:
        distance = distance.args[0]
    in_percent = any(isinstance(n, ast.Constant) and n.value == 100 for n in ast.walk(distance))
    is_share = isinstance(getattr(distance, "op", None), ast.Div) and not in_percent
    return True if is_share else None
