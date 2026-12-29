"""Grade submissions with Harbor itself, many in one job.

Every submission becomes a copy of the task whose reference solution is replaced.
Harbor's `oracle` agent then delivers it, so the task's own images, artifact list
and grader decide the reward, exactly as they do for a real agent.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from foilcheck.documents import Files
from foilcheck.report import listed, plural
from foilcheck.submissions import MAX_FILES
from foilcheck.task import FoilcheckError, Task
from foilcheck.wording import paths_in_code

MAX_ARTIFACT = 50_000_000  # bytes; larger files are not read back
NO_ANSWER = (
    "The solution changed no file of up to 50 MB that task.toml collects or that the grader names."
)

# Harbor's containers ignore the stop signal, so Docker waits ten seconds before it
# kills each one. Nothing is running in them by then, so the wait has no purpose.
_STOP_AT_ONCE = "services:\n  main:\n    stop_grace_period: 0s\n"

# Folders of the system, the grader or Harbor, where no submission belongs.
_SYSTEM = ("/bin", "/dev", "/etc", "/lib", "/logs", "/opt", "/proc", "/run", "/sbin", "/solution",
           "/sys", "/tests", "/tmp", "/usr", "/var")  # fmt: skip

# What Harbor reports when the grader ran and gave no usable verdict.
_GRADER_FAILURES = ("RewardFileNotFoundError", "RewardFileEmptyError", "VerifierOutputParseError",
                    "VerifierTimeoutError", "SeveralRewards")  # fmt: skip

# Failures of the machine say nothing about the task, so Harbor may try those runs again.
_MACHINE_FAILURES = ("RuntimeError", "EnvironmentStartTimeoutError", "HealthcheckError",
                     "AddTestsDirError", "DownloadVerifierDirError")  # fmt: skip

_DELIVER_FILES = """\
#!/bin/bash
set -e
if [ -d /solution/files ]; then cp -R /solution/files/. /; fi
"""


@dataclass(frozen=True)
class Submission:
    """A solution to run or, when `files` is given, finished files to put in place."""

    name: str
    overlay: Path | None = None  # files that replace those of the reference solution
    files: Files | None = None
    times: int = 1


REFERENCE = Submission("the reference solution")
NOTHING = Submission("nothing at all", files={})


@dataclass(frozen=True)
class Result:
    reward: float | None  # None when the grader never wrote one
    error: str = ""
    files: Files = field(default_factory=dict)  # what the submission left for the grader
    missing: tuple[str, ...] = ()  # what the grader looks for and the submission did not write
    too_large: tuple[str, ...] = ()  # files that were not read back
    failures: tuple[str, ...] = ()  # what the grader said about each failed test

    @property
    def passed(self) -> bool:
        return self.reward is not None and self.reward >= 1

    @property
    def ungraded(self) -> bool:
        """Whether the run broke before the grader could decide."""
        return self.reward is None and self.error.partition(":")[0] not in _GRADER_FAILURES

    def made_over(self, nothing: Result) -> Files:
        """The files this submission wrote or changed, compared with doing nothing."""
        return {path: data for path, data in self.files.items() if nothing.files.get(path) != data}


class Harbor:
    def __init__(self, command: str = "harbor", concurrent: int = 4, keep: Path | None = None):
        self.command = shlex.split(command)
        if not self.command or not shutil.which(self.command[0]):
            raise FoilcheckError(
                f"cannot find `{command}`. Install Harbor with `uv tool install harbor`, "
                "or say how to run it with --harbor"
            )
        self.concurrent = concurrent
        self.keep = keep
        self.graded = 0

    @property
    def version(self) -> str:
        run = subprocess.run([*self.command, "--version"], capture_output=True, text=True)
        return run.stdout.strip() or "unknown"

    def grade(self, task: Task, submissions: Sequence[Submission]) -> dict[str, list[Result]]:
        """Run one Harbor job. The keys of the results are the names of the submissions."""
        runs = [submission for submission in submissions for _ in range(submission.times)]
        if not runs:
            return {}
        print(f"{task.name}: grading {plural(len(runs), 'submission')}", file=sys.stderr)
        with self._workspace(task) as workspace:
            for number, submission in enumerate(runs):
                folder = workspace / "tasks" / f"{number:03d}"
                _stage(task, submission, folder, link=not self.keep)
            wanted = outputs(task)
            self._run(workspace, [path for path in wanted if path not in task.artifacts])
            unread = [path for path in task.artifacts if path not in wanted]
            results = _collect(workspace / "jobs" / "foilcheck", wanted, unread)
        self.graded += len(runs)
        if large := {path for result in results.values() for path in result.too_large}:
            why = "larger than 50 MB, so nothing is checked in"
            print(f"{task.name}: {why} {listed(sorted(large))}", file=sys.stderr)
        graded: dict[str, list[Result]] = {}
        for number, submission in enumerate(runs):
            result = results.get(f"{number:03d}", Result(None, "it left no result"))
            if result.ungraded:
                raise FoilcheckError(
                    f"{task.name}: Harbor could not grade {submission.name}\n{result.error}"
                )
            graded.setdefault(submission.name, []).append(result)
        return graded

    def answer(self, task: Task) -> Files:
        """The files that the reference solution writes or changes."""
        graded = self.grade(task, [REFERENCE, NOTHING])
        right, untouched = graded[REFERENCE.name][0], graded[NOTHING.name][0]
        if not right.passed:
            raise FoilcheckError(
                f"{task.name}: the reference solution does not pass, so the right answer is "
                "unknown. `foilcheck grader` says why"
            )
        if untouched.passed:
            raise FoilcheckError(
                f"{task.name}: an agent that does nothing passes, so the right answer is unknown. "
                "Either it is there from the start, or the grader does not look for it"
            )
        return self.needed(task, right.made_over(untouched))

    def needed(self, task: Task, files: Files) -> Files:
        """The files without by-products, which nobody names and the grader does not miss."""

        def passes(some: Files) -> bool:
            alone = Submission("some of the files", files=some)
            return self.grade(task, [alone])[alone.name][0].passed

        named = {path: data for path, data in files.items() if task.names(path)}
        others = [path for path in files if path not in named]
        if not others or len(files) == 1:
            return files
        if named and passes(named):
            return named
        tries = [
            Submission(path, files={name: data for name, data in files.items() if name != path})
            for path in others[:MAX_FILES]
        ]
        graded = self.grade(task, tries)
        missed = {path for path in others if path not in graded or not graded[path][0].passed}
        kept = {path: data for path, data in files.items() if path in named or path in missed}
        # It may do without each of the others and still want some of them.
        return kept if missed and (len(kept) == len(files) or passes(kept)) else files

    @contextmanager
    def _workspace(self, task: Task) -> Iterator[Path]:
        if self.keep:
            self.keep.mkdir(parents=True, exist_ok=True)
            yield Path(tempfile.mkdtemp(prefix=f"{task.name}-", dir=self.keep))
            return
        folder = Path(tempfile.mkdtemp(prefix="foilcheck-"))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            if folder.exists():
                # Containers work as root, also in a folder that a compose file mounts.
                print(f"{task.name}: root owns some files left in {folder}", file=sys.stderr)

    def _run(self, workspace: Path, collect: Sequence[str]) -> None:
        overlay = workspace / "stop-at-once.yaml"
        overlay.write_text(_STOP_AT_ONCE)
        command = [
            *self.command, "run", "--path", str(workspace / "tasks"), "--agent", "oracle",
            "--env", "docker", "--n-concurrent", str(self.concurrent),
            "--jobs-dir", str(workspace / "jobs"), "--job-name", "foilcheck",
            "--extra-docker-compose", str(overlay), "--max-retries", "2", "--quiet", "--yes",
        ]  # fmt: skip
        for failure in _MACHINE_FAILURES:
            command += ["--retry-include", failure]
        for path in collect:
            command += ["--artifact", path]
        run = _finish(command)
        (workspace / "harbor.log").write_text(run.stdout + run.stderr)
        if run.returncode or not (workspace / "jobs" / "foilcheck" / "result.json").is_file():
            tail = "\n".join((run.stdout + run.stderr).strip().splitlines()[-15:])
            raise FoilcheckError(f"Harbor stopped with exit code {run.returncode}:\n{tail}")


def _finish(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Like `subprocess.run`, which at Ctrl-C kills Harbor before it removes its containers."""
    pipe, nothing = subprocess.PIPE, subprocess.DEVNULL
    with subprocess.Popen(command, stdin=nothing, stdout=pipe, stderr=pipe, text=True) as run:
        try:
            output, errors = run.communicate()
        except KeyboardInterrupt:
            print("Waiting for Harbor to remove its containers", file=sys.stderr)
            run.communicate()
            raise
    return subprocess.CompletedProcess(command, run.returncode, output, errors)


def outputs(task: Task) -> Sequence[str]:
    """The files and folders that decide the reward.

    A separate grader only receives the artifacts. A shared one reads what it wants, so its
    code tells more than the list of artifacts, which may hold only logs for people to read.
    """
    if task.separate_grader:
        return task.artifacts
    named = {path: PurePosixPath(path).parts for _, path in grader_paths(task)}
    found = [path for path, parts in named.items() if len(parts) > 2 and ".." not in parts]
    # Harbor collects no folder after a file inside it, so the folders come first.
    return sorted(found, key=len) or task.artifacts


def grader_paths(task: Task) -> Iterator[tuple[Path, str]]:
    """Paths in the grader's code that a submission may have to provide."""
    for file in sorted((task.path / "tests").rglob("*")):
        if file.suffix in (".py", ".sh"):
            for path in paths_in_code(file.read_text(errors="replace")):
                if not f"{path}/".startswith(tuple(f"{folder}/" for folder in _SYSTEM)):
                    yield file, path


def _stage(task: Task, submission: Submission, folder: Path, link: bool = True) -> None:
    """Copy the task, leaving out what Harbor does not use, and swap the solution.

    Input data can be large, so by default it is linked instead of copied. That is only
    safe if nobody writes to it: not when a compose file may mount it in the container,
    and not in a copy that the user keeps, because they may edit it.
    """
    skip = shutil.ignore_patterns("foils", "alternatives", ".git", "__pycache__")
    link = link and not (task.path / "environment" / "docker-compose.yaml").exists()
    folder.mkdir(parents=True)
    for entry in task.path.iterdir():
        if skip(str(task.path), [entry.name]):
            continue
        if entry.is_dir():
            shutil.copytree(
                entry,
                folder / entry.name,
                # The files of a foil must not be written through a link to somewhere else.
                symlinks=entry.name != "solution" or submission.overlay is None,
                ignore_dangling_symlinks=True,
                copy_function=_link if link and entry.name == "environment" else shutil.copy2,
            )
        else:
            shutil.copy2(entry, folder / entry.name)

    solution = folder / "solution"
    if submission.files is not None:
        shutil.rmtree(solution)
        for path, content in submission.files.items():
            _put(content, solution / "files" / PurePosixPath("/", path).relative_to("/"))
        _put(_DELIVER_FILES.encode(), solution / "solve.sh")
    elif submission.overlay is not None:
        for file in submission.overlay.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts:
                _put(file, solution / file.relative_to(submission.overlay))

    # Harbor does not pass --extra-docker-compose on to the grader's container.
    tests = folder / "tests"
    if (tests / "Dockerfile").is_file() and not (tests / "docker-compose.yaml").exists():
        _put(_STOP_AT_ONCE.encode(), tests / "docker-compose.yaml")


def _put(source: Path | bytes, target: Path) -> None:
    """Replace a file, with its permissions, instead of writing through what is there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    if isinstance(source, Path):
        shutil.copy2(source, target)
    else:
        target.write_bytes(source)


def _link(source: str, target: str) -> None:
    try:
        os.link(source, target)
    except OSError:  # it is on another disk
        shutil.copy2(source, target)


def _collect(job: Path, wanted: Sequence[str], unread: Sequence[str] = ()) -> dict[str, Result]:
    """Read every trial of a job. The keys are the names of the staged folders.

    `unread` are artifacts that the grader does not look at.
    """
    results = {}
    for file in job.glob("*/result.json"):
        trial = json.loads(file.read_text())
        rewards = (trial.get("verifier_result") or {}).get("rewards") or {}
        reward = rewards.get("reward", next(iter(rewards.values())) if len(rewards) == 1 else None)
        problem = trial.get("exception_info") or {}
        error = ": ".join(filter(None, map(problem.get, ("exception_type", "exception_message"))))
        if rewards and reward is None:
            error = "SeveralRewards: none of the scores is called `reward`"
        files, missing, too_large = _artifacts(file.parent, unread)
        results[Path(trial["config"]["task"]["path"]).name] = Result(
            reward=None if reward is None else float(reward),
            error=error,
            files=files,
            missing=tuple(path for path in missing if path in wanted),
            too_large=tuple(too_large),
            failures=_failures(file.parent / "verifier"),
        )
    return results


def _artifacts(trial: Path, unread: Sequence[str]) -> tuple[Files, list[str], list[str]]:
    """The collected files, the paths where Harbor found nothing, and the files too large."""
    manifest = trial / "artifacts" / "manifest.json"
    files: Files = {}
    missing: list[str] = []
    too_large: list[str] = []
    for entry in json.loads(manifest.read_text()) if manifest.is_file() else []:
        source, saved = entry["source"], trial / entry["destination"]
        if source in unread:
            continue
        if saved.is_file():
            found = {source: saved}
        elif saved.is_dir():
            found = {
                f"{source.rstrip('/')}/{file.relative_to(saved).as_posix()}": file
                for file in saved.rglob("*")
                if file.is_file()
            }
        else:
            missing.append(source)
            continue
        for path, file in found.items():
            if file.stat().st_size <= MAX_ARTIFACT:
                files[path] = file.read_bytes()
            else:
                too_large.append(path)
    return files, missing, too_large


def _failures(verifier: Path) -> tuple[str, ...]:
    """One line per failed test, from the CTRF report or else the end of the log."""
    try:
        tests = json.loads((verifier / "ctrf.json").read_text())["results"]["tests"]
        return tuple(
            f"{test['name'].rsplit('::', 1)[-1]}: {_reason(test)}"
            for test in tests
            if test["status"] == "failed"
        )
    except (OSError, ValueError, KeyError):
        log = verifier / "test-stdout.txt"
        text = log.read_text(errors="replace").strip() if log.is_file() else ""
        return tuple(text.splitlines()[-3:])


def _reason(test: dict) -> str:
    """The error itself: pytest marks its lines with an E."""
    trace = test.get("trace") or test.get("message") or "failed"
    marked = [line[2:].strip() for line in trace.splitlines() if line.startswith("E ")]
    return (marked or trace.strip().splitlines() or ["failed"])[0][:200]
