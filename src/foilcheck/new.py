"""Write a complete Harbor task from a brief.

The output path, the names of the fields and the tolerances appear in the
instructions, in task.toml and in the grader. All three are written from the
brief, so they cannot disagree.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterable
from importlib import resources
from pathlib import Path, PurePosixPath

from foilcheck.brief import DATA_FOLDER, RUNNERS, Brief
from foilcheck.task import FoilcheckError

_TASK_TOML = """\
schema_version = "1.4"
artifacts = [{output}]

[task]
name = {name}
version = "1.0.0"
description = {description}

[agent]
timeout_sec = 1800.0

[verifier]
environment_mode = "separate"
timeout_sec = 300.0

[environment]
build_timeout_sec = 600.0
"""

_TEST_SH = """\
#!/bin/bash
# Start from 0, so that a submission that breaks the grader still gets a verdict.
echo 0 > /logs/verifier/reward.txt

if pytest --ctrf /logs/verifier/ctrf.json -rA /tests/test_outputs.py; then
  echo 1 > /logs/verifier/reward.txt
fi
"""

_GRADER_IMAGE = """\
FROM python:3.12-slim

RUN pip install --no-cache-dir pytest==8.4.1 pytest-json-ctrf==0.3.5

WORKDIR /app
COPY . /tests/
"""


def create(brief: Brief, parent: Path) -> Path:
    """Write the task into a new folder of `parent`, and return its path."""
    folder = Path(parent) / brief.name.partition("/")[2]
    if folder.exists():
        raise FoilcheckError(f"{folder} already exists, so nothing was written")
    for name, source in _files(brief).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, Path):
            shutil.copyfile(source, target)
        else:
            target.write_text(source, encoding="utf-8")
    return folder


def _files(brief: Brief) -> dict[str, str | Path]:
    """Every file of the task: a text to write, or a file to copy."""
    files: dict[str, str | Path] = {
        "instruction.md": _instruction(brief),
        "task.toml": _TASK_TOML.format(
            # A JSON string is also a valid TOML string, unless it escapes an emoji.
            output=json.dumps(brief.output, ensure_ascii=False),
            name=json.dumps(brief.name),
            description=json.dumps(brief.description, ensure_ascii=False),
        ),
        "README.md": _readme(brief),
        "environment/Dockerfile": _agent_image(brief),
        "tests/Dockerfile": _GRADER_IMAGE,
        "tests/test.sh": _TEST_SH,
        "tests/test_outputs.py": _grader(brief),
        f"tests/answer{brief.answer.suffix}": brief.answer,
    }
    files |= {f"environment/data/{file.name}": file for file in brief.data}

    reference = _solution(brief.reference)
    files |= {f"solution/{name}": source for name, source in reference.items()}
    for kind, scripts in (("foils", brief.foils), ("alternatives", brief.alternatives)):
        for variant, script in scripts.items():
            for name, source in _solution(script).items():
                if source != reference.get(name):  # only what replaces the reference
                    files[f"{kind}/{variant}/{name}"] = source
    return files


def _solution(script: Path) -> dict[str, str | Path]:
    if script.suffix == ".sh":
        return {"solve.sh": script}
    name = f"solve{script.suffix}"
    run = f"{RUNNERS[script.suffix.lower()]} /solution/{name}"
    return {"solve.sh": f"#!/bin/bash\nset -euo pipefail\n{run}\n", name: script}


def _instruction(brief: Brief) -> str:
    if brief.key:
        header = ",".join(field.name for field in brief.fields)
        format = f"a CSV file with the header `{header}` and one row per {brief.key}, in any order"
    else:
        format = "a JSON object with these keys"
    lines = [
        f"- `{field.name}` ({field.kind}): {field.means}. {field.limit}" for field in brief.fields
    ]
    return f"{brief.ask}\n\nWrite `{brief.output}`, {format}:\n\n" + "\n".join(lines) + "\n"


def _readme(brief: Brief) -> str:
    title = brief.name.partition("/")[2]
    trap = f"\n**The trap.** {brief.trap}\n" if brief.trap else ""
    return f"# {title}\n\n{brief.description}\n{trap}"


def _agent_image(brief: Brief) -> str:
    install = f"RUN pip install --no-cache-dir {' '.join(brief.packages)}\n\n"
    return (
        f"FROM {brief.image}\n\n{install if brief.packages else ''}"
        f"WORKDIR /app\nCOPY data {DATA_FOLDER}\n"
    )


def _grader(brief: Brief) -> str:
    kind = "table" if PurePosixPath(brief.output).suffix == ".csv" else "json"
    template = resources.files("foilcheck").joinpath(f"templates/grade_{kind}.py")
    text = template.read_text(encoding="utf-8")
    tolerant = [field for field in brief.fields if field.tolerance]
    for mark, value in {
        '"{{submission}}"': json.dumps(brief.output, ensure_ascii=False),
        '"{{key}}"': json.dumps(brief.key, ensure_ascii=False),
        "    # {{tolerance}}\n": _lines(
            f"{json.dumps(field.name, ensure_ascii=False)}: {json.dumps(field.tolerance)},"
            for field in tolerant
        ),
        "    # {{columns}}\n": _lines(
            f"{json.dumps(field.name, ensure_ascii=False)},"
            for field in brief.fields
            if field.name != brief.key
        ),
    }.items():
        text = text.replace(mark, value)
    return text


def _lines(items: Iterable[str]) -> str:
    return "".join(f"    {item}\n" for item in items)
