from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import local
import pytest

from foilcheck.harbor import Harbor

EXAMPLES = Path(__file__).parents[1] / "examples"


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
