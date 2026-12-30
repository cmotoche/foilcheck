from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import local
import pytest

from foilcheck.harbor import Harbor

EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.fixture(autouse=True)
def no_docker(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Without the mark `harbor`, a test must also pass on a machine that has no Docker."""
    if not request.node.get_closest_marker("harbor"):
        monkeypatch.setenv("DOCKER_HOST", "tcp://127.0.0.1:1")


@pytest.fixture(params=["local", pytest.param("harbor", marks=pytest.mark.harbor)])
def harbor(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Every test that asks for this runs twice, but only `pytest -m harbor` needs Docker."""
    if request.param == "harbor":
        return Harbor()
    local.install(monkeypatch.setattr)
    return local.LocalHarbor()


@pytest.fixture
def example(tmp_path: Path) -> Callable[[str], Path]:
    """Copies an example task, so that a test can damage it."""
    return lambda name: Path(shutil.copytree(EXAMPLES / name, tmp_path / name))
