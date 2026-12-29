"""Run every example in the documentation, and compare what it prints."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import local
import pytest

ROOT = Path(__file__).parents[1]

Example = list[tuple[str, str]]  # commands, each with the output below it


def examples(page: str) -> Iterator[Example]:
    """The console blocks of a page."""
    for block in re.findall(r"^```console\n(.*?)^```", (ROOT / page).read_text(), re.S | re.M):
        chunks = [chunk.partition("\n") for chunk in re.split(r"^\$ ", block, flags=re.M)[1:]]
        yield [(command, output) for command, _, output in chunks]


def play(example: Example, folder: Path, foilcheck: str) -> list[str]:
    """What the commands print, one after another, next to a copy of the examples folder."""
    shutil.copytree(ROOT / "examples", folder / "examples")
    program = folder / "bin" / "foilcheck"
    program.parent.mkdir()
    program.write_text(f'#!/bin/sh\nexec {foilcheck} "$@"\n')
    program.chmod(0o755)
    search = f"{program.parent}{os.pathsep}{os.environ['PATH']}"
    environment = os.environ | {"PATH": search, "LC_ALL": "C"}
    printed = []
    for command, _ in example:
        run = subprocess.run(
            ["bash", "-c", command], cwd=folder, env=environment, capture_output=True, text=True
        )
        printed.append(run.stdout + (run.stderr if run.returncode == 2 else ""))
    return printed


def plain(output: str) -> str:
    return re.sub(r"graded by Harbor \S+", "graded by Harbor", output).strip()


@pytest.mark.parametrize(
    "example",
    [
        pytest.param(example, id=f"{page} {number}")
        for page in ("README.md", "docs/commands.md")
        for number, example in enumerate(examples(page), start=1)
    ],
)
def test_the_documented_output_is_real(tmp_path, harbor, example):
    stand_in = isinstance(harbor, local.LocalHarbor)
    foilcheck = f"{sys.executable} {local.__file__ if stand_in else '-m foilcheck'}"
    printed = play(example, tmp_path, foilcheck)
    for (command, expected), actual in zip(example, printed, strict=True):
        assert plain(actual) == plain(expected), command


def test_the_documented_brief_is_the_example():
    (block,) = re.findall(r"```toml\n(.*?)```", (ROOT / "docs/commands.md").read_text(), re.S)
    example = ROOT / "examples" / "briefs" / "night-shifts" / "brief.toml"
    assert tomllib.loads(block) == tomllib.loads(example.read_text())
