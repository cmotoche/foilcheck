from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import local
import pytest
from conftest import EXAMPLES

from foilcheck import grader, new
from foilcheck.brief import Brief
from foilcheck.task import FoilcheckError, Task

BRIEF = """
name = "me/toy"
description = "A toy"
data = ["d.csv"]
ask = "Add the numbers in /app/data/d.csv."
reference = "right.py"
answer = "answer.json"
foils = { half = "wrong.py" }
output = { path = "/app/r.json", fields = { sum = { means = "the sum", within = 0.5 } } }
"""


def write(folder: Path, old: str = "", new: str = "", answer: str = '{"sum": 12.25}') -> Path:
    assert old in BRIEF
    for name, content in {
        "brief.toml": BRIEF.replace(old, new) if old else BRIEF,
        "d.csv": "x\n1\n",
        "right.py": "right",
        "wrong.py": "wrong",
        "wrong.pdf": "wrong",
        "answer.json": answer,
        "answer.csv": "shop,sum\na,1.5\na,2.5\n",
    }.items():
        (folder / name).write_text(content, encoding="latin-1")
    return folder / "brief.toml"


def test_a_complete_brief(tmp_path):
    (field,) = Brief.load(write(tmp_path)).fields
    assert (field.kind, field.tolerance) == ("number", {"abs": 0.5})
    assert field.limit == "It must be within 0.5 of the correct value."


@pytest.mark.parametrize(
    ("old", "new", "mistake"),
    [
        ('"me/toy"', '"Toy"', "name must look like my-org/my-task"),
        ("foils", "foil", "foil is not part of a brief, did you mean foils?"),
        ('{ half = "wrong.py" }', "{}", "foils needs at least one credible wrong method"),
        ('"wrong.py"', '"none.py"', "foils.half: there is no file none.py"),
        ('"wrong.py"', '"wrong.pdf"', "foils.half: wrong.pdf must be one of .py"),
        ("/app/data/d.csv", "the file", "ask never mentions /app/data/d.csv"),
        ("/app/r.json", "/app/data/r.json", "output.path must be"),
        ("/app/r.json", "r.json", "output.path must be"),
        ("0.5", '"exact"', 'output.fields.sum.within cannot be "exact"'),
        ("0.5", '"a bit"', "output.fields.sum.within must be a percentage"),
        ("0.5", "true", "output.fields.sum.within must be a percentage"),
        ("sum = {", "total = {", "answer has sum, and output.fields does not"),
        ('"answer.json"', '"answer.csv"', "answer must be a file like the one in output.path"),
        ('{ means = "the sum", within = 0.5 }', '"1%"', "output.fields.sum must be a table"),
        ('/r.json"', '/r.json", one_row_per = "sum"', "one_row_per is only for a .csv file"),
        ('["d.csv"]', '"d.csv"', "data must be a list"),
        ("[", "", "is not valid TOML"),
        ("the numbers", "the n\xfambers", "is not valid TOML"),
    ],
)
def test_mistakes_are_explained(tmp_path, old, new, mistake):
    with pytest.raises(FoilcheckError) as error:
        Brief.load(write(tmp_path, old, new))
    assert mistake in str(error.value)


def test_every_mistake_is_reported_at_once(tmp_path):
    (tmp_path / "brief.toml").write_text("naem = 'x'")
    with pytest.raises(FoilcheckError) as error:
        Brief.load(tmp_path / "brief.toml")
    missing = ("name", "description", "data", "ask", "reference", "answer")
    for expected in ("naem is not part of a brief", *(f"{key} is missing" for key in missing)):
        assert expected in str(error.value)


@pytest.mark.parametrize(
    ("answer", "within", "mistake"),
    [
        ('{"sum": 0}', '"1%"', "a percentage of an answer of 0 allows nothing"),
        ('{"sum": "many"}', "0.5", 'must be "exact", because the answer is not a number'),
        ('{"sum": "12"}', "0.5", 'must be "exact", because the answer is not a number'),
        ('{"sum": 12}', '"a bit"', 'must be "exact", a percentage such as "1%" or a number'),
        ('{"sum": [1, 2]}', "0.5", "sum must be a number, a text or true/false"),
        ('{"sum": NaN}', "0.5", "sum must be a number, a text or true/false"),
        ("[1, 2]", "0.5", "answer must hold one JSON object"),
    ],
)
def test_the_answer_must_fit_the_brief(tmp_path, answer, within, mistake):
    with pytest.raises(FoilcheckError) as error:
        Brief.load(write(tmp_path, "0.5", within, answer))
    assert mistake in str(error.value)


def test_a_table_needs_one_row_per_key(tmp_path):
    text = BRIEF.replace("answer.json", "answer.csv").replace("/app/r.json", "/app/r.csv")
    text = text.replace(
        "fields = {",
        'one_row_per = "shop", fields = { shop = { means = "which", within = "exact" },',
    )
    file = write(tmp_path)
    file.write_text(text)
    with pytest.raises(FoilcheckError, match="answer has 2 rows for shop a"):
        Brief.load(file)
    (tmp_path / "answer.csv").write_text("shop,sum\n")
    with pytest.raises(FoilcheckError, match="answer must have one row for each shop"):
        Brief.load(file)
    (tmp_path / "answer.csv").write_text("shop,sum\na,1.5\nb,2.5\n")
    assert [field.kind for field in Brief.load(file).fields] == ["text", "number"]


@pytest.mark.parametrize(
    ("right", "wrong", "within", "limit"),
    [
        ("size,x\n0.5,31\n1.0,42\n", "42,24", '"exact"', "It must match exactly."),
        ("word,x\nnan,bread\ninf,none\n", "none,both", '"exact"', "It must match exactly."),
        ("item,x\na,3e-15\nb,5e-14\n", "5e-14,0", '"5%"', "It must be within 5% of the"),
    ],
    ids=["rows named by a number", "names that look like numbers", "tiny numbers"],
)
def test_a_new_grader_can_be_trusted(tmp_path, monkeypatch, right, wrong, within, limit):
    key, table = right.partition(",")[0], right.replace("\n", "\\n")
    for name, content in {
        "d.csv": "x\n1\n",
        "right.py": f"open('/app/r.csv', 'w').write('{table}')\n",
        "wrong.py": f"open('/app/r.csv', 'w').write('{table.replace(*wrong.split(','))}')\n",
        "answer.csv": right,
        "brief.toml": BRIEF.split("output =")[0].replace("answer.json", "answer.csv")
        + f"""
[output]
path = "/app/r.csv"
one_row_per = "{key}"
fields.{key} = {{ means = "the name", within = "exact" }}
fields.x = {{ means = "the result", within = {within} }}
""",
    }.items():
        (tmp_path / name).write_text(content)
    brief = Brief.load(tmp_path / "brief.toml")
    assert brief.fields[1].limit.startswith(limit)

    local.install(monkeypatch.setattr)
    report = grader.check(Task.load(new.create(brief, tmp_path / "x")), local.LocalHarbor())
    assert {finding.status for finding in report.findings} == {"ok"}, report.as_text()


def test_the_names_of_the_rows_must_match_exactly(tmp_path):
    file = write(tmp_path, answer="")
    file.write_text(
        BRIEF.replace("answer.json", "answer.csv").replace(
            'r.json", fields = { sum = { means = "the sum", within = 0.5 }',
            'r.csv", one_row_per = "shop", fields = { shop = { means = "which", within = 1 }',
        )
    )
    with pytest.raises(FoilcheckError, match="because this column names the rows"):
        Brief.load(file)


def test_quotes_and_emoji_stay_as_they_are(tmp_path):
    brief = Brief.load(write(tmp_path))
    text = 'The "sums" of a café \U0001f980, from C:\\data'
    folder = new.create(replace(brief, description=text), tmp_path / "x")
    assert tomllib.loads((folder / "task.toml").read_text("utf-8"))["task"]["description"] == text
    assert Task.load(folder).artifacts == ("/app/r.json",)

    field = replace(brief.fields[0], name='sum "\U0001f980"')
    folder = new.create(replace(brief, fields=[field]), tmp_path / "y")
    grader = compile((folder / "tests/test_outputs.py").read_text("utf-8"), "grader", "exec")
    assert field.name in str(grader.co_consts)


def test_nothing_is_overwritten(tmp_path):
    brief = Brief.load(write(tmp_path))
    new.create(brief, tmp_path / "tasks")
    with pytest.raises(FoilcheckError, match="already exists"):
        new.create(brief, tmp_path / "tasks")


def test_scripts_in_other_languages_get_their_own_runner(tmp_path):
    (tmp_path / "half.sh").write_text("echo half\n")
    (tmp_path / "half.R").write_text("half\n")
    file = write(
        tmp_path, '{ half = "wrong.py" }', '{ py = "wrong.py", sh = "half.sh", r = "half.R" }'
    )
    foils = new.create(Brief.load(file), tmp_path) / "foils"
    found = {path.relative_to(foils).as_posix() for path in foils.rglob("*") if path.is_file()}
    assert found == {"py/solve.py", "sh/solve.sh", "r/solve.sh", "r/solve.R"}
    assert (foils / "r" / "solve.sh").read_text().endswith("\nRscript /solution/solve.R\n")


@pytest.mark.parametrize("name", ["night-shifts", "parcel-carriers"])
def test_the_examples_are_what_their_briefs_make(tmp_path, name):
    made = new.create(Brief.load(EXAMPLES / "briefs" / name / "brief.toml"), tmp_path)

    def contents(folder: Path) -> dict[str, bytes]:
        files = (file for file in folder.rglob("*") if file.is_file())
        return {file.relative_to(folder).as_posix(): file.read_bytes() for file in files}

    assert contents(EXAMPLES / name) == contents(made)
