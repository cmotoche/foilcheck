"""Stand-ins for Harbor and Docker, so that most tests run in seconds.

They give every submission a folder instead of a container, and run the same
solutions and the same graders in it. `pytest -m harbor` repeats the tests with
the real programs.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from foilcheck import harbor, image
from foilcheck.harbor import Result, Submission
from foilcheck.task import Task

ROOTS = re.compile(r"(?<![\w.$}])/(app|logs|solution|tests)\b")


class LocalHarbor:
    version = "stand-in"
    answer = harbor.Harbor.answer
    needed = harbor.Harbor.needed

    def __init__(self) -> None:
        self.graded = 0

    def grade(self, task: Task, submissions: Sequence[Submission]) -> dict[str, list[Result]]:
        runs = [submission for submission in submissions for _ in range(submission.times)]
        self.graded += len(runs)
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda submission: run(task, submission), runs))
        graded: dict[str, list[Result]] = {}
        for submission, result in zip(runs, results, strict=True):
            graded.setdefault(submission.name, []).append(result)
        return graded


def run(task: Task, submission: Submission) -> Result:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "container"
        harbor._stage(task, submission, root, link=False)  # it edits the scripts below
        shutil.copytree(root / "environment" / "data", root / "app" / "data")
        for script in (*root.rglob("*.py"), *root.rglob("*.sh")):
            script.write_text(ROOTS.sub(rf"{root}/\1", script.read_text()))
        (root / "logs" / "verifier").mkdir(parents=True)

        error = ""
        if submission.files is None:
            error = _bash(root, "solution/solve.sh")
        elif submission.files:
            shutil.copytree(root / "solution" / "files", root, dirs_exist_ok=True)

        collected = harbor.outputs(task)
        there = [path for path in collected if (root / path[1:]).exists()]
        found = {
            f"/{file.relative_to(root)}": file.read_bytes()
            for path in there
            for file in [root / path[1:], *(root / path[1:]).rglob("*")]
            if file.is_file()
        }
        if task.separate_grader:  # it starts in a clean container, with the artifacts only
            shutil.rmtree(root / "app")
            (root / "app").mkdir()
            for path, content in found.items():
                (root / path[1:]).parent.mkdir(parents=True, exist_ok=True)
                (root / path[1:]).write_bytes(content)
        _bash(root, "tests/test.sh")
        reward = root / "logs" / "verifier" / "reward.txt"
        if not reward.is_file():
            error = "RewardFileNotFoundError: no reward"
        return Result(
            reward=float(reward.read_text()) if reward.is_file() else None,
            error=error,
            files=found,
            missing=tuple(path for path in collected if path not in there),
            failures=harbor._failures(root / "logs" / "verifier"),
        )


def _bash(root: Path, script: str) -> str:
    search = f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"
    done = subprocess.run(
        ["bash", str(root / script)],
        cwd=root / "app",
        env=os.environ | {"PATH": search, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
    )
    return "" if done.returncode == 0 else f"exit code {done.returncode}"


@contextmanager
def agent_image(task: Task) -> Iterator[tuple[str, str]]:
    yield str(task.path), "python:3.12-slim"


def added_files(folder: str, base: str) -> Iterator[tuple[str, bytes]]:
    """What the COPY lines of the Dockerfile bring in."""
    environment = Path(folder) / "environment"
    for _, source, target in _dockerfile_lines(environment, "COPY"):
        start = environment / source
        for file in sorted(start.rglob("*")) if start.is_dir() else [start]:
            if file.is_file():
                yield f"{target}/{file.relative_to(start)}".removesuffix("/."), file.read_bytes()


def environment_variables(folder: str) -> str:
    return "\n".join(line[1] for line in _dockerfile_lines(Path(folder) / "environment", "ENV"))


def _dockerfile_lines(environment: Path, instruction: str) -> list[list[str]]:
    lines = (environment / "Dockerfile").read_text().splitlines()
    return [line.split() for line in lines if line.startswith(f"{instruction} ")]


def install(patch=setattr) -> None:
    """Put the stand-ins in the place of Docker."""
    for name in ("agent_image", "added_files", "environment_variables"):
        patch(image, name, globals()[name])


if __name__ == "__main__":  # the `foilcheck` command without containers
    from foilcheck import cli

    install()
    cli.Harbor = lambda *arguments: LocalHarbor()
    sys.exit(cli.main())
