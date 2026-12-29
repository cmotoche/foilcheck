from __future__ import annotations

import io
import tarfile

import pytest

from foilcheck import image
from foilcheck.task import FoilcheckError, Task

BASE = {"etc/os": b"1", "usr/lib/a.py": b"old", "app/notes": b"old"}
TASK = {"etc/os": b"1", "usr/lib/a.py": b"newer", "app/notes": b"newer", "app/data.csv": b"1"}


@pytest.mark.parametrize(
    ("layers_of_the_task", "added"),
    [
        (["base", "data"], {"/usr/lib/a.py", "/app/notes", "/app/data.csv"}),
        (["older base", "data"], {"/app/notes", "/app/data.csv"}),
    ],
    ids=["built from this base", "built from another version of the base"],
)
def test_files_of_the_base_image_are_left_out(monkeypatch, layers_of_the_task, added):
    def entries(name):
        file = io.BytesIO()
        with tarfile.open(fileobj=file, mode="w") as archive:
            for path, content in {"base": BASE, "task": TASK}[name].items():
                entry = tarfile.TarInfo(path)
                entry.size = len(content)
                archive.addfile(entry, io.BytesIO(content))
        file.seek(0)
        with tarfile.open(fileobj=file) as archive:
            yield from ((entry, archive) for entry in archive)

    monkeypatch.setattr(image, "_entries", entries)
    layers = {"base": ["base"], "task": layers_of_the_task}
    monkeypatch.setattr(image, "_layers", layers.__getitem__)
    assert dict(image.added_files("task", "base")).keys() == added
    assert dict(image.added_files("task", None)).keys() == {f"/{path}" for path in TASK}


@pytest.fixture
def ready_made(tmp_path, monkeypatch):
    """A task with a ready-made image, and a list of what Docker was asked for."""
    asked = []

    def docker(*arguments):
        asked.append(arguments[0])
        if "missing" in arguments and "pull" not in asked:
            raise FoilcheckError("there is no such image")
        return "/work" if "{{.Config.WorkingDir}}" in arguments else "PATH=/bin"

    monkeypatch.setattr(image, "docker", docker)
    monkeypatch.setattr(image, "added_files", lambda *_: [("/app/a.csv", b"1")])
    (tmp_path / "environment" / "data").mkdir(parents=True)
    (tmp_path / "environment" / "data" / "b.csv").write_bytes(b"2")
    return Task(tmp_path, "", (), True, ready_image="missing", variables=("B=2",)), asked


def test_harbor_adds_files_and_variables_to_a_ready_made_image(ready_made):
    task, asked = ready_made
    container = image.look_inside(task)
    assert container.files == {"/app/a.csv": b"1", "/work/data/b.csv": b"2"}
    assert container.variables.splitlines() == ["PATH=/bin", "B=2"]
    assert asked.count("pull") == 1


def test_harbor_adds_no_files_when_the_image_can_be_built(ready_made):
    task, _ = ready_made
    (task.path / "environment" / "Dockerfile").write_text("FROM python:3.12-slim\n")
    assert image.look_inside(task).files == {"/app/a.csv": b"1"}
