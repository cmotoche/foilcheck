"""Compare the submission with answer.json, one value at a time."""

import json
from pathlib import Path

import pytest

SUBMISSION = Path("/app/totals.json")
ANSWER = json.loads(Path("/tests/answer.json").read_text())

# The instructions state the same limits. A value that is not here must match exactly.
TOLERANCE = {
    "hours": {"abs": 0.01},
}


def unique(pairs):
    assert len(pairs) == len(dict(pairs)), "a name appears twice"
    return dict(pairs)


@pytest.mark.parametrize("name", ANSWER)
def test_value(name):
    text = SUBMISSION.read_text(encoding="utf-8-sig")
    submitted = json.loads(text, object_pairs_hook=unique)[name]
    if name in TOLERANCE:
        assert submitted == pytest.approx(ANSWER[name], **TOLERANCE[name])
    else:
        assert submitted == ANSWER[name]
