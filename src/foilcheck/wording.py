"""Decide whether the instructions mention a path or a name, or ask for an order or a score."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import PurePosixPath

_PATH = re.compile(r"(?<![\w.:/])/(?:[\w.@%+-]+/)*[\w.@%+-]*[\w@%+-]/?")
# APP = Path("/app") or APP=/app, and then APP / "out.json", f"{APP}/out.json" or $APP/out.json
_FOLDER = re.compile(
    r"""\b(\w+)(?:: [\w.\[\]]+)?\s*=\s*(?:[\w.]+\()*(?:["']\w+["'],\s*)?["']?(/[\w./@%+-]*)"""
)
_JOINED = re.compile(
    r"""(?:["'](/[\w./@%+-]*)["']|\b(\w+))\)?\s*(?:[/,]|\.joinpath\()\s*"""
    r"""["']([\w@%+-][\w./@%+-]*)["']"""
)
_FILLED = re.compile(r"\$?\{(\w+)\}|\$(\w+)")
# out/<name>.csv, out/{name}.csv, out/*.csv, out/YYYY-MM-DD.csv and out/part_k.csv
_PATTERN = re.compile(r"(?<![\w*])(?:[\w./~*-]|<[\w -]+>|\{\w+\})+\.\w+")
# After one of these, the next words are names: "with the columns shift and hours"
_NAMING = r"\b(?i:keys?|columns?|fields?|headers?|propert(?:y|ies)|attributes?|named|called)\b"
_FILE = re.compile(
    r"[\w./-]*\w\.(?:csv|tsv|jsonl?|txt|md|py|sh|toml|ya?ml|xml|npy|npz|h5|parquet)\b"
)
_HERE = re.compile(r"\b(?:current|working) (?:directory|folder)\b", re.I)
_SOME_FOLDER = re.compile(r"(?<![\w./-])(?:\./)?[\w-]+/(?:[\w./-]*\.\w|(?=[`\"'\s]))")
# Most words in -est are superlatives. "To the nearest 0.01" is about rounding.
_EXTREME = (
    r"(?:most|least|best|worst|top|high|low|nearest(?:(?<!to the nearest)|(?! \S))"
    r"|(?!(?:nearest|test|pytest|rest|request|manifest|digest|interest|forest|harvest|contest"
    r"|guest|west)\b)[a-z]+est)"
)
_ORDER = re.compile(
    r"(?<![\w-])(?:sort(?:s|ed|ing)?(?! (?:codes?|of)\b)|rank(?:s|ed|ings?)?|order(?:ed|ing)?"
    r"|(?:a|de)scending|(?:in|de)creasing|alphabetical(?:ly)?|chronological(?:ly)?|A to Z"
    r"|as they appear|in the (?:same|given|original) sequence"
    rf"|{_EXTREME}(?: \w+){{0,2}} (?:first|last|at the (?:top|start|beginning|end|bottom))"
    rf"|{_EXTREME}(?: \w+){{0,4}} to (?:the )?{_EXTREME}"
    rf"|(?:(?:start|begin)\w* (?:with|from)|first (?:row|line|entry)\b[^.\n]{{0,40}})"
    rf" the {_EXTREME}"
    r")\b",
    re.I,
)
# Any order will do, or it is about something else: one row per order, or a second order model
_NO_ORDER = re.compile(
    r"\b(?:any|no particular|regardless of(?: the| their)?|an|one|per|each|every|of the|out of"
    r"|purchase|customer|work|court|first|second|third|higher|column) order\b"
    r"|\border\b[^.,]{0,30}\b(?:does not|doesn't|is not|isn't|irrelevant|free|ignored)\b"
    r"|\border (?:to|for|from|of (?:magnitude|\d+)|(?:number|id|date|amount|total|item)s?)\b"
    r"|\b(?:quantity|amount|units|items|products) ordered\b|\bordered by (?:each|every|an?)\b",
    re.I,
)
# An F1 of at least 0.7 or a mean error below 5%, but not the accuracy of the shops with at
# least 50 orders. Most scores are shares, with a minimum. An error can be any number.
_MINIMUM = r"(?:at least|above|exceed|reach|(?:more|greater|higher) than|[>≥]=?)[ `$]*"
_MAXIMUM = r"(?:at most|below|under|not exceed|(?:less|smaller|lower) than|[<≤]=?)[ `$]*"
_SHARE = r"[\d.]+ ?(?:%|per ?cent\b)"
_SCORE = re.compile(
    r"\b(?:F[- ]?1|F[- ]?(?:score|measure)|accuracy|precision|recall|AUC|AUROC|MCC|kappa|ARI|NMI"
    r"|Rand index|mutual information|IoU|Jaccard|Dice|R\^?2|R²|R[- ]squared|correlation|Spearman"
    rf"|Pearson|Kendall|BLEU|ROUGE)\b.{{0,60}}?{_MINIMUM}(?:0?\.\d|{_SHARE})"
    r"|\b(?:RMSE|MSE|MAE|MAPE|log[- ]loss|error rate"
    r"|(?:mean|average|median|overall)\b.{0,40}\berror)\b"
    rf"(?:(?! with ).){{0,60}}?{_MAXIMUM}\d"
    rf"|\berrors?\b.{{0,40}}?{_MAXIMUM}[\d.]+[^,;]{{0,20}} on average\b"
    rf"|\b(?:at least [\w.-]+(?: ?%| per ?cent)?(?: out)?|{_SHARE}) of\b.*\b(?:be|are|is)\b"
    rf".*\b(?:right|correct)\b|\bat least {_SHARE} (?:right|correct)\b"
    r"|\b(?:at most|up to|no more than) [\w.]+(?: ?%)? (?:\w+ ){0,3}"
    r"(?:wrong|incorrect|mistakes?)\b",
    re.I,
)
# Shops with an accuracy below 0.5 may be left out, and a shop is good if it has one above 0.9.
_SELECTION = re.compile(
    r"\b(?:leave|keep|drop|exclude|ignore|discard|remove|skip)\b(?!-)"  # leave-one-out accuracy
    r"|\b(?:count|find|list|select|choose|take|use|report|give|name)(?: only)? (?:the|all|every"
    r"|each)\b.*\b(?:with|whose|that|where)\b"
    r"|^(?!.*\b(?:you|your|answers?|submissions?|predictions?|accepted|pass(?:es|ed)?|grade[rd]?)\b)"
    r".*\b(?:if|when|whether|whose|(?<!, )where)\b",
    re.I,
)
_WRAP = re.compile(r"(?<!\n)\n(?![ \t]*(?:\n|[-*+#|>]|\d+[.)]))")  # within a paragraph
_STOP = re.compile(r"(?<=[.!?])\s+(?=[A-Z`*\"(])")
_GAP = re.compile(r"<[^>]+>|\{\w+\}|\*|([YMDHSNX])\1+|(?<=[_-])[ijkmnN](?=[./])")
# YYYY-MM, day_<n>, {city}_mean and part_k, each with blanks for a text or for a number
_FORM = re.compile(r"(?:[\w:.-]|<[\w -]+>|\{\w+\})+")
_BLANK = re.compile(
    r"(<[^>]+>|\{\w+\})|(?<![^\W\d_YMDHS])([YMDHSWNX])\2+(?![^\W\d_YMDHS])|(?<=[_-])[ijkmnN](?!\w)"
)
_RANGE = re.compile(
    r"(?<![\w.-])(\d+)\W{0,2}(?: ?(?:to|through|until) |\u2013|-|\u2026|\.\.+)\W{0,2}(\d+)(?![\w-])"
)


def paths(text: str) -> list[str]:
    """Absolute paths in a text, without the full stop that may end the sentence."""
    return list(dict.fromkeys(_PATH.findall(text)))


def paths_in_code(code: str) -> list[str]:
    """Absolute paths in a script, also those that it puts together from two texts."""
    code = "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("#"))
    folders = {name: folder.rstrip("/") for name, folder in _FOLDER.findall(code)}
    code = _FILLED.sub(lambda found: folders.get(found[1] or found[2], found[0]), code)
    joined = [
        f"{start.rstrip('/')}/{file}"
        for text, name, file in _JOINED.findall(code)
        if (start := text or folders.get(name)) is not None and not PurePosixPath(start).suffix
    ]
    return list(dict.fromkeys(paths(code) + joined))


def place(text: str, name: str) -> int:
    """Where a name first appears as a whole word, or -1: `rate` is not in `tax_rate`."""
    start = text.find(name) if name else -1
    while start != -1:
        end = start + len(name)
        if not re.search(r"[\w-]", text[max(start - 1, 0) : start] + text[end : end + 1]):
            return start
        start = text.find(name, start + 1)
    return -1


def mentions(text: str, name: str) -> bool:
    return place(text, name) != -1


def gives_name(text: str, name: str) -> bool:
    """Whether a text gives a name as a name: `hours` can also be just a word of a sentence."""
    text = _FILE.sub(" ", _PATH.sub(" ", text))  # `hours.csv` says nothing about a column
    if not (name.isalpha() and name.islower()):  # `n_hours` or `totalHours` is no such word
        return mentions(text, name)
    if any(mentions(code, name) for code in re.split("`+", text)[1::2]):
        return True
    word = rf"\b{re.escape(name)}\b"
    forms = (
        rf"[\"'*<\[{{]{word}|{word}[\"'*>\]}}:]",  # "hours" or hours:
        rf"[|=]\s?{word}|{word}\s?[|=]",  # hours = end - start
        rf"\S,{word}|{word},\S",  # shift,hours
        rf"^\s*(?:[-*+]|\d+[.)])\s+{word}",  # - hours (number)
        rf"{_NAMING}[\s\S]{{0,300}}?{word}|{word}\s+{_NAMING}",
    )
    return any(re.search(form, text, re.M) for form in forms)


def describes(text: str, name: str) -> bool:
    """Whether a text gives a name by its form or in a series, and not one by one.

    `2025-03` has the form `YYYY-MM`, `day_3` that of `day_<n>`, and `q2` comes in `q1` to `q4`.
    """
    if any(form.fullmatch(name) for form in _forms(text)):
        return True
    for number in re.finditer(r"\d+", name):
        start, end = name[: number.start()], name[number.end() :]
        if start or end:
            other = rf"(?<![\w-]){re.escape(start)}(\d+){re.escape(end)}(?![\w-])"
            others = [int(found) for found in re.findall(other, text)] if start in text else []
            ends = [(min(others), max(others))] if others else []
        else:
            ends = [(int(first), int(last)) for first, last in _RANGE.findall(text)]
        if any(first < int(number[0]) < last for first, last in ends):
            return True
    return False


@lru_cache
def _forms(text: str) -> list[re.Pattern]:
    """The forms of names in a text, such as `YYYY-MM`. `<name>` alone fits everything."""
    found = []
    for form in dict.fromkeys(_FORM.findall(text)):
        form = form.upper() if "yyyy" in form else form
        blanks = list(_BLANK.finditer(form))
        if blanks and (
            re.search(r"[^\W_]", _BLANK.sub("", form)) or any(blank[2] for blank in blanks)
        ):
            pattern, end = "", 0
            for blank in blanks:
                filled = ".+" if blank[1] else rf"\d{{{len(blank[0])}}}" if blank[2] else r"\d+"
                pattern, end = pattern + re.escape(form[end : blank.start()]) + filled, blank.end()
            found.append(re.compile(pattern + re.escape(form[end:].rstrip(".:"))))
    return found


def mentions_file(text: str, path: str, start: str = "/app") -> bool:
    """Whether a text names a file, alone, with a pattern or as one of a series.

    `start` is the folder where the reader of the text works.
    """
    return (
        _names(text, path) or _has_a_pattern_for(text, path, start) or _is_in_a_series(text, path)
    )


def _names(text: str, path: str) -> bool:
    """Whether a text has the path of a file, or the end of it."""
    if PurePosixPath(path).name not in text:  # true of nearly every file, and quick to see
        return False
    whole = rf"(?<![\w./-]){re.escape(path)}|{_relative(PurePosixPath(path))}"
    return re.search(rf"(?:{whole})(?![\w-]|\.\w)", text) is not None


def _has_a_pattern_for(text: str, path: str, start: str) -> bool:
    """`<name>.csv` alone is about the folders that the text names, and not about any other."""
    fitting = [says_where for pattern, says_where in _patterns(text) if pattern.fullmatch(path)]
    if not fitting or any(fitting) or mentions_folder(text, path):
        return bool(fitting)
    folder = PurePosixPath(path).parent
    if _HERE.search(text):
        return folder == PurePosixPath(start)
    names_none = not paths(text) and not _SOME_FOLDER.search(text)
    return names_none and PurePosixPath(start) in (folder, *folder.parents)


@lru_cache
def _patterns(text: str) -> list[tuple[re.Pattern, bool]]:
    """The patterns for files in a text, and whether each one also names a folder."""
    found = []
    text = re.sub(r"\*\*(?!/)", "", text)  # bold, and not folders within folders
    for pattern in _PATTERN.findall(text):
        parts = _GAP.sub("\0", pattern.lstrip("./~").replace("**/", "\1")).split("/")
        if any("\0" in part for part in parts):
            exact = re.escape("/".join(parts)).replace("\0", "[^/]+").replace("\1", "(?:.+/)?")
            start = "/" if pattern.startswith("/") else "(.*/)?"
            says_where = any("\0" not in part for part in parts[:-1])
            found.append((re.compile(start + exact), says_where))
    return found


def _is_in_a_series(text: str, path: str) -> bool:
    """Whether a numbered file comes between two in a text: `part_1.csv` to `part_9.csv`."""
    folder, name = PurePosixPath(path).parent, PurePosixPath(path).name
    for number in re.finditer(r"\d+", name):
        start, end = name[: number.start()], name[number.end() :]
        if start in text and end in text:
            others = re.findall(rf"(?<![\w.-]){re.escape(start)}(\d+){re.escape(end)}", text)
            named = [int(n) for n in others if _names(text, f"{folder}/{start}{n}{end}")]
            if named and min(named) < int(number[0]) < max(named):
                return True
    return False


def mentions_folder(text: str, path: str) -> bool:
    """Whether a text names the folder of a file, or one above it more specific than `/app`."""
    named = {PurePosixPath(found) for found in paths(text)}
    folder = PurePosixPath(path).parent
    above = [parent for parent in folder.parents if len(parent.parts) > 2]
    return any(
        parent in named or (parent.name in text and _names_relative(text, parent))
        for parent in (folder, *above)
    )


def _names_relative(text: str, folder: PurePosixPath) -> bool:
    """Whether a text has `data/`, the folder `data` or the `data` folder."""
    here, noun = _relative(folder), "(?i:folder|directory)"
    forms = rf"{here}/(?![\w.<{{*])|{noun}\W{{1,2}}{here}\b|{here}\W{{1,2}}{noun}\b"
    return bool(folder.name) and re.search(forms, text) is not None


def _relative(path: PurePosixPath) -> str:
    """A pattern for the path or the end of it, such as `data`, `./data` or `app/data`."""
    folders = ""
    for part in path.parts[1:-1]:
        folders = f"(?:{folders}{re.escape(part)}/)?"
    return rf"(?<![\w./-])(?:[.~]/)?{folders}{re.escape(path.name)}"


def sentences(text: str) -> list[list[str]]:
    """The sentences of each paragraph and of each item of a list."""
    return [_STOP.split(paragraph) for paragraph in _WRAP.sub(" ", text).splitlines()]


def wants_a_score(text: str) -> str:
    """The sentence that asks for a score of the whole answer, such as `F1 of at least 0.7`."""
    found = (
        sentence
        for paragraph in sentences(text)
        for sentence in paragraph
        if _SCORE.search(sentence) and not _SELECTION.search(sentence)
    )
    return next(found, "").strip()


def wants_an_order(text: str) -> bool:
    """Whether a text asks for an order, such as `sorted by name` or `largest first`."""
    return _ORDER.search(_NO_ORDER.sub("", text)) is not None
