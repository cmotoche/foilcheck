"""Compare the submission with answer.csv, one column at a time."""

import csv
import math
from pathlib import Path

import pytest

SUBMISSION = Path("/app/carriers.csv")
ANSWER = Path("/tests/answer.csv")
KEY = "carrier"  # the column that names each row

# The instructions state the same limits. A column that is not here must match exactly.
TOLERANCE = {
    "on_time_rate": {"abs": 0.001},
}

COLUMNS = [
    "orders",
    "on_time_rate",
]


def read(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, skipinitialspace=True)
        rows = list(reader)
    columns = reader.fieldnames or []
    assert len(columns) == len(set(columns)), "two columns have the same name"
    names = [value(row[KEY]) for row in rows]
    assert len(names) == len(set(names)), f"two rows have the same {KEY}"
    return dict(zip(names, rows, strict=True))


def value(cell):
    """The number in a cell, so that 2, 2.0 and 2e0 are the same, or else its text."""
    try:
        number = float(cell)
    except ValueError:
        number = math.nan
    return number if math.isfinite(number) else cell.strip()


def test_rows():
    assert read(SUBMISSION).keys() == read(ANSWER).keys()


@pytest.mark.parametrize("column", COLUMNS)
def test_column(column):
    submitted = read(SUBMISSION)
    for name, row in read(ANSWER).items():
        given, right = value(submitted[name][column]), value(row[column])
        if column in TOLERANCE:
            assert given == pytest.approx(right, **TOLERANCE[column]), name
        else:
            assert given == right, name
