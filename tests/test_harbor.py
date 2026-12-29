"""How submissions are staged, and how Harbor's results are read. No containers needed."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import replace

import pytest
from conftest import EXAMPLES

from foilcheck import harbor
from foilcheck.harbor import Harbor, Submission
from foilcheck.task import FoilcheckError, Task

TASK = Task.load(EXAMPLES / "night-shifts")
FOIL = Submission("x", overlay=TASK.foils["same-zone"])
DATA = "environment/data/shifts.csv"


def names(folder):
    return {file.relative_to(folder).as_posix() for file in folder.rglob("*") if file.is_file()}


def test_harbor_must_be_installed():
    with pytest.raises(FoilcheckError, match="uv tool install harbor"):
        Harbor("no-such-program")


def test_files_that_cannot_be_removed(capsys, monkeypatch):
    with monkeypatch.context() as patch, Harbor("sh")._workspace(TASK) as folder:
        patch.setattr(shutil, "rmtree", lambda path, ignore_errors: None)
    assert f"root owns some files left in {folder}" in capsys.readouterr().err
    folder.rmdir()


def test_harbor_may_finish_after_ctrl_c(tmp_path):
    """A terminal sends the signal to both programs, and Harbor has containers to remove."""
    fake = tmp_path / "harbor"
    fake.write_text(
        f"#!/bin/sh\ntrap 'sleep 0.5; touch {tmp_path}/removed; exit 130' INT\n"
        f"touch {tmp_path}/started\nwhile :; do sleep 0.1; done\n"
    )
    fake.chmod(0o755)
    command = [sys.executable, "-m", "foilcheck", "leaks", str(TASK.path), "--harbor", str(fake)]
    with subprocess.Popen(
        command,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        # Without this, the signal is ignored when a script runs the tests in the background.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    ) as run:
        deadline = time.monotonic() + 30
        while not (tmp_path / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.killpg(run.pid, signal.SIGINT)
        try:
            _, errors = run.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(run.pid, signal.SIGKILL)
            raise
    assert run.returncode == 130 and (tmp_path / "removed").exists(), errors
    assert "Waiting for Harbor to remove its containers" in errors and "Traceback" not in errors


def test_a_foil_replaces_the_solution(tmp_path):
    folder = TASK.foils["same-zone"]
    harbor._stage(TASK, Submission("x", overlay=folder), tmp_path / "x")
    staged = names(tmp_path / "x")
    assert not any(name.startswith(("foils/", "alternatives/")) for name in staged)
    assert (tmp_path / "x/solution/solve.py").read_text() == (folder / "solve.py").read_text()
    assert "solution/solve.sh" in staged


def test_finished_files_replace_the_whole_solution(tmp_path):
    harbor._stage(TASK, Submission("x", files={"/app/r.json": b"{}"}), tmp_path / "x")
    solution = tmp_path / "x" / "solution"
    assert names(solution) == {"solve.sh", "files/app/r.json"}


def test_a_relative_artifact_starts_at_the_root(tmp_path):
    """So does `docker compose cp`, with which Harbor collects it."""
    harbor._stage(TASK, Submission("x", files={"app/r.json": b"{}"}), tmp_path / "x")
    assert (tmp_path / "x/solution/files/app/r.json").read_text() == "{}"


@pytest.mark.parametrize("submission", [Submission("x", files={}), FOIL])
def test_the_original_task_is_never_changed(tmp_path, submission):
    before = {name: (TASK.path / name).read_bytes() for name in names(TASK.path)}
    harbor._stage(TASK, submission, tmp_path / "x", link=False)
    for name in names(tmp_path / "x"):
        (tmp_path / "x" / name).write_text("changed")
    assert before == {name: (TASK.path / name).read_bytes() for name in names(TASK.path)}


def test_data_is_only_linked_when_no_container_can_write_to_it(example, tmp_path):
    folder = example("night-shifts")
    harbor._stage(Task.load(folder), FOIL, tmp_path / "x")
    assert (tmp_path / "x" / DATA).samefile(folder / DATA)

    (folder / "environment" / "docker-compose.yaml").write_text("services: {}\n")
    harbor._stage(Task.load(folder), FOIL, tmp_path / "y")
    assert not (tmp_path / "y" / DATA).samefile(folder / DATA)


def test_a_foil_is_not_written_through_a_link(example, tmp_path):
    folder = example("night-shifts")
    script = (folder / "solution" / "solve.py").rename(tmp_path / "mine.py")
    (folder / "solution" / "solve.py").symlink_to(script)
    before = script.read_text()
    harbor._stage(Task.load(folder), FOIL, tmp_path / "x")
    assert script.read_text() == before
    assert (tmp_path / "x/solution/solve.py").read_text() != before


def test_a_program_stays_executable(example, tmp_path):
    folder = example("night-shifts")
    tool = folder / "foils" / "same-zone" / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    harbor._stage(Task.load(folder), Submission("x", overlay=tool.parent), tmp_path / "x")
    assert (tmp_path / "x/solution/tool").stat().st_mode & 0o111


def test_a_shared_grader_decides_what_is_collected(tmp_path):
    grader = tmp_path / "tests" / "test_outputs.py"
    grader.parent.mkdir()
    task = Task(tmp_path, "", ("/app/run.log",), separate_grader=False)
    assert harbor.outputs(task) == ("/app/run.log",)
    grader.write_text('OUT = Path("/app/out")\nload(OUT / "r.json", "/app/../x", "/tests/a.json")')
    assert harbor.outputs(task) == ["/app/out", "/app/out/r.json"]
    assert harbor.outputs(replace(task, separate_grader=True)) == ("/app/run.log",)
    grader.write_text('read("/runs/r.json", "/run/lock", "/tests/a.json", "/testset/b.json")')
    assert sorted(harbor.outputs(task)) == ["/runs/r.json", "/testset/b.json"]


@pytest.fixture
def trial(tmp_path):
    """Writes the files that Harbor leaves after one trial, and reads them back."""

    def read(rewards, error=None, manifest=(), ctrf=None, log=""):
        folder = tmp_path / "job" / "trial"
        (folder / "verifier").mkdir(parents=True)
        (folder / "artifacts").mkdir()
        (folder / "artifacts" / "r.json").write_text("{}")
        (folder / "artifacts" / "manifest.json").write_text(json.dumps(list(manifest)))
        (folder / "verifier" / "test-stdout.txt").write_text(log)
        if ctrf:
            (folder / "verifier" / "ctrf.json").write_text(json.dumps(ctrf))
        result = {
            "config": {"task": {"path": "/somewhere/000"}},
            "verifier_result": {"rewards": rewards} if rewards is not None else None,
            "exception_info": error,
        }
        (folder / "result.json").write_text(json.dumps(result))
        return harbor._collect(tmp_path / "job", ["/app/r.json", "/app/s.json"])["000"]

    return read


@pytest.mark.parametrize(
    ("rewards", "reward", "error"),
    [
        ({"reward": 1.0}, 1, ""),
        ({"reward": 0, "speed": 3}, 0, ""),
        ({"accuracy": 1}, 1, ""),
        ({"accuracy": 1, "speed": 3}, None, "none of the scores is called `reward`"),
    ],
)
def test_rewards(trial, rewards, reward, error):
    result = trial(rewards)
    assert result.reward == reward and error in result.error
    assert not result.ungraded


@pytest.mark.parametrize(
    ("kind", "ungraded"), [("RewardFileNotFoundError", False), ("RuntimeError", True)]
)
def test_a_failure_of_the_machine_is_not_a_verdict(trial, kind, ungraded):
    error = {"exception_type": kind, "exception_message": "something broke"}
    assert trial(None, error=error).ungraded is ungraded


def test_artifacts_and_errors(trial):
    result = trial(
        {"reward": 0},
        error={"exception_type": "NonZeroAgentExitCodeError", "exception_message": "exit code 2"},
        manifest=[
            {"source": "/app/r.json", "destination": "artifacts/r.json", "status": "ok"},
            {"source": "/app/s.json", "destination": "artifacts/s.json", "status": "failed"},
        ],
    )
    assert result.files == {"/app/r.json": b"{}"} and result.missing == ("/app/s.json",)
    assert result.error == "NonZeroAgentExitCodeError: exit code 2"


def test_large_artifacts_are_not_read(trial, monkeypatch):
    monkeypatch.setattr(harbor, "MAX_ARTIFACT", 1)
    found = {"source": "/app/r.json", "destination": "artifacts/r.json", "status": "ok"}
    result = trial({"reward": 1}, manifest=[found])
    assert result.files == {} and result.too_large == ("/app/r.json",)


def test_failures_come_from_the_report_or_else_from_the_log(trial):
    failed = {"name": "t.py::test_b", "status": "failed", "trace": "x = 1\nE  assert 1 == 2\n"}
    passed = {"name": "t.py::test_a", "status": "passed"}
    report = {"results": {"tests": [passed, failed]}}
    assert trial({"reward": 0}, ctrf=report).failures == ("test_b: assert 1 == 2",)


def test_failures_without_a_report(trial):
    assert trial({"reward": 0}, log="a\nb\nc\nd\n").failures == ("b", "c", "d")
