from __future__ import annotations

import pickle
import random
import sqlite3
import struct

import pytest

from foilcheck import numbers
from foilcheck.numbers import Answer

KNOWN = {"p": "0.638217", "b": "1.047263", "count": "4180", "low": "-12.50631"}
ANSWERS = [Answer.read(label, number) for label, number in KNOWN.items()]


def search(text: str) -> numbers.Matches:
    return numbers.search(numbers.in_text(text), ANSWERS)


@pytest.mark.parametrize(
    ("text", "label", "token"),
    [
        ("b was 1.047263 before", "b", "1.047263"),
        ("b was 1.0473 before", "b", "1.0473"),  # rounded
        ("b was 1.0472 before", "b", "1.0472"),  # cut off
        ("b = 1.047263e0;", "b", "1.047263e0"),
        ("p is 63.8217% here", "p", "63.8217"),
        ("we sold 4,180 loaves", "count", "4,180"),
        ("out of 4,180, we sold", "count", "4,180"),
        ("a road of 1.0473km", "b", "1.0473"),
        ("a field of 1.0473km2", "b", "1.0473"),
        ("a field of 1.0473km²", "b", "1.0473"),
        ("from 7 to \u221212.5063 degrees", "low", "-12.5063"),  # the minus sign of a typesetter
    ],
)
def test_copies_are_found(text, label, token):
    matches = search(text)
    assert matches.found == {label: token} and matches.chance < 0.005


@pytest.mark.parametrize("text", ["1.05", "1.049", "1.0455", "41800", "v4.180.1", "x1.047263", ""])
def test_other_numbers_are_not(text):
    assert not search(text).found


def test_the_same_number_written_in_several_ways():
    matches = search("1.047263, or 1.0473, or 1.05, or 1.0473")
    assert matches.found == {"b": "1.047263"} and matches.chance < 0.005


def test_a_match_among_many_similar_numbers_means_nothing():
    dice = random.Random(1)
    table = " ".join(f"{dice.uniform(0.5, 2):.4f}" for _ in range(10_000))
    matches = search(table)
    assert "b" in matches.found and matches.chance > 0.05


def test_large_tables_raise_no_alarm():
    alarms = 0
    for seed in range(40):
        dice = random.Random(seed)
        table = " ".join(f"{dice.lognormvariate(0, 2):.5g}" for _ in range(2_000))
        alarms += search(table).chance < 0.001
    assert alarms == 0


@pytest.mark.parametrize(
    "content",
    [
        pickle.dumps({"b": 1.047263}),
        struct.pack("<3d", 7.5, 1.047263, 3.25),
        struct.pack(">f", 1.047263),
        b"price1.047263each",
    ],
    ids=["pickle", "8 bytes", "4 bytes", "text next to other text"],
)
def test_raw_copies_are_found(content):
    matches = numbers.search_raw(b"\0\1\2" + content + b"\0", ANSWERS)
    assert set(matches.found) == {"b"} and matches.chance < 1e-3


def test_a_copy_in_a_database_is_found(tmp_path):
    with sqlite3.connect(tmp_path / "old.db") as database:
        database.execute("create table results (name text, value real)")
        database.execute("insert into results values ('price', 1.047263)")
    database.close()
    matches = numbers.search_raw((tmp_path / "old.db").read_bytes(), ANSWERS)
    assert set(matches.found) == {"b"} and matches.chance < 1e-3


def test_a_number_too_large_for_four_bytes():
    huge = [Answer.read("x", "6.02214e50")]
    assert numbers.search_raw(b"\0" * 100, huge).found == {}
    assert set(numbers.search_raw(struct.pack("<d", 6.02214e50), huge).found) == {"x"}


@pytest.mark.parametrize("text", ["3.2145e-310", "1.234e-307", "1.2345e308"])
def test_very_small_and_very_large_numbers(text):
    matches = numbers.search([text, "1e-400", "1e400", "0"], [Answer.read("p", text)])
    assert matches.found == {"p": text} and matches.chance < 0.005


def test_the_last_digits_can_differ_between_computers():
    answers = [Answer.read("b", "1.0472630174256272")]
    assert numbers.search(["1.0472630174256267"], answers).found
    assert not numbers.search(["1.0472630184256272"], answers).found


def test_each_match_is_also_weighed_alone():
    dice = random.Random(1)
    table = [f"{dice.uniform(0.5, 2):.4f}" for _ in range(10_000)]
    matches = numbers.search([*table, "4180"], ANSWERS)
    assert matches.found.keys() == {"count", "b"}
    assert matches.certain(0.01) == {"count"}


def test_a_long_answer_is_found_whole():
    dice = random.Random(1)
    values = [dice.uniform(1, 9) for _ in range(400)]
    answers = [Answer.read(str(value), str(value)) for value in values]
    for matches in (
        numbers.search(map(str, values), answers),
        numbers.search_raw(struct.pack("<400d", *values), answers),
    ):
        assert len(matches.found) == 400 and matches.chance == 0


def test_random_bytes_raise_no_alarm():
    content = random.Random(1).randbytes(300_000)
    assert numbers.search_raw(content, ANSWERS).chance > 1e-3


@pytest.mark.parametrize("text", ["0.25", "0", "inf", "nan", "2016"])
def test_numbers_that_cannot_be_searched(text):
    assert Answer.read("x", text) is None


def test_almost():
    assert numbers.almost("0.638206", ANSWERS).label == "p"
    assert numbers.almost("0.6382", ANSWERS) is None  # rounded, not mistyped
    assert numbers.almost("0.6", ANSWERS) is None
    assert numbers.almost("1e-400", ANSWERS) is None
