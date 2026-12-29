"""Check that a grader accepts right work, rejects wrong work, and does so every time."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from foilcheck import image, numbers
from foilcheck.compare import differences, right_part
from foilcheck.documents import Files, as_number, documents, leaves, unreadable
from foilcheck.harbor import (
    NO_ANSWER,
    NOTHING,
    REFERENCE,
    Harbor,
    Result,
    Submission,
    grader_paths,
)
from foilcheck.report import NOTE, OK, PROBLEM, SKIPPED, Report, listed, plural
from foilcheck.submissions import (
    MAX_FIELDS,
    MAX_FILES,
    derive,
    derive_together,
    long_numbers,
    untried_fields,
)
from foilcheck.task import Task
from foilcheck.wording import mentions_folder

RIGHT = "Right work must score 1"
WRONG = "Wrong work must score 0"
STORED = "The answer stored in the grader"

NO_REWARD = (
    "The grader gave no verdict. Harbor leaves such a run out of the average instead of\n"
    "counting it as a failure."
)


def check(task: Task, harbor: Harbor, repeat: int = 3) -> Report:
    report = Report(task.name, "grader")

    # Each solution runs several times, because one lucky run looks like proof.
    foils = {f"foil {name}": folder for name, folder in task.foils.items()}
    others = {f"alternative {name}": folder for name, folder in task.alternatives.items()}
    solutions = [replace(REFERENCE, times=repeat), NOTHING]
    solutions += [
        Submission(name, overlay=folder, times=repeat) for name, folder in (foils | others).items()
    ]
    runs = harbor.grade(task, solutions)
    (nothing,) = runs[NOTHING.name]
    right = next((run for run in runs[REFERENCE.name] if run.passed), None)
    written = right.made_over(nothing) if right else {}
    answer = harbor.needed(task, written)
    extra = [path for path in written if path not in answer]

    # Then submissions made from the answer, which only have to be put in place.
    named = [path for path in answer if task.names(path)]
    cases = derive(answer, task.instruction, named, _copied_numbers(task, answer))
    control = Submission("the finished files", files=answer)
    made = [Submission(case.name, files=case.files) for case in cases]
    graded = harbor.grade(task, [control, *made] if made else [])
    if made and not graded[control.name][0].passed:
        why = "The grader rejects the finished files unless the solution runs, so it looks at more."
        report.add(RIGHT, SKIPPED, "rewritten and damaged files", why)
        cases = []
    # One line is enough about a file that the grader does not miss.
    gone = [case for case in cases if case.path not in case.files]
    missed = {case.path for case in gone if not graded[case.name][0].passed}
    ignored = {case.path for case in gone} - missed
    cases = [case for case in cases if case.path not in ignored or case in gone]
    # But it may still look into them, and only do without some of a group.
    group = [path for path in sorted(answer) if path not in missed and not task.names(path)]
    if ignored.intersection(group):
        together = derive_together(answer, group, task.instruction)
        graded |= harbor.grade(task, [Submission(case.name, files=case.files) for case in together])
        cases += together

    _judge_right(report, REFERENCE.name, runs[REFERENCE.name])
    if right is None:
        for hint in _why_reference_fails(task, runs[REFERENCE.name][0]):
            report.add(RIGHT, NOTE, hint)
    for name in others:
        _judge_right(report, name, runs[name])
    for case in cases:
        if case.should_pass:
            _judge_right(report, case.name, graded[case.name], case.lesson, case.minor)

    # Not even the reference writes the first ones, and the grader does not miss the others.
    optional = [*(right.missing if right else ()), *extra]
    for name in foils:
        _judge_foil(report, name, runs[name], answer, nothing, optional, task.instruction)
    if not foils:
        report.add(WRONG, SKIPPED, "a wrong method", "Add one in foils/<name>/ to try it.")
    _judge_wrong(report, NOTHING.name, [nothing], "An agent that does nothing passes.", part=0)
    unchecked = set()
    for case in cases:
        # One line is enough about a field that the grader does not check.
        if not case.should_pass and (case.path, case.field) not in unchecked:
            tried = graded[case.name]
            part = 1 if case.small else right_part(answer, case.files, task.instruction)
            _judge_wrong(report, case.name, tried, case.lesson, case.minor, part)
            if case.field and not case.minor and tried[0].passed:
                unchecked.add((case.path, case.field))

    if asked := [path for path in extra if mentions_folder(task.instruction, path)]:
        why = "The instructions name the folder, but the grader does not miss anything in it."
        report.add(WRONG, NOTE, f"mistakes in {listed(asked)}", why)
    if by_products := [path for path in extra if path not in asked]:
        why = "Not named in the instructions, and not missed by the grader."
        report.add(WRONG, SKIPPED, f"mistakes in {listed(by_products)}", why)
    if closed := unreadable(answer):
        why = "Only JSON, CSV, TSV and one short line of text can be taken apart."
        report.add(WRONG, SKIPPED, f"small mistakes in {listed(closed)}", why)
    if len(answer) > MAX_FILES:
        what = f"mistakes in {plural(len(answer) - MAX_FILES, 'more file')}"
        report.add(
            WRONG, SKIPPED, what, f"Only the first {MAX_FILES} files are damaged one by one."
        )
    if untried := untried_fields(answer, task.instruction):
        why = f"Only the first {MAX_FIELDS} fields of a file are damaged one by one."
        report.add(WRONG, SKIPPED, f"wrong values in {listed(untried)}", why)
    if right is None:
        report.add(WRONG, SKIPPED, "damaged files", "There is no accepted answer to start from.")
    elif not answer:
        report.add(WRONG, SKIPPED, "damaged files", NO_ANSWER)
    _compare_stored_numbers(report, task, answer)
    report.summary = f"{plural(harbor.graded, 'submission')} graded by Harbor {harbor.version}"
    return report


def _copied_numbers(task: Task, answer: Files) -> set[str]:
    """The long numbers of the answer that the input already has."""
    wanted = long_numbers(answer)
    found: set[str] = set()
    for file in (task.path / "environment").rglob("*") if wanted else ():
        if file.is_file() and file.stat().st_size <= image.MAX_FILE:
            text = image.as_text(file.read_bytes()) or ""
            found |= wanted.intersection(numbers.in_text(text, grouped=False))
    return found


def _judge_right(
    report: Report, name: str, runs: Sequence[Result], lesson: str = "", minor: bool = False
) -> None:
    failed = [run for run in runs if not run.passed]
    if not failed:
        report.add(RIGHT, OK, f"{name}{_times(runs)}")
        return
    detail = [lesson, _what_changed(runs), *_complaint(failed[0])]
    status = NOTE if minor else PROBLEM
    report.add(RIGHT, status, f"{name}: {_scores(runs)}", "\n".join(filter(None, detail)))


def _judge_wrong(
    report: Report,
    name: str,
    runs: Sequence[Result],
    lesson: str,
    minor: bool = False,
    part: float = 1,
) -> None:
    if all(run.reward == 0 for run in runs):
        report.add(WRONG, OK, f"{name}{_times(runs)}")
    elif any(run.reward is None for run in runs):
        silent = next(run for run in runs if run.reward is None)
        report.add(WRONG, PROBLEM, f"{name}: {_scores(runs)}", "\n".join(_complaint(silent)))
    elif any(run.passed for run in runs):
        detail = "\n".join(filter(None, (lesson, _what_changed(runs))))
        report.add(WRONG, NOTE if minor else PROBLEM, f"{name}: {_scores(runs)}", detail)
    else:
        # Most of the reward is only fine if that much of the answer is right.
        most = max(run.reward or 0 for run in runs)
        status = PROBLEM if most >= 0.5 and most > part + 0.01 else NOTE
        detail = "Partial credit for wrong work."
        if status == PROBLEM:
            detail += f" Only {part:.0%} of the answer is right."
        report.add(WRONG, status, f"{name}: {_scores(runs)}", detail)


def _judge_foil(
    report: Report,
    name: str,
    runs: Sequence[Result],
    answer: Files,
    nothing: Result,
    optional: Sequence[str],
    instruction: str,
) -> None:
    for run in runs:
        # A foil that crashes scores 0 for the wrong reason, and proves nothing.
        missing = [path for path in run.missing if path not in optional]
        if run.error or missing:
            reason = run.error or f"It did not write {listed(missing)}."
            report.add(WRONG, PROBLEM, f"{name}: did not finish", reason)
            return
    made = runs[0].made_over(nothing)
    different = differences(answer, made, instruction)
    if answer and not different:
        lesson = "It gives the same answer as the reference solution, so it is not a foil."
        report.add(WRONG, PROBLEM, name, lesson)
        return
    shown = f" ({listed(different, 2)})" if different else ""
    lesson = "The grader cannot tell this method from the right one."
    part = right_part(answer, made, instruction) if answer else 0
    _judge_wrong(report, name + shown, runs, lesson, part=part)


def _times(runs: Sequence[Result]) -> str:
    return f", {len(runs)} times" if len(runs) > 1 else ""


def _scores(runs: Sequence[Result]) -> str:
    scores = ["no reward" if run.reward is None else f"{run.reward:g}" for run in runs]
    return f"scored {', '.join(scores)}" if scores != ["no reward"] else "no reward"


def _what_changed(runs: Sequence[Result]) -> str:
    """When the verdict varies, tell whether the grader or the solution is to blame."""
    if len({run.reward for run in runs}) < 2:
        return ""
    if all(run.files == runs[0].files for run in runs):
        return "The files were the same every time, so the grader changes its verdict."
    return "The solution wrote something else each time, and the grader does not allow for it."


def _complaint(run: Result) -> list[str]:
    lines = [NO_REWARD if run.reward is None else "", *run.failures[:2], run.error]
    return [line for line in lines if line]


def _why_reference_fails(task: Task, run: Result) -> list[str]:
    absent = [path for path in run.missing if path in task.artifacts]
    hints = [f"it did not write {path}, which task.toml collects" for path in absent]
    return hints + [
        f"{file.relative_to(task.path)} names {path}, which is not in `artifacts`"
        for file, path in _undelivered(task)
    ]


def _undelivered(task: Task) -> list[tuple[Path, str]]:
    """Paths that a separate grader names and never receives."""
    if not task.separate_grader:
        return []
    dockerfile = task.path / "tests" / "Dockerfile"
    baked_in = dockerfile.read_text(encoding="utf-8") if dockerfile.is_file() else ""

    def delivered(path: str) -> bool:
        folders = [item.rstrip("/") + "/" for item in task.artifacts]
        whole = path.rstrip("/") + "/"
        return any(whole.startswith(item) or item.startswith(whole) for item in folders)

    found = grader_paths(task)
    return [(file, path) for file, path in found if not delivered(path) and path not in baked_in]


def _compare_stored_numbers(report: Report, task: Task, files: Files) -> None:
    """Look for typing slips: numbers in tests/ that almost match the reference solution."""
    answers = [
        numbers.Answer.read(field, str(leaf).strip())
        for _, document in documents(files)
        for field, leaf in leaves(document.value)
        if as_number(leaf) is not None
    ]
    known = sorted((answer for answer in answers if answer), key=lambda answer: answer.value)
    for file in sorted((task.path / "tests").rglob("*")):
        text = image.as_text(file.read_bytes()) if file.is_file() else None
        slips = {
            token: f"{token} instead of {close.value:g}"
            for token in numbers.in_text(text or "", grouped=False)
            if (close := numbers.almost(token, known))
        }
        if slips:
            count = plural(len(slips), "number")
            what = f"{file.relative_to(task.path)} has {count} close to the solution's, not equal"
            detail = f"{listed(slips.values(), 3)}\nThe tolerance hides the difference."
            report.add(STORED, NOTE, what, detail)
