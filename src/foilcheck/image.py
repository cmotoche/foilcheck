"""List the files that an agent finds in its container, as the image really has them."""

from __future__ import annotations

import json
import re
import subprocess
import tarfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from foilcheck.task import FoilcheckError, Task

MAX_FILE = 50_000_000  # bytes; larger files are listed but not opened

_INSTALLED = re.compile(
    r"/(usr|lib(32|64|x32)?|s?bin|etc|opt|var/lib)/"
    r"|.*/(site-packages|dist-packages|node_modules)/"
)
_FROM = re.compile(r"\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*", re.I)
_HEREDOC = re.compile(r"<<-?\s*([\"']?)(\w+)\1.*?^\s*\2\s*$", re.S | re.M)


@dataclass(frozen=True)
class Container:
    """What an agent can read before it does anything."""

    base: str | None  # the public image it was built from
    files: dict[str, bytes | None]  # not in the base; None when too large to open
    variables: str


def look_inside(task: Task) -> Container:
    with agent_image(task) as (name, base):
        files = dict(added_files(name, base))
        variables = "\n".join([environment_variables(name), *task.variables])
        if task.ready_image:
            files |= _uploaded_files(task)
    return Container(base, files, variables)


def _uploaded_files(task: Task) -> dict[str, bytes | None]:
    """Harbor copies environment/ into a ready-made image, unless it says how to build one."""
    folder = task.path / "environment"
    if (folder / "Dockerfile").exists() or (folder / "docker-compose.yaml").exists():
        return {}
    start = task.workdir or _inspect(task.ready_image or "", "{{.Config.WorkingDir}}")
    return {
        f"{start.rstrip('/')}/{file.relative_to(folder).as_posix()}": (
            file.read_bytes() if file.stat().st_size <= MAX_FILE else None
        )
        for file in folder.rglob("*")
        if file.is_file()
    }


def is_installed(path: str) -> bool:
    """Whether a file belongs to installed software, going by its folder."""
    return _INSTALLED.match(path) is not None


def docker(*arguments: str) -> str:
    try:
        run = subprocess.run(["docker", *arguments], capture_output=True, text=True)
    except FileNotFoundError as error:
        raise FoilcheckError("cannot find `docker`") from error
    if run.returncode:
        tail = "\n".join(run.stderr.strip().splitlines()[-10:])
        raise FoilcheckError(f"`docker {arguments[0]}` failed:\n{tail}")
    return run.stdout.strip()


@contextmanager
def agent_image(task: Task) -> Iterator[tuple[str, str | None]]:
    """The image the agent works in, and the public image it was built from."""
    dockerfile = task.path / "environment" / "Dockerfile"
    base = base_image(dockerfile.read_text(encoding="utf-8")) if dockerfile.is_file() else None
    if task.ready_image:
        try:
            _inspect(task.ready_image, "{{.Id}}")
        except FoilcheckError:  # it is not on this machine yet
            docker("pull", "--quiet", task.ready_image)
        yield task.ready_image, base
        return
    if not dockerfile.is_file():
        raise FoilcheckError(f"{task.name} has neither environment/Dockerfile nor a docker_image")
    # Its own tag, because removing an image by its id would also remove the user's tags.
    image = f"foilcheck-{uuid.uuid4().hex[:12]}"
    docker("build", "--quiet", "--tag", image, str(dockerfile.parent))
    try:
        yield image, base
    finally:
        subprocess.run(["docker", "image", "rm", image], capture_output=True)


def base_image(dockerfile: str) -> str | None:
    """The image that the last stage starts from, or None if it cannot be told."""
    defaults: dict[str, str] = {}
    stages: dict[str, str] = {}
    last = None
    # Scripts inside a Dockerfile have lines such as `from math import pi`.
    recipe = re.sub(r"\\\s*\n", " ", _HEREDOC.sub("", dockerfile))
    for line in recipe.splitlines():
        if match := re.match(r"\s*ARG\s+(\w+)=(\S+)", line, re.I):
            defaults[match[1]] = match[2].strip("\"'")
        elif match := _FROM.fullmatch(line):
            source = re.sub(r"\$\{?(\w+)\}?", lambda name: defaults.get(name[1], name[0]), match[1])
            last = stages.get(source.lower(), source)
            if match[2]:
                stages[match[2].lower()] = last
    return None if last is None or last == "scratch" or "$" in last else last


def _entries(image: str) -> Iterator[tuple[tarfile.TarInfo, tarfile.TarFile]]:
    """Stream every regular file of an image without unpacking it to disk."""
    container = docker("create", image, "true")
    try:
        with (
            subprocess.Popen(["docker", "export", container], stdout=subprocess.PIPE) as export,
            tarfile.open(fileobj=export.stdout, mode="r|") as archive,
        ):
            for entry in archive:
                if entry.isfile():
                    yield entry, archive
    finally:
        subprocess.run(["docker", "rm", "--force", container], capture_output=True)


def added_files(image: str, base: str | None) -> Iterator[tuple[str, bytes | None]]:
    """Files that are not in the base image. The content is None when it is too large."""
    known = {}
    if base:
        known = {entry.name: (entry.size, entry.mtime) for entry, _ in _entries(base)}
    # A ready-made image may come from an older version of its base. Then most software
    # differs only because the base was updated.
    updated = base is not None and _layers(image)[: len(_layers(base))] != _layers(base)
    for entry, archive in _entries(image):
        path = f"/{entry.name}"
        if entry.name in known:
            same = known[entry.name] == (entry.size, entry.mtime)
            if same or (updated and is_installed(path)):
                continue
        stream = archive.extractfile(entry) if entry.size <= MAX_FILE else None
        yield path, stream.read() if stream else None


def _inspect(image: str, template: str) -> str:
    return docker("image", "inspect", "--format", template, image)


def _layers(image: str) -> list[str]:
    return json.loads(_inspect(image, "{{json .RootFS.Layers}}"))


def environment_variables(image: str) -> str:
    return _inspect(image, "{{range .Config.Env}}{{println .}}{{end}}")


def as_text(content: bytes) -> str | None:
    """None if the file is binary."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", errors="replace")
    if b"\0" in content[:8192]:
        return None
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")
