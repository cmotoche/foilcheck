from __future__ import annotations

import json
import os

import local
import pytest
from conftest import EXAMPLES

from foilcheck import cli, image
from foilcheck.report import NOTE, PROBLEM, SKIPPED, Report

NIGHT = EXAMPLES / "night-shifts"


@pytest.fixture(autouse=True)
def no_containers(monkeypatch):
    monkeypatch.setattr(cli, "Harbor", lambda *arguments: local.LocalHarbor())


def test_no_problems(capsys):
    assert cli.main(["spec", str(NIGHT)]) == 0
    output = capsys.readouterr().out
    assert output.startswith("night-shifts: 3 details in the answer, all given to the agent\n")
    assert output.endswith("\nNo problems\n")


def test_problems_and_json(capsys, example):
    folder = example("night-shifts")
    (folder / "instruction.md").write_text("Read the time clock.")
    assert cli.main(["spec", "--json", str(folder), str(NIGHT)]) == 1
    damaged, whole = json.loads(capsys.readouterr().out)
    assert damaged["task"] == "night-shifts" and damaged["problems"] == 3
    assert whole["problems"] == 0


def test_strict_counts_notes_as_problems(example):
    folder = example("night-shifts")
    text = (folder / "instruction.md").read_text()
    (folder / "instruction.md").write_text(text.replace("within 0.01 of", "close to"))
    assert cli.main(["spec", str(folder)]) == 0
    assert cli.main(["spec", "--strict", str(folder)]) == 1


def test_a_check_that_cannot_run(capsys, tmp_path):
    assert cli.main(["grader", str(tmp_path)]) == 2
    assert "has no task.toml" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["task.toml", "instruction.md"])
def test_a_file_in_another_encoding(capsys, example, name):
    folder = example("night-shifts")
    (folder / name).write_bytes("# 5 µm\n".encode("latin-1"))
    assert cli.main(["spec", str(folder)]) == 2
    error = capsys.readouterr().err
    assert f"foilcheck: {folder}/{name} is not" in error and "Traceback" not in error


def test_a_file_name_that_is_not_utf_8(capsys, monkeypatch):
    local.install(monkeypatch.setattr)
    files = {os.fsdecode(b"/app/caf\xe9.txt"): b"It took 10126.9167 hours."}
    monkeypatch.setattr(image, "added_files", lambda name, base: files.items())
    assert cli.main(["leaks", str(NIGHT)]) == 1
    assert "/app/caf\\udce9.txt: hours as 10126.9167" in capsys.readouterr().out


def test_the_last_line_counts_what_was_not_checked():
    report = Report("task", "grader")
    assert report.as_text().endswith("\nNo problems")
    for status in (PROBLEM, NOTE, NOTE, SKIPPED):
        report.add("section", status, "something")
    assert report.as_text().endswith("\n1 problem, 2 notes, 1 check skipped")


def test_a_bug_does_not_hide_the_other_reports(capsys, monkeypatch):
    def check(task, harbor):
        if task.path != NIGHT:
            raise KeyError("a bug")
        return spec_check(task, harbor)

    spec_check = cli.spec.check
    monkeypatch.setattr(cli.spec, "check", check)
    assert cli.main(["spec", "--json", str(EXAMPLES / "parcel-carriers"), str(NIGHT)]) == 2
    printed = capsys.readouterr()
    assert "Traceback" in printed.err and "a bug" in printed.err
    assert [report["task"] for report in json.loads(printed.out)] == ["night-shifts"]


@pytest.mark.parametrize(("system", "code"), [("Linux", 0), ("windows", 2)])
def test_only_linux_tasks(example, system, code):
    folder = example("night-shifts")
    config = (folder / "task.toml").read_text()
    (folder / "task.toml").write_text(
        config.replace("[environment]", f'[environment]\nos = "{system}"')
    )
    assert cli.main(["spec", str(folder)]) == code


def test_new(capsys, tmp_path):
    brief = EXAMPLES / "briefs" / "night-shifts" / "brief.toml"
    assert cli.main(["new", str(brief), "-o", str(tmp_path)]) == 0
    assert f"foilcheck grader {tmp_path / 'night-shifts'}" in capsys.readouterr().out
    assert cli.main(["new", str(brief), "-o", str(tmp_path)]) == 2
    assert "already exists" in capsys.readouterr().err


def test_repeat_must_be_positive(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["grader", "--repeat", "0", str(NIGHT)])
    assert stop.value.code == 2 and "must be 1 or more" in capsys.readouterr().err
