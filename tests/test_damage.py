"""Damage the example tasks on purpose, one thing at a time, and expect to be told."""

from __future__ import annotations

import base64
import gzip
import json
import random
import shutil
import time
import zlib
from dataclasses import replace
from pathlib import Path

import local
import pytest
from conftest import EXAMPLES

from foilcheck import grader, image, leaks, spec
from foilcheck.harbor import Submission
from foilcheck.report import NOTE, OK, PROBLEM, SKIPPED, Report
from foilcheck.task import FoilcheckError, Task

NIGHT, PARCELS = "night-shifts", "parcel-carriers"
TESTS, TOML, INSTRUCTION = "tests/test_outputs.py", "task.toml", "instruction.md"


def edit(file: Path, old: str, new: str) -> None:
    text = file.read_text()
    assert text.count(old) == 1, f"{old!r} appears {text.count(old)} times in {file.name}"
    file.write_text(text.replace(old, new))


def shown(report, status: str = PROBLEM) -> str:
    findings = [finding for finding in report.findings if finding.status == status]
    return "\n".join(f"{finding.what}\n{finding.detail}" for finding in findings)


@pytest.mark.parametrize("name", [NIGHT, PARCELS])
@pytest.mark.parametrize("check", [grader.check, leaks.check, spec.check])
def test_the_examples_have_no_problems(example, harbor, name, check):
    report = check(Task.load(example(name)), harbor)
    assert not shown(report) and not shown(report, NOTE), report.as_text()


@pytest.mark.parametrize(
    ("name", "file", "edits", "expected"),
    [
        pytest.param(
            NIGHT, TOML, {'["/app/totals.json"]': "[]"},
            "the reference solution: scored 0",
            id="the answer never reaches the grader",
        ),
        pytest.param(
            NIGHT, TESTS, {'{"abs": 0.01}': '{"rel": 0.01}'},
            "foil same-zone (hours: 10139.9167 instead of 10126.9167): scored 1",
            id="the tolerance lets the wrong method in",
        ),
        pytest.param(
            NIGHT, TESTS, {
                "assert submitted == pytest.approx(ANSWER[name], **TOLERANCE[name])":
                "assert not abs(submitted - ANSWER[name]) > 0.01",
            },
            "every number set to NaN: scored 1",
            id="NaN passes",
        ),
        pytest.param(
            NIGHT, TESTS, {"assert submitted == ANSWER[name]": "assert submitted"},
            "shifts wrong, the rest right: scored 1",
            id="a field is not checked",
        ),
        pytest.param(
            NIGHT, TESTS, {
                "assert submitted == pytest.approx(ANSWER[name], **TOLERANCE[name])":
                "assert submitted >= ANSWER[name] - 0.01",
            },
            "hours too high, the rest right: scored 1",
            id="only one side is checked",
        ),
        pytest.param(
            NIGHT, TESTS, {
                "assert submitted == pytest.approx(ANSWER[name], **TOLERANCE[name])":
                "assert round(submitted, 2) == submitted or submitted == ANSWER[name]",
            },
            "numbers off by half of what the instructions allow: scored 0",
            id="every decimal has to be the same",
        ),
        pytest.param(
            NIGHT, "tests/test.sh", {
                "echo 0 > /logs/verifier/reward.txt":
                "echo 0 > /logs/verifier/reward.txt\n"
                "[ -e /app/totals.json ] && echo 0.9 > /logs/verifier/reward.txt",
            },
            "every number set to 0: scored 0.9\nPartial credit for wrong work. Only 0% of",
            id="most of the reward is for the format",
        ),
        pytest.param(
            NIGHT, "tests/test.sh", {"echo 0 >": "echo 1 >"},
            "nothing at all: scored 1",
            id="everything passes",
        ),
        pytest.param(
            NIGHT, INSTRUCTION, {"within 0.01 of": "within 5% of"},
            "numbers off by half of what the instructions allow: scored 0",
            id="the instructions promise a wider tolerance",
        ),
        pytest.param(
            NIGHT, TESTS, {'{"abs": 0.01}': '{"rel": 0.01}'},
            "hours off by ten times what the instructions allow, the rest right: scored 1",
            id="the tolerance is wider than the instructions promise",
        ),
        pytest.param(
            NIGHT, TESTS, {"object_pairs_hook=unique)[name]": ").get(name, ANSWER[name])"},
            "shifts missing, the rest right: scored 1",
            id="a field may be missing",
        ),
        pytest.param(
            PARCELS, TESTS, {
                "read(SUBMISSION).keys() == read(ANSWER).keys()":
                "read(SUBMISSION).keys() >= read(ANSWER).keys()",
            },
            "one row too many: scored 1",
            id="rows that nobody asked for are not noticed",
        ),
        pytest.param(
            PARCELS, TESTS, {
                "    submitted = read(SUBMISSION)\n":
                "    right = read(ANSWER)\n"
                "    names = sorted(right, key=lambda name: value(right[name][column]))\n"
                "    rows = read(SUBMISSION).values()\n"
                "    cells = sorted((row[column] for row in rows), key=float)\n"
                "    submitted = {name: {column: cell} for name, cell in zip(names, cells)}\n",
            },
            "right values in the wrong rows: scored 1",
            id="the values are compared without their rows",
        ),
        pytest.param(
            NIGHT, "tests/test.sh", {"echo 0 > /logs/verifier/reward.txt": ""},
            "nothing at all: no reward",
            id="the grader stops without a verdict",
        ),
        pytest.param(
            NIGHT, "foils/same-zone/solve.py", {"import csv": ""},
            "foil same-zone: did not finish",
            id="the foil crashes",
        ),
        pytest.param(
            NIGHT, TESTS, {'{"abs": 0.01}': '{"abs": 0.001}'},
            "alternative skipped-hour: scored 0",
            id="another right method is rejected",
        ),
        pytest.param(
            PARCELS, TESTS, {
                "read(SUBMISSION).keys() == read(ANSWER).keys()":
                "list(read(SUBMISSION)) == list(read(ANSWER))",
            },
            "rows in reverse order: scored 0",
            id="the order of the rows matters",
        ),
        pytest.param(
            PARCELS, TESTS, {
                "read(SUBMISSION).keys() == read(ANSWER).keys()":
                "read(SUBMISSION).keys() <= read(ANSWER).keys()",
                "for name, row in read(ANSWER).items():":
                "for name, row in ((name, read(ANSWER)[name]) for name in submitted):",
            },
            "the header without any rows: scored 1",
            id="missing rows are not noticed",
        ),
    ],
)  # fmt: skip
def test_grader_finds(example, harbor, name, file, edits, expected):
    folder = example(name)
    for old, new in edits.items():
        edit(folder / file, old, new)
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert expected in shown(report), report.as_text()


def test_one_line_is_enough_about_a_field_that_is_not_checked(example, monkeypatch):
    local.install(monkeypatch.setattr)
    folder = example(NIGHT)
    edit(
        folder / TESTS,
        '@pytest.mark.parametrize("name", ANSWER)',
        '@pytest.mark.parametrize("name", ["shifts"])',
    )
    report = grader.check(Task.load(folder), local.LocalHarbor(), repeat=1)
    found = [finding.what for finding in report.findings if finding.what.startswith("hours")]
    assert found == ["hours wrong, the rest right: scored 1"], report.as_text()


def test_a_mistake_in_one_field_may_cost_little(example, monkeypatch):
    local.install(monkeypatch.setattr)
    folder = example(NIGHT)
    edit(
        folder / "tests/test.sh",
        "echo 0 > /logs/verifier/reward.txt",
        "echo 0 > /logs/verifier/reward.txt\n"
        "grep -q 10126.9167 /app/totals.json && echo 0.9 > /logs/verifier/reward.txt",
    )
    report = grader.check(Task.load(folder), local.LocalHarbor(), repeat=1)
    assert "shifts wrong, the rest right: scored 0.9" in shown(report, NOTE), report.as_text()
    assert "wrong" not in shown(report)


def test_an_error_that_is_allowed_is_no_mistake_of_a_foil(example, monkeypatch):
    local.install(monkeypatch.setattr)
    folder = example(NIGHT)
    (folder / "foils/same-zone/solve.py").write_text(
        """open("/app/totals.json", "w").write('{"shifts": 7, "hours": 10126.92}')\n"""
    )
    edit(
        folder / "tests/test.sh",
        "echo 0 > /logs/verifier/reward.txt",
        "echo 0 > /logs/verifier/reward.txt\n"
        "grep -q 10126.92 /app/totals.json && echo 0.5 > /logs/verifier/reward.txt",
    )
    report = grader.check(Task.load(folder), local.LocalHarbor(), repeat=1)
    name = "foil same-zone (shifts: 7 instead of 1235): scored 0.5"
    assert name in shown(report, NOTE), report.as_text()


def test_a_long_number_from_the_input_may_have_to_match(example, monkeypatch):
    local.install(monkeypatch.setattr)
    folder = example(NIGHT)
    for name in ("solution/solve.py", "tests/answer.json"):
        edit(folder / name, '"shifts": ', '"start": 1735.4821936502, "shifts": ')
    for text, count in ("start,end\n1735.4821936502,1735.5\n", 0), ("start\n1735.5\n", 1):
        _leak(folder, "times.csv", text)
        report = grader.check(Task.load(folder), local.LocalHarbor(), repeat=1)
        assert report.as_text().count("numbers off by a trillionth: scored 0") == count


@pytest.mark.parametrize(
    ("name", "repeat", "complaint"),
    [
        (NIGHT, lambda text: text.replace("{", '{"shifts": 1, ', 1), "a name appears twice"),
        (
            PARCELS,
            lambda text: "orders," + text.strip().replace("\n", "\n1,"),
            "two columns have the same name",
        ),
    ],
    ids=["JSON", "table"],
)
def test_the_examples_reject_a_name_that_appears_twice(example, harbor, name, repeat, complaint):
    """The last value of such a name wins, so the first one could be anything."""
    task = Task.load(example(name))
    ((path, content),) = harbor.answer(task).items()
    twice = Submission("twice", files={path: repeat(content.decode()).encode()})
    (result,) = harbor.grade(task, [twice])["twice"]
    assert result.reward == 0 and complaint in "\n".join(result.failures), result


def test_grader_finds_a_text_that_is_only_searched_for(example, harbor):
    folder = example(NIGHT)
    for name in (TOML, INSTRUCTION):
        edit(folder / name, "/app/totals.json", "/app/answer.txt")
    (folder / "solution/solve.py").write_text('open("/app/answer.txt", "w").write("night")\n')
    (folder / TESTS).write_text(
        'def test_it():\n    assert "night" in open("/app/answer.txt").read()\n'
    )
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write("\nWrite one word: `day` or `night`.\n")
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert "the value inside a denial: scored 1" in shown(report), report.as_text()


def test_grader_finds_an_order_that_it_does_not_check(example, harbor):
    folder = example(PARCELS)
    edit(folder / INSTRUCTION, "in any order", "sorted by name")
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert "rows in the opposite order: scored 1" in shown(report, NOTE), report.as_text()


def test_grader_explains_what_never_arrives(example, harbor):
    folder = example(NIGHT)
    edit(folder / TOML, '["/app/totals.json"]', "[]")
    report = grader.check(Task.load(folder), harbor, repeat=1)
    hint = "tests/test_outputs.py names /app/totals.json, which is not in `artifacts`"
    assert hint in shown(report, NOTE)


def test_a_grader_in_the_container_of_the_agent(example, harbor):
    folder = shared_grader(example(NIGHT))
    edit(folder / TOML, '["/app/totals.json"]', '["/app/run.log"]')  # for people to read
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert not shown(report) and not shown(report, NOTE), report.as_text()
    assert "hours wrong, the rest right" in shown(report, OK)

    edit(folder / INSTRUCTION, "totals.json", "total.json")
    assert "file /app/totals.json" in shown(spec.check(Task.load(folder), harbor))


def test_an_artifact_that_not_even_the_reference_writes(example, harbor):
    folder = example(NIGHT)
    edit(folder / TOML, '["/app/totals.json"]', '["/app/totals.json", "/app/plot.png"]')
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert not report.problems, report.as_text()


def test_grader_finds_a_verdict_that_changes(example, harbor):
    folder = example(NIGHT)
    edit(folder / TESTS, '{"abs": 0.01}', '{"abs": __import__("random").choice([0, 99])}')
    report = grader.check(Task.load(folder), harbor, repeat=6)
    assert "The files were the same every time, so the grader changes its verdict." in shown(report)


def test_grader_finds_a_typing_slip(example, harbor):
    folder = example(PARCELS)
    edit(folder / "tests/answer.csv", "0.855996", "0.855969")
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert not report.problems
    assert "0.855969 instead of 0.855996" in shown(report, NOTE)


def shared_grader(folder: Path) -> Path:
    """Let the grader run in the container of the agent, like many tasks do."""
    edit(folder / TOML, 'environment_mode = "separate"', "")
    (folder / "tests" / "Dockerfile").unlink()
    with (folder / "environment" / "Dockerfile").open("a") as dockerfile:
        dockerfile.write("RUN pip install pytest==8.4.1 pytest-json-ctrf==0.3.5\n")
    return folder


def _leak(folder: Path, name: str, content: str | bytes) -> None:
    file = folder / "environment" / "data" / name
    file.write_bytes(content.encode() if isinstance(content, str) else content)


ANSWER = '{"shifts": 1235, "hours": 10126.9167}'


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("notes.json", ANSWER),
        ("README.txt", "The last draft had 1,235 shifts, and 10126.92 hours in all."),
        ("cache.gz", gzip.compress(ANSWER.encode())),
        ("notes.txt", base64.b64encode(ANSWER.encode())),
        ("notes.txt", ANSWER.encode("utf-16")),
        ("5f2c81", zlib.compress(b"blob 37\0" + ANSWER.encode())),
        ("report.pdf", b"%PDF-1.7\nstream\n" + zlib.compress(ANSWER.encode()) + b"\nendstream"),
    ],
    ids=[
        "as it is",
        "rounded, in a sentence",
        "compressed",
        "in base64",
        "in UTF-16",
        "in git",
        "in a PDF",
    ],
)
def test_leaks_finds_the_answer(example, harbor, name, content):
    folder = example(NIGHT)
    _leak(folder, name, content)
    report = leaks.check(Task.load(folder), harbor)
    assert f"/app/data/{name}" in shown(report), report.as_text()
    assert "shifts as 1" in shown(report) and "hours as 10126.9" in shown(report)


def test_leaks_finds_a_copy_of_the_solution(example, harbor):
    folder = example(NIGHT)
    _leak(folder, "old_draft.txt", (folder / "solution" / "solve.py").read_text())
    report = leaks.check(Task.load(folder), harbor)
    assert "/app/data/old_draft.txt: a copy of solution/solve.py" in shown(report)


def test_leaks_finds_a_copy_of_the_solution_in_a_notebook(example, harbor):
    folder = example(NIGHT)
    lines = (folder / "solution" / "solve.py").read_text().splitlines(keepends=True)
    cells = [{"cell_type": "code", "source": lines, "outputs": []}]
    _leak(folder, "draft.ipynb", json.dumps({"cells": cells, "nbformat": 4}))
    report = leaks.check(Task.load(folder), harbor)
    assert "a copy of solution/solve.py" in shown(report), report.as_text()


def test_leaks_finds_the_answer_in_a_file_name(example, harbor):
    folder = example(NIGHT)
    _leak(folder, "total_10126.9167.txt", "Nothing here.")
    report = leaks.check(Task.load(folder), harbor)
    assert "the names of the files: hours as 10126.9167" in shown(report)


def test_leaks_finds_the_answer_next_to_many_packages():
    places = {f"/usr/lib/python3/{number}.py": b"x = 1" for number in range(9000)}
    secrets = leaks.Secrets.of({"/app/a.json": b'{"rate": 0.8561}'})
    report = Report("task", "leaks")
    leaks._search_hidden(report, {"/app/notes.txt": b"It was 0.8561."} | places, secrets, "")
    assert "/app/notes.txt: rate as 0.8561" in shown(report)


def test_an_answer_may_name_a_file(example, monkeypatch):
    local.install(monkeypatch.setattr)
    folder = example(NIGHT)
    _leak(folder, "rosters.csv", "crew,people\nday,4\n")
    for name in ("solution/solve.py", "tests/answer.json"):
        edit(folder / name, '"shifts": ', '"unused": "rosters.csv", "shifts": ')
    report = leaks.check(Task.load(folder), local.LocalHarbor())
    assert not shown(report) and not shown(report, NOTE), report.as_text()


SAMPLES = [(f"New York {n}", ["late", "ok", "lost"][n % 3]) for n in range(40)]


@pytest.mark.parametrize(
    ("content", "found"),
    [
        ("\n".join(f"{label}; {name}" for name, label in SAMPLES), 40),
        ("\n".join(f"{name},7,x,{label}" for name, label in SAMPLES[:36]), 36),
        (json.dumps(dict(SAMPLES)), 40),
        (json.dumps([{"id": name, "label": label} for name, label in SAMPLES]), 40),
        ("\n".join(name for name, _ in SAMPLES), 0),
        ("\n".join(f"{name},late" for name, _ in SAMPLES), 0),
        (" ".join([*dict(SAMPLES), "late", "ok", "lost"]), 0),
        ("\n".join(f"{name},{label}" for name, label in SAMPLES[:20]), 0),
    ],
    ids=["reordered", "most rows", "JSON", "records", "names", "one label", "two lists", "half"],
)
def test_leaks_finds_a_copy_of_short_labels(content, found):
    answer = {"/app/a.csv": "\n".join(["id,label", *map(",".join, SAMPLES)]).encode()}
    files = {"/app/old.gz": gzip.compress(content.encode())}
    report = Report("task", "leaks")
    leaks._search_rows(report, files, set(), answer, "")
    what = f"/app/old.gz > unzipped: {found} of the 40 rows of /app/a.csv"
    assert [finding.what for finding in report.findings] == [what] * bool(found)


def _rows_in(answer, content):
    report = Report("task", "leaks")
    leaks._search_rows(report, {"/app/old.txt": content.encode()}, set(), answer, "")
    return [finding.what for finding in report.findings]


@pytest.mark.parametrize("answer", ["table", "records", "object", "nested object"])
def test_leaks_finds_short_labels_in_any_kind_of_answer(answer):
    kinds = {
        "table": "\n".join(["id,label", *map(",".join, SAMPLES)]),
        "records": json.dumps([{"id": name, "label": label} for name, label in SAMPLES]),
        "object": json.dumps(dict(SAMPLES)),
        "nested object": json.dumps({name: {"label": label} for name, label in SAMPLES}),
    }
    path = "/app/a.csv" if answer == "table" else "/app/a.json"
    copy = "\n".join(f"{label.upper()} {name}" for name, label in SAMPLES)
    found = _rows_in({path: kinds[answer].encode()}, copy)
    assert found == [f"/app/old.txt: 40 of the 40 rows of {path}"]


GRADES = [
    (town, str(month), "abcde"[(7 * place + month) % 5])
    for place, town in enumerate(("Oslo", "Rome", "Lima"))
    for month in range(1, 13)
]


@pytest.mark.parametrize(
    ("content", "found"),
    [
        ("\n".join(f"{month}. {town}: {grade}" for town, month, grade in GRADES), 36),
        (json.dumps([{"t": town, "m": month, "g": grade} for town, month, grade in GRADES]), 36),
        (json.dumps(GRADES), 36),
        ("\n".join(f"{month}. {town}" for town, month, _ in GRADES), 0),
        ("\n".join(f"{month}. {town}: a" for town, month, _ in GRADES), 0),
    ],
    ids=["reordered", "records", "lists", "names", "one label"],
)
def test_leaks_finds_rows_that_only_two_cells_tell_apart(content, found):
    table = "\n".join(["town,month,grade", *map(",".join, GRADES)]).encode()
    what = f"/app/old.txt: {found} of the 36 rows of /app/a.csv"
    assert _rows_in({"/app/a.csv": table}, content) == [what] * bool(found)


def test_leaks_finds_pairs_of_the_same_names():
    towns = ["Oslo", "Rome", "Lima", "Bern", "Riga", "Doha"]
    pairs = [f"{a} {b}" for n, a in enumerate(towns) for b in towns[n + 1 :]]
    table = "\n".join(["from,to", *(pair.replace(" ", ",") for pair in pairs)]).encode()
    what = "/app/old.txt: 15 of the 15 rows of /app/a.csv"
    assert _rows_in({"/app/a.csv": table}, "\n".join(reversed(pairs))) == [what]
    assert not _rows_in({"/app/a.csv": table}, " ".join(towns))


@pytest.mark.parametrize(
    "content",
    [
        "Island: São Tomé".encode(),
        "Island: São Tomé".encode("utf-16"),
        "Island: São Tomé".encode("latin-1"),
        json.dumps({"island": "São Tomé"}).encode(),
        b"SQLite format 3\0\x17" + "São Tomé".encode() + b"\x0c\xff",
    ],
    ids=["UTF-8", "UTF-16", "Latin-1", "JSON", "binary"],
)
def test_leaks_finds_a_text_in_any_encoding(content):
    secrets = leaks.Secrets.of({"/app/answer.txt": "São Tomé".encode()})
    assert secrets.search(content)[1] == ["São Tomé"]


def test_leaks_finds_the_rows_of_the_answer(example, harbor):
    folder = example(NIGHT)
    for name in (TOML, INSTRUCTION):
        edit(folder / name, "/app/totals.json", "/app/labels.csv")
    rows = [(f"Rome {n}", label) for n, (_, label) in enumerate(SAMPLES)]  # too short alone
    table = "\n".join(["id,label", *map(",".join, rows)])
    (folder / "solution/solve.py").write_text(f'open("/app/labels.csv", "w").write({table!r})\n')
    (folder / TESTS).write_text(
        f'def test_it():\n    assert open("/app/labels.csv").read().strip() == {table!r}\n'
    )
    _leak(folder, "old.txt", "\n".join(f"{label} {name}" for name, label in rows))
    report = leaks.check(Task.load(folder), harbor)
    assert "/app/data/old.txt: 40 of the 40 rows of /app/labels.csv" in shown(report)


def test_leaks_does_not_compare_every_row_with_every_line():
    rows = [f"town {number},{number % 7}" for number in range(30_000)]
    answer = {"/app/a.csv": "\n".join(["town,label", *rows]).encode()}
    files = {"/app/b.csv": "\n".join(f"{row},late" for row in reversed(rows)).encode()}
    report, start = Report("task", "leaks"), time.process_time()
    leaks._search_rows(report, files, set(), answer, "")
    assert time.process_time() - start < 30  # it takes less than one second
    assert "30000 of the 30000 rows of /app/a.csv" in shown(report)


def test_leaks_finds_the_same_file_in_any_format(example, harbor):
    folder = example(NIGHT)
    picture = b"\x89PNG\0" + bytes(range(256))
    (folder / "tests" / "expected.png").write_bytes(picture)
    _leak(folder, "plot.png", picture)
    report = leaks.check(Task.load(folder), harbor)
    assert "/app/data/plot.png: the same as tests/expected.png" in shown(report)


def test_leaks_finds_the_answer_in_a_variable(example, harbor):
    folder = example(NIGHT)
    dockerfile = folder / "environment" / "Dockerfile"
    dockerfile.write_text(dockerfile.read_text() + "ENV EXPECTED=10126.9167\n")
    report = leaks.check(Task.load(folder), harbor)
    assert "the environment variables: hours as 10126.9167" in shown(report)


def test_leaks_finds_the_answer_in_a_compose_file(example, harbor):
    folder = example(NIGHT)
    (folder / "environment" / "docker-compose.yaml").write_text(
        'services:\n  main:\n    environment:\n      EXPECTED: "10126.9167"\n'
    )
    report = leaks.check(Task.load(folder), harbor)
    assert "environment/docker-compose.yaml: hours as 10126.9167" in shown(report)
    assert "volumes and other services" in shown(report, SKIPPED)


def test_leaks_finds_the_number_of_a_sentence():
    secrets = leaks.Secrets.of({"/app/answer.txt": b"10,126.9167 hours, on 2026-03-29\n"})
    matches, _ = secrets.search(b"The total was 10126.92.")
    assert matches.found == {"the number in the answer": "10126.92"}
    assert not secrets.too_short  # the parts of the date


def test_leaks_finds_the_answer_in_the_instructions(example, harbor):
    folder = example(NIGHT)
    edit(folder / INSTRUCTION, "have a `clock_out`.", "have a `clock_out` (we found 1235).")
    report = leaks.check(Task.load(folder), harbor)
    assert "instruction.md: shifts as 1235" in shown(report, NOTE)
    edit(folder / INSTRUCTION, "in those shifts.", "in those shifts (we got 10126.92).")
    report = leaks.check(Task.load(folder), harbor)
    assert "instruction.md: shifts as 1235, hours as 10126.92" in shown(report)


def test_leaks_finds_an_example_that_is_the_answer(example, harbor):
    folder = example(PARCELS)
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write("\nFor example:\n\n" + (folder / "tests/answer.csv").read_text())
    report = leaks.check(Task.load(folder), harbor)
    assert "instruction.md: the whole answer" in shown(report), report.as_text()


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("shop,days,grade\na,120,good\nb,80,bad", True),
        ('[["a", 120, "good"], ["b", 80, "bad"]]', True),
        (
            '{"shop": "a", "days": 120, "grade": "good"},\n'
            '{"shop": "b", "days": 80, "grade": "bad"}', True,
        ),
        ("There are shops a and b.\n\n| a | 120 | good |\n| b | 80 | bad |", True),
        ("Shop a took 120 days, which is good, and b took 80, which is bad.", True),
        ("Shops a and b took 120 and 80 days. Say if that is good or bad.", False),
        ("Shop a took 120 days and b took 80. Say if that is good or bad.", False),
        ("shop,days,grade\na,120,good\nb,81,bad", False),
    ],
)  # fmt: skip
def test_a_table_in_the_instructions(text, found):
    answer = {"/app/a.csv": b"shop,days,grade\na,120,good\nb,80,bad\n"}
    assert leaks._shows_the_answer(text, answer, {}) is found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('{"best": ["north", "east"], "rate": 0.9134, "late": true}', True),
        ("- `best`: north, east\n- `rate`: 0.9134\n- `late`: true", True),
        ('{"best": ["east", "north"], "rate": 0.9134, "late": true}', False),
        ("Is the best rate of north and east 0.9134? Is it late? Write true or false.", False),
    ],
)
def test_an_object_in_the_instructions(text, found):
    answer = {"/app/a.json": b'{"best": ["north", "east"], "rate": 0.9134, "late": true}'}
    assert leaks._shows_the_answer(text, answer, {"rate": "0.9134"}) is found
    assert not leaks._shows_the_answer(text, answer, {})


@pytest.mark.parametrize("check", [grader.check, leaks.check])
def test_an_answer_in_an_unknown_format(example, harbor, check):
    folder = example(NIGHT)
    for name in (TOML, TESTS, INSTRUCTION, "solution/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/totals.dat")
    report = check(Task.load(folder), harbor)
    assert "totals.dat" in shown(report, SKIPPED)


@pytest.mark.parametrize("check", [grader.check, leaks.check, spec.check])
def test_an_answer_that_nobody_collects(example, harbor, check):
    folder = shared_grader(example(NIGHT))
    edit(folder / TOML, '["/app/totals.json"]', "[]")
    look = 'import os\n\n\ndef test_it():\n    assert "totals.json" in os.listdir("/app")\n'
    (folder / TESTS).write_text(look)
    report = check(Task.load(folder), harbor)
    assert "The solution changed no file" in shown(report, SKIPPED)


@pytest.mark.parametrize("check", [leaks.check, spec.check])
def test_an_answer_that_is_there_from_the_start(example, harbor, check):
    folder = example(NIGHT)
    edit(folder / "tests/test.sh", "echo 0 >", "echo 1 >")
    with pytest.raises(FoilcheckError, match="an agent that does nothing passes"):
        check(Task.load(folder), harbor)


@pytest.mark.parametrize(
    ("asked", "status", "expected"),
    [
        ("", SKIPPED, "mistakes in /app/data/crews.csv\nNot named in the instructions"),
        ("Write one table per crew to `/app/data`.", NOTE, "The instructions name the folder"),
        ("Write `crews.csv`, too.", PROBLEM, "crews.csv: missing: scored 1"),
    ],
    ids=["nobody asks for it", "its folder is named", "it is named"],
)
def test_a_file_that_the_grader_does_not_miss(example, harbor, asked, status, expected):
    folder = example(NIGHT)
    edit(folder / TOML, '["/app/totals.json"]', '["/app/totals.json", "/app/data/crews.csv"]')
    with (folder / "solution/solve.sh").open("a") as script:
        script.write("printf 'crew,people\\nday,4\\nnight,2\\n' > /app/data/crews.csv\n")
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write(asked)
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert expected in shown(report, status), report.as_text()
    assert len(report.problems) == (status == PROBLEM), report.as_text()


def test_only_the_folder_is_named_and_one_file_in_it_matters(example, harbor):
    folder = example(NIGHT)
    for name in (TOML, TESTS, "solution/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/out/totals.json")
    edit(folder / TOML, '"/app/out/totals.json"', '"/app/out"')
    edit(folder / INSTRUCTION, "Write `/app/totals.json`", "Write a file to `/app/out/`")
    for name in ("foils/same-zone/solve.py", "alternatives/skipped-hour/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/out/totals.json")
    script = (folder / "solution/solve.sh").read_text()
    before = "#!/bin/bash\nmkdir -p /app/out && echo done > /app/out/run.log\n"
    (folder / "solution/solve.sh").write_text(before + script)
    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert "mistakes in /app/out/run.log" in shown(report, NOTE), report.as_text()
    assert "hours wrong, the rest right" in shown(report, OK)


def test_the_grader_wants_one_of_two_files_and_misses_neither(example, harbor):
    folder = example(NIGHT)
    edit(folder / TOML, "/app/totals.json", "/app/out")
    edit(folder / INSTRUCTION, "Write `/app/totals.json`", "Write JSON files to `/app/out/`")
    edit(folder / TESTS, 'Path("/app/totals.json")', '[*Path("/app/out").glob("*.json")][0]')
    edit(folder / "solution/solve.py", "/app/totals.json", "/app/out/1.json")
    with (folder / "solution/solve.sh").open("a") as script:
        script.write("cp /app/out/1.json /app/out/2.json\n")
    text = (folder / "solution/solve.sh").read_text()
    (folder / "solution/solve.sh").write_text(text.replace("\n", "\nmkdir -p /app/out\n", 1))
    for name in ("foils/same-zone/solve.py", "alternatives/skipped-hour/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/out/1.json")

    report = grader.check(Task.load(folder), harbor, repeat=1)
    assert not report.problems, report.as_text()
    assert "2.json: missing: scored 1" in shown(report, NOTE)

    lazy = folder.with_name("lazy")
    shutil.copytree(folder, lazy)
    edit(lazy / TESTS, "== pytest.approx(ANSWER[name], **TOLERANCE[name])", "> 0")
    report = grader.check(Task.load(lazy), harbor, repeat=1)
    assert "1.json, 2.json: hours wrong, the rest right: scored 1" in shown(report)

    _leak(folder, "notes.json", ANSWER)
    report = leaks.check(Task.load(folder), harbor)
    assert "/app/data/notes.json" in shown(report), report.as_text()


def test_leaks_does_not_vouch_for_what_it_did_not_search(example, harbor):
    folder = example(NIGHT)
    for name in (TOML, TESTS, INSTRUCTION, "solution/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/answer.txt")
    script, tests = folder / "solution/solve.py", folder / TESTS
    script.write_text('open("/app/answer.txt", "w").write("sometimes")\n')
    tests.write_text(
        'def test_it():\n    assert open("/app/answer.txt").read().strip() == "sometimes"\n'
    )
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write("\nWrite one word: `always`, `sometimes` or `never`.\n")
    report = leaks.check(Task.load(folder), harbor)
    assert "no trace of the solution or the grader" in shown(report, OK), report.as_text()
    assert "given to the agent: sometimes" in shown(report, SKIPPED)
    _leak(folder, "notes.txt", "It happens sometimes, but not often.")
    report = leaks.check(Task.load(folder), harbor)
    assert "values like the answer in /app/data/notes.txt" in shown(report, NOTE)


def test_a_word_from_a_list_of_options_does_not_give_the_answer_away(example, harbor):
    folder = example(NIGHT)
    for name in ("solution/solve.py", "tests/answer.json"):
        script = (folder / name).read_text()
        script = script.replace('"hours": round(seconds / 3600, 4)', '"clocks": "changed"')
        (folder / name).write_text(script.replace('"hours": 10126.9167', '"clocks": "changed"'))
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write(
            "\nThere are 1235 shifts. Say if the clocks `changed` or `stayed` the same.\n"
        )
    report = leaks.check(Task.load(folder), harbor)
    assert not report.problems, report.as_text()
    assert "instruction.md: shifts as 1235" in shown(report, NOTE)


def test_leaks_says_what_it_leaves_out():
    rows = "".join(f"row-number-{number},{number}.123456\n" for number in range(1000, 1300))
    secrets = leaks.Secrets.of({"/app/long.csv": f"id,x\n{rows}".encode()})
    assert len(secrets.values) == len(secrets.texts) == 150 and secrets.left_out == 300


@pytest.mark.parametrize(
    ("path", "answer", "status"),
    [
        ("/app/old.txt", "honeydew", PROBLEM),
        ("/usr/share/colors.txt", "honeydew", NOTE),
        ("/root/env/site-packages/colors.py", "honeydew", NOTE),
        ("/usr/share/colors.txt", "honeydew-7", PROBLEM),
    ],
)
def test_a_word_in_installed_software_is_no_leak(path, answer, status):
    report = Report("task", "leaks")
    secrets = leaks.Secrets.of({"/app/answer.txt": answer.encode()})
    leaks._search_hidden(report, {path: f"apricot {answer} plum".encode()}, secrets, "")
    assert [finding.status for finding in report.findings] == [status]


def test_every_secret_has_its_own_label():
    table = b"shop,price,open\nshop-a,44.92,yes\nshop-a,49.67,yes\nshop-b,49.67,no\n"
    files = {"/app/a.csv": table, "/app/b.json": b'{"open": true}'}
    secrets = leaks.Secrets.of(files, "Look at shop-a, which asked for 44.92 before.")
    labels = [answer.label for answer in secrets.values]
    assert labels == ["price of shop-a", "price of shop-a (2)"]  # one for each number
    assert secrets.too_short == ["yes", "shop-b", "no", "open = True"]


def test_a_coincidence_in_the_input_does_not_hide_a_leak():
    dice = random.Random(1)
    table = "\n".join(f"{dice.uniform(2, 6):.3f}" for _ in range(10_000))
    secrets = leaks.Secrets.of({"/app/a.json": b'{"sold": 4180, "price": 3.4182}'})
    report = Report("task", "leaks")
    given = leaks._search_input(report, "/app/a.csv", f"{table}\n4180\n".encode(), secrets, 1)
    assert given == {"sold"} and "price as 3.41" in shown(report, NOTE)


@pytest.mark.parametrize(
    ("missing", "found"),
    [
        ("shifts += 1", "a copy of solution/solve.py"),
        ("shifts, seconds = 0, 0", "91% of the lines of solution/solve.py"),
    ],
)
@pytest.mark.parametrize(("named", "status"), [(False, PROBLEM), (True, NOTE)])
def test_copies_of_a_script(missing, found, named, status):
    task = Task.load(EXAMPLES / NIGHT)
    script = (task.path / "solution" / "solve.py").read_text()
    assert missing in script
    old = {"/app/old.py": script.replace(missing, "").encode()}
    report = Report("task", "leaks")
    leaks._search_copies(report, old, set(old) if named else set(), leaks._Private(task, {}))
    assert f"/app/old.py: {found}" in shown(report, status)


def test_leaks_in_a_folder_that_the_instructions_mention(example, harbor):
    folder = example(NIGHT)
    edit(folder / INSTRUCTION, "`/app/data/shifts.csv`", "The file in `/app/data/`")
    _leak(folder, "old.json", ANSWER)
    report = leaks.check(Task.load(folder), harbor)
    assert "/app/data/old.json: shifts as 1235" in shown(report)
    assert "The instructions only name its folder." in shown(report)


def test_leaks_needs_a_right_answer(example, harbor):
    folder = example(NIGHT)
    edit(folder / "tests/answer.json", "1235", "1236")
    with pytest.raises(FoilcheckError, match="the reference solution does not pass"):
        leaks.check(Task.load(folder), harbor)


@pytest.mark.parametrize(
    ("file", "old", "new", "status", "expected"),
    [
        pytest.param(
            INSTRUCTION, "`/app/totals.json`", "`/app/total.json`", PROBLEM,
            "The instructions name /app/total.json instead.",
            id="another file name",
        ),
        pytest.param(
            "tests/answer.json", '"shifts"', '"n_shifts"', PROBLEM,
            "name n_shifts",
            id="a name that is never given",
        ),
        pytest.param(
            INSTRUCTION, " It must be within 0.01 of the correct value.", "", NOTE,
            "tolerance 0.01 (line 13) in tests/test_outputs.py",
            id="a tolerance that is never stated",
        ),
    ],
)  # fmt: skip
def test_spec_finds(example, harbor, file, old, new, status, expected):
    folder = example(NIGHT)
    edit(folder / file, old, new)
    if file != INSTRUCTION:  # the solution and the grader agree on it
        edit(folder / "solution/solve.py", old, new)
    report = spec.check(Task.load(folder), harbor)
    assert expected in shown(report, status), report.as_text()


@pytest.mark.parametrize(
    ("applied", "stated", "status", "detail"),
    [
        ('"abs": 0.01', "0.01", OK, ""),
        ('"rel": 0.01', "1%", OK, ""),
        ('"rel": 0.01', "0.01", NOTE, "They allow 0.01."),
        ('"abs": 5', "5%", NOTE, "They allow 5%."),
    ],
)
def test_spec_tells_a_share_from_an_amount(example, applied, stated, status, detail):
    folder = example(NIGHT)
    edit(folder / TESTS, '"abs": 0.01', applied)
    edit(folder / INSTRUCTION, "within 0.01 of", f"within {stated} of")
    report = Report("task", "spec")
    spec._check_tolerances(report, Task.load(folder), {"/app/totals.json": ANSWER.encode()})
    (finding,) = report.findings
    assert finding.status == status and finding.detail.endswith(detail), report.as_text()


def test_spec_finds_a_file_name_that_is_never_given(example, harbor):
    folder = example(NIGHT)
    for name in (TOML, TESTS, "solution/solve.py"):
        edit(folder / name, "/app/totals.json", "/app/data/totals.json")
    edit(folder / INSTRUCTION, "Write `/app/totals.json`", "Write a file to `/app/data/`")
    report = spec.check(Task.load(folder), harbor)
    assert "file /app/data/totals.json\nThe grader insists on this name" in shown(report)


def test_spec_finds_a_name_that_is_only_a_word(example, harbor):
    folder = example(NIGHT)
    text = (folder / INSTRUCTION).read_text().partition("Write ")[0]
    text += "Write both numbers to `/app/totals.json`, the hours within 0.01 of the correct value."
    (folder / INSTRUCTION).write_text(text)
    report = spec.check(Task.load(folder), harbor)
    assert "name shifts\nThe grader insists on this name. The instructions have" in shown(
        report, NOTE
    )
    assert "name hours\n" in shown(report, NOTE) and not report.problems


def test_spec_finds_a_label_that_is_never_given(example, harbor):
    folder = example(NIGHT)
    for name in ("solution/solve.py", "tests/answer.json"):
        edit(folder / name, '"shifts": ', '"zone": "Central", "shifts": ')
    with (folder / INSTRUCTION).open("a") as instruction:
        instruction.write("- `zone` (text): the name of the time zone.\n")
    report = spec.check(Task.load(folder), harbor)
    assert 'text "Central" in zone' in shown(report, NOTE), report.as_text()


def test_spec_does_not_mind_an_extra_name(example, harbor):
    folder = example(NIGHT)
    edit(folder / "solution/solve.py", '"shifts": ', '"weeks": 4, "shifts": ')
    report = spec.check(Task.load(folder), harbor)
    assert not report.problems, report.as_text()
    assert json.dumps(report.as_dict())


@pytest.fixture
def known(monkeypatch):
    """What an agent knows that is told nothing and finds a few files."""
    files = {
        "/app/a.csv": b"kitchens,bathrooms\n",
        "/app/towns.gz": gzip.compress(b"town-1 town-2"),
        "/opt/shop/b.csv": b"garage\n",
        "/app/c.db": b"SQLite format 3\0\x17north-1south-x\x0c",
        "/usr/lib/python3/a.py": b"count = 1",
    }
    container = image.Container(None, files, "LEVEL=3")
    monkeypatch.setattr(image, "look_inside", lambda task: container)
    task = replace(Task.load(EXAMPLES / NIGHT), instruction="Read /opt/shop/b.csv.")
    return lambda *names, instruction="Read /opt/shop/b.csv.": spec.Known(
        replace(task, instruction=instruction),
        {"/app/r.json": json.dumps(dict.fromkeys(names, 1)).encode()},
    )


def test_a_name_is_given_if_the_agent_can_read_it(known):
    names = ("kitchens", "bath", "town-2", "garage", "north-1", "south-x", "out", "count", "LEVEL")
    knows = known(*names)
    assert [name for name in names if not knows.has(name)] == ["bath", "out", "count"]


def test_a_long_list_of_names_in_the_instructions(known):
    names = [f"part_{letter}" for letter in "abcdefghijklmn"]
    knows = known(*names, instruction=f"The keys are {', '.join(names[1:])}.")
    answer = {"/app/r.json": json.dumps(dict.fromkeys(names, 1)).encode()}
    untold = [demand for demand in spec._names(answer, knows) if not demand.told]
    assert [(demand.what, demand.status) for demand in untold] == [("name part_a", PROBLEM)]


def _demands(known, instruction, *names, table=False):
    """What `spec` says about the names in an answer, and whether each one is given."""
    answer = {"/app/r.json": json.dumps(dict.fromkeys(names, 1)).encode()}
    if table:
        answer = {"/app/r.csv": f"{','.join(names)}\n{','.join('1' * len(names))}\n".encode()}
    found = spec._names(answer, known(*names, instruction=instruction))
    return {demand.what: (demand.told, demand.status) for demand in found}


def test_an_object_with_many_keys_is_tried_as_a_whole(known):
    names = [f"town-{n}" for n in range(20)]
    assert _demands(known, "Write the totals.", *names) == {
        "names town-1, town-2": (True, NOTE),
        "names town-0, town-10, town-11 and 15 more": (False, NOTE),
    }


@pytest.mark.parametrize(
    ("instruction", "told"),
    [
        ("Write `month_<n>` for each month.", True),
        ("Write `month_1` to `month_4`.", True),
        ("Write the months.", False),
    ],
)
def test_names_that_follow_a_rule(known, instruction, told):
    assert _demands(known, instruction, "month_2") == {"name month_2": (told, PROBLEM)}


def test_names_with_other_letters_than_in_the_input(known):
    names = {"name Kitchens": (False, PROBLEM), "name TOWN_2": (False, PROBLEM)}
    assert _demands(known, "Write the totals.", "Kitchens", "TOWN_2") == names
    told = _demands(known, "Use capital letters and underscores.", "Kitchens", "TOWN_2", "Bath")
    assert told == dict.fromkeys(names, (True, PROBLEM)) | {"name Bath": (False, PROBLEM)}


@pytest.mark.parametrize("table", [False, True])
def test_one_key_for_each_item_is_data(known, table):
    for rule in "Write one column per room.", "The keys are the names of the rooms.":
        found = _demands(known, rule, "kitchens", "attic", table=table)
        assert found == {"names kitchens": (True, NOTE), "names attic": (False, NOTE)}
    # But not if the instructions list most of them.
    found = _demands(known, "Write the columns n and sd for each room.", "n", "sd", "mean")
    assert found["name mean"] == (False, PROBLEM)


def test_a_table_without_a_header_has_no_names(known):
    assert _demands(known, "Write the totals.", "Oslo", "attic", table=True)
    assert not _demands(known, "Write the totals, without a header.", "Oslo", "attic", table=True)
    assert not _demands(known, "Write the totals.", "Oslo", "3.25", table=True)


@pytest.mark.parametrize(
    ("instruction", "told"),
    [
        ("Write one file per room to /app/out/, named after the room.", ["kitchens"]),
        ("Write your files to /app/out/.", []),
        ("Write one file per room, named after the room.", []),
    ],
)
def test_a_file_may_have_the_name_of_an_item(known, instruction, told):
    answer = {f"/app/out/{room}.csv": b"x\n1\n" for room in ("kitchens", "attic")}
    knows = known(instruction=instruction)
    knows.asked = {"kitchens", "attic"}
    found = [demand.what for demand in spec._files(answer, knows) if demand.told]
    assert found == [f"file /app/out/{room}.csv" for room in told]


def test_spec_does_no_more_work_than_it_needs(known, monkeypatch):
    names = [f"attic{n}" for n in range(300)]
    rows = "".join(f"garden{n}" + ",1" * 299 + "\n" for n in range(2000))
    answer = {"/app/r.csv": f"{','.join(names)}\n{rows}".encode()}
    looked, made = [], []
    monkeypatch.setattr(spec, "_renamed", lambda *_: made.append(1))
    monkeypatch.setattr(spec.Known, "can_read", lambda _, word: bool(looked.append(word)))
    knows = known()
    assert len([demand for demand in spec._names(answer, knows) if not demand.told]) == 300
    assert not made  # a copy of the table is only written for the few names that are tried
    looked.clear()
    assert len(list(spec._texts(answer, knows))) == 1 and len(looked) == spec.MAX_WORDS
    looked.clear()
    towns = {"/app/r.json": json.dumps({f"garden{n}": 1 for n in range(2000)}).encode()}
    assert len(list(spec._names(towns, knows))) == 1 and len(looked) == spec.MAX_WORDS
