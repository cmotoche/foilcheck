"""Read a Harbor task folder."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from foilcheck.wording import mentions_file


class FoilcheckError(Exception):
    """The check could not be done at all. The command exits with code 2."""


@dataclass(frozen=True)
class Task:
    path: Path
    instruction: str
    artifacts: tuple[str, ...]
    separate_grader: bool
    ready_image: str | None = None  # used instead of building environment/Dockerfile
    variables: tuple[str, ...] = ()  # NAME=value, set by task.toml where the agent works
    workdir: str | None = None

    @property
    def name(self) -> str:
        return self.path.name

    @cached_property
    def start(self) -> str:
        """The folder where the agent starts to work."""
        dockerfile = self.path / "environment" / "Dockerfile"
        steps = dockerfile.read_text(encoding="utf-8") if dockerfile.is_file() else ""
        found = re.findall(r"^\s*WORKDIR\s+[\"']?(/[^\s\"']*)", steps, re.M | re.I)
        return self.workdir or (found[-1] if found else "/app")

    def names(self, path: str) -> bool:
        """Whether the instructions name a file."""
        return mentions_file(self.instruction, path, self.start)

    @property
    def foils(self) -> dict[str, Path]:
        """Credible wrong methods. Each folder replaces files in solution/."""
        return self._variants("foils")

    @property
    def alternatives(self) -> dict[str, Path]:
        """Other right methods, laid out like the foils."""
        return self._variants("alternatives")

    def _variants(self, folder: str) -> dict[str, Path]:
        root = self.path / folder
        if not root.is_dir():
            return {}
        found = {entry.name: entry for entry in sorted(root.iterdir()) if entry.is_dir()}
        for name, entry in found.items():
            if not any(file.is_file() for file in entry.rglob("*")):
                raise FoilcheckError(f"{folder}/{name} is empty")
        return found

    @classmethod
    def load(cls, folder: Path) -> Task:
        folder = Path(folder).resolve()
        config_file = folder / "task.toml"
        if not config_file.is_file():
            raise FoilcheckError(f"{folder} is not a Harbor task: it has no task.toml")
        try:
            config = tomllib.loads(config_file.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise FoilcheckError(f"{config_file} is not valid TOML: {error}") from error
        if config.get("steps") or (folder / "steps").is_dir():
            raise FoilcheckError(f"{folder.name} has several steps, which is not supported yet")
        environment = config.get("environment", {})
        if str(environment.get("os", "linux")).lower() != "linux":
            raise FoilcheckError(f"{folder.name} is not a Linux task")
        for needed in ("instruction.md", "solution/solve.sh", "tests/test.sh"):
            if not (folder / needed).is_file():
                raise FoilcheckError(f"{folder.name} has no {needed}")
        try:
            instruction = (folder / "instruction.md").read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise FoilcheckError(f"{folder}/instruction.md is not UTF-8 text: {error}") from error

        verifier = config.get("verifier", {})
        mode = verifier.get("environment_mode")
        return cls(
            path=folder,
            instruction=instruction,
            artifacts=tuple(
                item if isinstance(item, str) else item["source"]
                for item in config.get("artifacts", [])
            ),
            separate_grader=mode == "separate" or (mode is None and "environment" in verifier),
            ready_image=environment.get("docker_image"),
            variables=tuple(f"{name}={text}" for name, text in environment.get("env", {}).items()),
            workdir=environment.get("workdir"),
        )
