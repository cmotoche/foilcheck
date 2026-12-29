from __future__ import annotations

import csv
import io
import json
import sys

import pytest

from foilcheck.compare import differences, right_part
from foilcheck.documents import Document, as_number
from foilcheck.submissions import Column, derive, derive_together, untried_fields

TABLE = b"shop,rate,days\na,0.7312,120\nb,0.4185,80\n"
OBJECT = b'{"n": 4180, "price": 3.4182, "note": "<new>"}'
SCORE = "The accuracy must be at least 0.9."


def cases(files, instruction="Write the file.", named=(), copied=()):
    found = derive(files, instruction, named, copied)
    assert len({case.name for case in found}) == len(found)
    return {case.name: case for case in found}


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("a.csv", b"x,y\n1,2\n3\n"),
        ("a.csv", b"x,x\n1,2\n"),
        ("a.json", b"{'x': 1}"),
        ("a.bin", b"\0\1"),
        ("a.txt", b"one line\nand another\n"),
        ("a.csv", b"1,2\n3,4\n"),
        ("a.csv", b"x\n" + b"1" * 200_000),
        ("a.json", b"[" * 200_000),
    ],
    ids=[
        "short row",
        "twin columns",
        "no JSON",
        "binary",
        "two lines",
        "no header",
        "huge cell",
        "deep JSON",
    ],
)
def test_files_that_cannot_be_rewritten_are_left_alone(path, content):
    assert Document.read(path, content) is None


def test_a_table_with_semicolons():
    table = b'shop;rate\n"a;b";0,5\nc;0,75\n'
    document = Document.read("a.csv", table)
    assert document.value == [{"shop": "a;b", "rate": "0,5"}, {"shop": "c", "rate": "0,75"}]
    assert document.write(document.value) == table


def test_wrong_tables_are_wrong():
    found = cases({"/app/a.csv": TABLE})
    wrong = {name for name, case in found.items() if not case.should_pass}
    assert wrong == {
        "an empty file",
        "the header without any rows",
        "every number set to 0",
        "every number set to NaN",
        "shop inside a denial, the rest right",
        "shop wrong, the rest right",
        "rate wrong, the rest right",
        "rate too high, the rest right",
        "days wrong, the rest right",
        "days too high, the rest right",
        "rate missing, the rest right",
        "days missing, the rest right",
        "last row wrong, the rest right",
        "last row missing",
        "right values in the wrong rows",
        "one row too many",
        "first row twice, wrong and then right",
        "first row twice, right and then wrong",
    }
    assert found["days wrong, the rest right"].files["/app/a.csv"] == (
        b"shop,rate,days\na,0.7312,71\nb,0.4185,80\n"
    )
    assert found["every number set to NaN"].files["/app/a.csv"] == (
        b"shop,rate,days\na,nan,120\nb,nan,80\n"
    )


def test_a_quote_is_no_quote_in_a_table_with_tabs():
    found = cases({"a.tsv": TABLE.replace(b",", b"\t")})
    assert "Windows line endings" in found and "every value in quotes" not in found


def test_rewritten_tables_hold_the_same_values():
    table = TABLE.replace(b"b,", b'"b, too",').replace(b"0.7312", b"0.73120000000001")
    found = {name: case for name, case in cases({"a.csv": table}).items() if case.should_pass}
    assert "rows in reverse order" in found and "every value in quotes" in found
    expected = [["a", 0.7312, 120.0], ["b, too", 0.4185, 80.0]]
    assert "numbers off by a trillionth" in found
    for case in found.values():
        text = case.files["a.csv"].decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text), skipinitialspace=True))
        values = [[row["shop"], float(row["rate"]), float(row["days"])] for row in rows]
        for row, right in zip(sorted(values), expected, strict=True):
            assert row == [right[0], pytest.approx(right[1], rel=2e-12), right[2]], case.name


@pytest.mark.parametrize(
    ("other", "part"),
    [
        ({"/a.json": b'{"n": 3, "x": 0.5}', "/b.json": b'{"k": 7}'}, 1),
        ({"/a.json": b'{"n": 3, "x": 0.9}', "/b.json": b'{"k": 7}'}, 0.75),
        ({"/a.json": b'{"n": 3, "x": 0.5}'}, 2 / 3),
        ({"/b.json": b'{"k": 7}'}, 0.5),
        ({"/a.json": b'{"n": 0, "x": 0}', "/b.json": b"broken"}, 0),
    ],
)
def test_the_part_of_an_answer_that_is_right(other, part):
    right = {"/a.json": b'{"n": 3, "x": 0.5}', "/b.json": b'{"k": 7}'}
    assert right_part(right, other) == pytest.approx(part)


def test_a_value_with_an_error_that_is_allowed_is_right():
    right, other = {"a.json": b"[1.0, 2.0, 5.0, 5.0]"}, {"a.json": b"[5.04, 1.01, 3.0, 9.0]"}
    instruction = "All numbers must be within 1% of the right value."
    assert right_part(right, other) == 0
    assert right_part(right, other, instruction) == pytest.approx(0.5)


def test_any_answer_is_as_right_as_itself():
    answer = {"a.json": b'{"n": 12345678901234567890, "x": [NaN, Infinity, -1e400, 0.1, "a"]}'}
    assert right_part(answer, answer, "All numbers must be within 0.1.") == 1


def test_differences_that_are_allowed_only_count_if_there_are_no_others():
    right, near = {"a.json": b'{"n": 3, "x": 0.5}'}, {"a.json": b'{"n": 3, "x": 0.51}'}
    far = {"a.json": b'{"n": 4, "x": 0.51}'}
    instruction = "`n` must match exactly, and `x` must be within 0.02."
    assert differences(right, near, instruction) == ["x: 0.51 instead of 0.5"]
    assert differences(right, far, instruction) == ["n: 4 instead of 3"]
    assert differences(right, far) == ["n: 4 instead of 3", "x: 0.51 instead of 0.5"]


@pytest.mark.parametrize(
    ("instruction", "reversed_too"),
    [
        ("One row per shop.", True),
        ("One row per shop, in any order.", True),
        ("One row per shop, sorted by rate.", False),
        ("Rank the shops.", False),
        ("Write these rows: a,<rate>,<days> and b,<rate>,<days>.", False),
        ("One row per shop, largest rate first.", False),
        ("One row per shop, busiest first.", False),
        ("One row per shop, by increasing rate.", False),
        ("One row per shop, from best to worst.", False),
        ("One row per shop, from the highest tax rate to the lowest.", False),
        ("One row per day, earliest to latest.", False),
        ("One row per shop, in the order of the list, which does not repeat any.", False),
        ("One row per shop, in no particular order.", True),
        ("One row per shop, as they appear in the list.", False),
        ("One row per shop. Give the highest rate to four decimals.", True),
        ("In order to compare the shops, read orders.csv.", True),
        ("One row per shop. The order of the rows does not matter.", True),
        ("One row per shop. Round the test rate to the nearest 0.001.", True),
        ("One row per shop, from the farthest to the nearest.", False),
        ("One row per shop. The first row must be the shop with the highest rate.", False),
        ("One row per shop, starting with the largest.", False),
        ("One row per shop. Keep the column order. A byte-order mark is fine.", True),
    ],
)
def test_rows_are_reversed_only_if_the_order_is_free(instruction, reversed_too):
    assert ("rows in reverse order" in cases({"a.csv": TABLE}, instruction)) is reversed_too


@pytest.mark.parametrize(
    ("instruction", "form"),
    [
        ("Do not quote the values.", "every value in quotes"),
        ("Use LF line endings.", "Windows line endings"),
        ("End the file with a newline.", "no newline at the end"),
        ("The file must match ours byte for byte.", "every value in quotes"),
    ],
)
def test_a_form_that_the_instructions_may_rule_out_is_a_minor_one(instruction, form):
    assert cases({"a.csv": TABLE}, instruction)[form].minor
    assert not cases({"a.csv": TABLE})[form].minor


def test_a_damaged_row_is_still_about_the_same_thing():
    def doubled(table: bytes) -> list[str]:
        name = "first row twice, wrong and then right"
        return cases({"a.csv": table})[name].files["a.csv"].decode().splitlines()[1:3]

    assert doubled(b"shop,days\na,120\nb,80\n") == ["a,71", "a,120"]
    assert doubled(b"month,color\n1,red\n2,blue\n") == ["1,blue", "1,red"]
    assert doubled(b"week,day,loaves\n1,1,30\n1,2,40\n") == ["1,1,13", "1,1,30"]
    assert doubled(b"size,price\n0.1,30\n0.5,40\n") == ["0.1,13", "0.1,30"]
    assert doubled(b"price,shop\n0.5,a\n1.5,b\n") == ["1.1,a", "0.5,a"]


def test_a_small_number_in_a_table_is_wrong_by_as_much_as_a_large_one():
    ranking = b"rank,share\n1,0.6\n2,0.398\n3,0.002\n"
    last = cases({"a.csv": ranking})["last row wrong, the rest right"]
    assert last.files["a.csv"].endswith(b"\n3,0.242\n")


@pytest.mark.parametrize(
    ("instruction", "furthest"),
    [
        ("It must be within 0.5 of the right price.", 5.3),
        ("A price within 50 percent is close enough.", 1.8),
        ("The tolerance is ±0.2.", 2.3),
        ("The price has to be right, ± 50%.", 1.8),
        ("The price has to be right, +/- 0.5.", 5.3),
        ("Come within a factor of 3.", 6.3),
        ("Come within an order of magnitude.", 27.3),
        ("It must be within 5 days of the right date.", 50.3),
    ],
)
def test_a_wide_tolerance_needs_a_larger_mistake(instruction, furthest):
    found = cases({"a.json": b"0.3"}, instruction)
    assert found["the value wrong"].minor and not found["the value very wrong"].minor
    very_wrong = found["the value very wrong"].files["a.json"]
    assert json.loads(very_wrong) == pytest.approx(furthest)


@pytest.mark.parametrize(
    "instruction",
    [
        "It must be within 0.01 of the right price.",
        "Your script must finish within 600 seconds.",
        "Your script must finish within\n1,200 seconds.",
        "Use only orders within 30 days of the last one.",
        "Take the median price of a window of ±3 days.",
        "Say `p` within 9 of the right one.",
    ],
)
def test_other_limits_are_no_wide_tolerance(instruction):
    found = cases({"a.json": b'{"price": 0.3, "p": 0.2}'}, instruction)
    assert not found["price wrong, the rest right"].minor
    assert "price very wrong, the rest right" not in found


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ([0], [1]),
        ([1], [0]),
        ([0.0], [0.4]),
        ([-1.0], [-0.6]),
        ([1, 0, 0, 1], [0, 1, 1, 1]),  # labels that exist, and not the same ones reordered
        ([1, 0, 0], [0, 0, 0]),
        ([0, 0, 1, 1, 2, 2], [1, 1, 0, 0, 1, 2]),  # other groups, and not the same with new names
        ([0, 1, 2], [1, 1, 2]),
        ([-7.5, -6.0, -5.5], [-4.5, -3.0, -5.5]),  # other differences
        ([0.91, 0.12, 0.35], [0.54, 0.49, 0.35]),  # not so far off that no tolerance is as wide
        ([3, 17, 77, 102], [44, 58, 36, 102]),  # no other number of the list
        (["a", "b", "c", "d"], ["d", "d", "d", "d"]),  # few right names, for any fair score
        (["yes", "no", "no"], ["no", "no", "no"]),
        (["wrong", "wrong"], ["right", "wrong"]),
        ([True, True, False], [False, True, False]),
        (["2.5", "", "1.5"], ["1.5", "1.5", "1.5"]),  # among numbers, a text would be rejected
        (["2.5", None, "1.5"], ["1.5", "1.5", "1.5"]),
        ([None, None], ["wrong", None]),
        (["None", None], ["wrong", None]),
        ([None, "None"], ["None", "None"]),
    ],
)
def test_a_wrong_column_looks_right(right, wrong):
    column = Column(right)
    assert column.spoiled(column.step) == pytest.approx(wrong)


@pytest.mark.parametrize(
    ("values", "direction"),
    [("[2.5, 0]", "high"), ("[-2.5, 0]", "low"), ("[2.5, -1]", ""), ("[1, 1, 2]", "")],
)
def test_a_value_may_be_wrong_in_the_other_direction(values, direction):
    found = cases({"a.json": values.encode()})
    assert [name for name in found if " too " in name] == [f"the value too {direction}"] * bool(
        direction
    )


HALF = "numbers off by half of what the instructions allow"


@pytest.mark.parametrize(
    ("instruction", "right", "moved"),
    [
        ("Both must be within 0.01.", {"n": 3, "x": 10.25}, {"n": 3, "x": 10.245}),
        ("Both must be within 0.01. Use two decimals.", {"n": 3, "x": 10.25}, None),
        ("Both must be within 0.05. Use two decimals.", {"n": 3, "x": 10.25}, {"n": 3, "x": 10.23}),
        ("`n` must match exactly, `x` must be within 2.", {"n": 3, "x": 10}, {"n": 3, "x": 9}),
        ("`x` must be within 10% of the right value.", {"n": 60, "x": -50}, {"n": 60, "x": -48}),
        (
            "`x` must be within 1%. Report it for n = 40.",
            {"n": 40, "x": "49.60"},
            {"n": 40, "x": "49.3532339"},
        ),
        (
            "Both must be within 1%. The limit is 0.5.",
            {"limit": 0.5, "x": 4.0},
            {"limit": 0.5, "x": 3.98009951},
        ),
        ("Your script must finish within 5 minutes.", {"n": 3, "x": 10.25}, None),
        ("The first is exact, the second within 1%.", {"n": 3, "x": 10.25}, None),
        ("Both must be within 0.01.", {"n": 3, "x": float("nan")}, None),
    ],
)
def test_an_error_that_the_instructions_allow_is_no_mistake(instruction, right, moved):
    case = cases({"a.json": json.dumps(right).encode()}, instruction).get(HALF)
    assert (case and json.loads(case.files["a.json"])) == moved
    assert case is None or (case.should_pass and not case.minor)


@pytest.mark.parametrize(
    ("values", "moved"),
    [
        ([0.5, 0.3, 0.2], [0.49, 0.302, 0.208]),  # closer together, and with the same sum
        ([0.985, 0.99, 0.97], [0.975, 0.98, 0.96]),  # no share above 1
        ([0.002, 0.001, 0.0], [0.012, 0.011, 0.01]),  # and none below 0
        ([-0.002, -0.001], [-0.012, -0.011]),
        ([0.0, 0.0], [0.01, 0.01]),
        ([None, "yes", 1.5], [None, "yes", 1.49]),
        ([1, 1.001], [0.99, 0.991]),
    ],
)
def test_an_error_breaks_no_rule_about_a_column(values, moved):
    instruction = "All numbers must be within 0.02 of the right value."
    answer = {"a.json": json.dumps({"share": values}).encode()}
    case = cases(answer, instruction)[HALF]
    assert json.loads(case.files["a.json"]) == {"share": moved} and not case.minor
    assert cases(answer, f"{instruction} The shares must add up to 1.")[HALF].minor


def test_an_error_in_percent_breaks_no_rule_about_a_column():
    case = cases({"a.json": b"[0.2, 0.7, 1.0]"}, "All numbers must be within 4%.")[HALF]
    assert json.loads(case.files["a.json"]) == [0.196078432, 0.68627451, 0.98039216]


def test_the_names_of_the_rows_do_not_move():
    table = b"quantile,depth\n0.1,3.25\n0.9,8.5\n"
    found = cases({"a.csv": table}, "All numbers must be within 10%.")
    assert found[HALF].files["a.csv"] == b"quantile,depth\n0.1,3.0952381\n0.9,8.0952381\n"
    records = b'{"rows": [{"q": 0.12345678901, "x": 0.12345678901}, {"q": 0.5, "x": 0.5}]}'
    (first, _) = json.loads(cases({"a.json": records})[LAST_DIGITS].files["a.json"])["rows"]
    assert first["q"] == 0.12345678901 != first["x"]


def test_a_value_may_be_off_by_more_than_the_instructions_allow():
    found = cases({"a.csv": TABLE}, "`rate` must be within 1%, and `days` within 10.")
    name = "rate off by ten times what the instructions allow, the rest right"
    assert found[name].files["a.csv"] == b"shop,rate,days\na,0.6580,120\nb,0.4185,80\n"
    assert not found[name].minor and found[name].field == "rate"
    # A mistake of 100 days is no smaller than the one that is tried anyway.
    assert "days off by ten times what the instructions allow, the rest right" not in found
    vague = cases({"a.csv": TABLE}, "Come within 1% for `rate`.")
    assert not any("ten times" in name for name in vague)


LAST_DIGITS = "numbers off by a trillionth"


@pytest.mark.parametrize(
    ("answer", "is_moved"),
    [
        (b'{"x": 0.30000000000000004}', True),
        (b'{"x": 58.2849, "version": "3.10", "n": 12345678901234}', False),
        (b"[]", False),
    ],
)
def test_only_the_last_digits_of_a_long_number_may_change(answer, is_moved):
    assert (LAST_DIGITS in cases({"a.json": answer})) is is_moved


def test_a_number_from_the_input_stays_as_it_is():
    answer = {"a.json": b'{"time": 1735.4821936502, "x": 0.30000000000000004}'}
    case = cases(answer, copied=["1735.4821936502"])[LAST_DIGITS]
    changed = json.loads(case.files["a.json"])
    assert changed["time"] == 1735.4821936502
    assert changed["x"] != 0.30000000000000004 == pytest.approx(changed["x"], rel=2e-12)


@pytest.mark.parametrize("instruction", ["Round to 12 decimals.", "`x` must match exactly."])
def test_the_last_digits_may_matter(instruction):
    assert cases({"a.json": b'{"x": 0.30000000000000004}'}, instruction)[LAST_DIGITS].minor


@pytest.mark.parametrize(
    ("instruction", "answer", "turned"),
    [
        ("List the towns.", ["Oslo", "Rome"], ["Rome", "Oslo"]),
        (
            "List the towns.",
            [{"town": "Oslo"}, {"town": "Rome"}],
            [{"town": "Rome"}, {"town": "Oslo"}],
        ),
        (
            "List the towns.",
            {"towns": ["Oslo", "Rome"], "sizes": [1, 2, 3]},
            {"towns": ["Rome", "Oslo"], "sizes": [1, 2, 3]},
        ),
        ("List the towns.", {"towns": ["Oslo", "Rome"], "rain": {"mm": [763, 800]}}, None),
        ("Say if Oslo and Rome are ports.", [{"town": "Oslo"}, {"town": "Rome"}], None),
        ("List the towns from north to south, largest first.", ["Oslo", "Rome"], None),
        ("Give the position.", [59.9, 10.7], None),
        ("Say if each day was dry.", ["yes", "no", "no"], None),
    ],
)
def test_lists_are_reversed_only_if_the_order_is_free(instruction, answer, turned):
    found = cases({"a.json": json.dumps(answer).encode()}, instruction)
    case = found.get("JSON lists in reverse order")
    assert (case and json.loads(case.files["a.json"])) == turned
    assert case is None or not case.minor


def test_an_order_that_the_instructions_ask_for_is_turned_around():
    case = cases({"a.json": b"[9, 8, 8]"}, "Largest first.")["JSON lists in the opposite order"]
    assert json.loads(case.files["a.json"]) == [8, 8, 9] and case.minor and not case.should_pass


def test_a_list_may_have_an_order_of_its_own():
    found = cases({"a.json": b'["Oslo", "Rome"]'}, "Give the shortest path between the towns.")
    assert found["JSON lists in reverse order"].minor


@pytest.mark.parametrize(
    ("instruction", "name"),
    [
        ("One row per shop, largest rate first.", "rows in the opposite order"),
        ("Write a row for a and one for b.", None),  # they may be listed in any order
        ("One row per shop.", "rows in reverse order"),
    ],
)
def test_an_order_that_the_instructions_ask_for(instruction, name):
    found = cases({"a.csv": TABLE}, instruction)
    assert [other for other in found if other.startswith("rows in")] == [name] * bool(name)
    assert name != "rows in the opposite order" or found[name].minor


@pytest.mark.parametrize(
    ("instruction", "is_wrong"),
    [("Write the file.", True), ("`rate` must be within 0.5, `days` within 50.", False)],
)
def test_values_that_are_close_enough_may_change_places(instruction, is_wrong):
    assert ("right values in the wrong rows" in cases({"a.csv": TABLE}, instruction)) is is_wrong


def test_one_wrong_row_may_be_fine_when_only_a_score_counts():
    found = cases({"a.csv": TABLE}, "The mean error of `rate` must be below 5%.")
    assert found["last row wrong, the rest right"].minor and found["last row missing"].minor
    assert not found["rate always the same, the rest right"].minor
    assert not cases({"a.csv": TABLE})["last row wrong, the rest right"].minor


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ([0, 0, 1, 1, 1], 0),
        (["B", "T", "T", "NK"], "NK"),
        ([True, False, True], False),
        ([4.0, 5.0, 10.0], 6.0),
        ([125.0, 139.5, 130.0, ""], 74.2),
    ],
)
def test_a_score_may_not_notice_that_all_values_moved_alike(right, wrong):
    column = Column(right)
    assert column.flat(column.step) == pytest.approx([wrong] * len(right))
    assert "the value wrong" not in cases({"a.json": json.dumps(right).encode()}, SCORE)


def test_a_score_for_an_object_with_one_key_per_item():
    labels = {f"x{number}": "cat" if number % 3 else "dog" for number in range(14)}
    files = {"a.json": json.dumps(labels).encode()}
    found = cases(files, SCORE)
    assert "x0 wrong, the rest right" not in found and not untried_fields(files, SCORE)
    changed = json.loads(found["the value always the same"].files["a.json"])
    assert changed == dict.fromkeys(labels, "dog")


def test_a_wide_report_next_to_a_score():
    report = json.dumps({f"x{number}": number for number in range(14)}).encode()
    text = f"{SCORE} Report {', '.join(f'`x{number}`' for number in range(14))}."
    assert "x11 wrong, the rest right" in cases({"a.json": report}, text)
    assert untried_fields({"a.json": report}, text) == ["x12", "x13"]


def test_a_score_for_rows_that_have_no_field_in_common():
    rows = [{f"x{number + 7 * half}": number for number in range(7)} for half in (0, 1)]
    assert "last row wrong, the rest right" in cases({"a.json": json.dumps(rows).encode()}, SCORE)


def test_a_word_has_no_tolerance():
    found = cases({"a.csv": TABLE}, "All must be within 90 of the right value.")
    assert found["days wrong, the rest right"].minor
    assert not found["shop wrong, the rest right"].minor


def test_files_can_be_damaged_together():
    files = {f"/app/{name}": b'{"x": 5}' for name in ("a.json", "b.json", "c.json")}
    files["/app/plot.png"] = b"\x89PNG\0"
    found = {case.name: case for case in derive_together(files, list(files)[:3], "")}
    assert found["a.json, b.json and 1 more: x wrong"].files == files | {
        f"/app/{name}": b'{\n  "x": 2\n}\n' for name in ("a.json", "b.json", "c.json")
    }
    (both,) = derive_together(files, ["/app/a.json", "/app/plot.png"], "")
    assert both.name == "a.json, plot.png: an empty file"


def test_a_file_that_nobody_names_is_only_needed_with_the_others():
    files = {"/app/plots/a.png": b"\x89PNG\0", "/app/plots/b.png": b"\x89PNG\1"}
    assert cases(files)["a.png: missing"].minor
    assert not cases(files, named=["/app/plots/a.png"])["a.png: missing"].minor


def test_a_change_that_changes_nothing_is_left_out():
    found = cases({"a.json": b'[{"version": "3.10"}, {}]'})
    assert "last row missing" in found and "version wrong" in found
    assert "last row wrong, the rest right" not in found and "numbers like 1.5E-1" not in found


def test_a_number_that_is_not_finite_becomes_one_that_is():
    wrong = cases({"a.json": b'{"p": NaN, "n": 3}'})["p wrong, the rest right"].files["a.json"]
    assert json.loads(wrong) == {"p": 0.4, "n": 3}


def test_a_note_quotes_the_sentence_that_asks_for_a_score():
    asked = f"Write one row per shop. {SCORE} Do not use the network."
    case = cases({"a.csv": TABLE}, asked)["last row wrong, the rest right"]
    assert case.minor and case.lesson.endswith(f'the instructions ask for a score: "{SCORE}"')


def test_rows_with_lists():
    rows = [{"route": ["Oslo", "Rome"], "days": 3}, {"route": ["Rome", "Bern"], "days": 5}]
    found = cases({"a.json": json.dumps(rows).encode()})
    (*_, extra) = json.loads(found["one row too many"].files["a.json"])
    assert extra == {"route": ["Rome-2", "Bern-2"], "days": 5}


def test_the_largest_float_may_stand_for_a_missing_value():
    values = f"[3, {sys.float_info.max}, 2.5]".encode()
    wrong = cases({"a.json": values}, "Come within a factor of 10.")["the value very wrong"]
    assert json.loads(wrong.files["a.json"]) == [274, 270, 2.5]


@pytest.mark.parametrize(
    ("path", "content", "name", "changed"),
    [
        ("a.txt", b"Homer\n", "the value wrong", b"wrong\n"),
        ("a.json", b'{"open": true}', "open wrong", b'{\n  "open": false\n}\n'),
        ("a.json", b"4180", "the value wrong", b"2507\n"),
    ],
)
def test_an_answer_with_a_single_value(path, content, name, changed):
    assert cases({path: content})[name].files[path] == changed


def test_json_objects():
    found = cases({"/app/r.json": OBJECT})
    values = {name: case.files["/app/r.json"] for name, case in found.items()}
    assert json.loads(values["n wrong, the rest right"]) == json.loads(OBJECT) | {"n": 2507}
    assert json.loads(values["note wrong, the rest right"])["note"] == "wrong"
    assert values["an empty JSON object"] == b"{}\n"
    assert b"NaN" in values["every number set to NaN"]
    for name in ("JSON on one line", "JSON keys in another order", "numbers like 1.5E-1"):
        assert found[name].should_pass and json.loads(values[name]) == json.loads(OBJECT)


def test_any_name_may_be_missing_but_the_one_of_a_row():
    rows = [{"town": "Oslo", "rain": {"mm": 763}}, {"town": "Rome", "rain": {"mm": 800}}]
    found = cases({"a.json": json.dumps({"towns": rows, "mean": {"mm": 781.5}}).encode()})
    missing = {name.partition(" missing")[0] for name in found if name.endswith("the rest right")}
    names = {"towns", "towns.rain", "towns.rain.mm", "mean", "mean.mm"}
    assert {name for name in missing if " " not in name} == names
    case = found["towns.rain.mm missing, the rest right"]
    assert case.field == "towns.rain.mm" and case.small and not case.should_pass
    assert json.loads(case.files["a.json"])["towns"] == [
        {"town": "Oslo", "rain": {}},
        {"town": "Rome", "rain": {}},
    ]


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("a.json", b'{"n": 3, "errors": [], "notes": {"late": []}, "first": null, "why": ""}'),
        ("a.csv", b"shop,n,why\na,120,\nb,80,\n"),
        ("a.csv", b"n,why\n"),
    ],
)
def test_a_name_without_any_value_may_be_missing(path, content):
    missing = [name for name in cases({path: content}) if name.endswith("missing, the rest right")]
    assert missing in ([], ["n missing, the rest right"])


@pytest.mark.parametrize(
    ("instruction", "minor"),
    [
        ("- `n`: how many\n- `note` (optional): a remark", True),
        ("Write `n` and `note`. Omit `note` when all is well.", True),
        ("Write `n` and `note`. The names of the shops are optional.", False),
    ],
)
def test_a_key_may_be_optional(instruction, minor):
    found = cases({"a.json": b'{"n": 3, "note": "late"}'}, instruction)
    assert found["note missing, the rest right"].minor is minor
    assert not found["n missing, the rest right"].minor


def test_a_missing_column():
    found = cases({"a.csv": TABLE}, SCORE)
    assert found["rate missing, the rest right"].files["a.csv"] == b"shop,days\na,120\nb,80\n"
    assert found["rate missing, the rest right"].minor
    assert not [name for name in cases({"a.csv": b"x\n1\n2\n"}) if name.startswith("x missing")]


def test_a_list_of_names_with_one_too_few_or_too_many():
    answer = {"a.json": b'{"ports": {"north": ["Oslo", "Bergen"]}, "sizes": ["3", "5"]}'}
    found = cases(answer)
    names = {
        name: json.loads(case.files["a.json"])["ports"]["north"]
        for name, case in found.items()
        if name.startswith("one name")
    }
    assert names == {
        "one name missing in ports.north": ["Oslo"],
        "one name too many in ports.north": ["Oslo", "Bergen", "Bergen-2"],
    }
    assert not found["one name missing in ports.north"].minor
    assert cases(answer, SCORE)["one name missing in ports.north"].minor


def test_a_zero_that_the_instructions_allow_is_only_a_note():
    answer = {"a.json": b'{"x": 0.004, "y": 0.02}'}
    assert not cases(answer, "All numbers must be within 0.01.")["every number set to 0"].minor
    assert cases(answer, "All numbers must be within 0.05.")["every number set to 0"].minor


def test_a_table_inside_json():
    records = json.dumps({"rows": [{"id": 1, "x": 25}, {"id": 2, "x": 50}]}).encode()
    found = cases({"r.json": records})
    twice = json.loads(found["first row twice, wrong and then right"].files["r.json"])
    assert twice["rows"] == [{"id": 1, "x": 4}, {"id": 1, "x": 25}, {"id": 2, "x": 50}]


def test_files_with_the_same_name_are_told_apart():
    files = {"/app/north/r.json": OBJECT, "/app/south/r.json": OBJECT}
    assert "/app/north/r.json: an empty file" in cases(files)
    assert differences(files, {}) == [
        "/app/north/r.json is missing",
        "/app/south/r.json is missing",
    ]


def test_several_files_change_one_at_a_time():
    found = cases({"/app/a.csv": TABLE, "/app/plot.png": b"\x89PNG\0"})
    assert found["a.csv: an empty file"].files == {"/app/a.csv": b"", "/app/plot.png": b"\x89PNG\0"}
    assert found["plot.png: an empty file"].files["/app/a.csv"] == TABLE
    assert found["a.csv: missing"].files == {"/app/plot.png": b"\x89PNG\0"}


def test_a_wide_answer_is_only_damaged_in_its_first_fields():
    wide = json.dumps({f"x{number}": number for number in range(14)}).encode()
    assert "x11 wrong, the rest right" in cases({"r.json": wide})
    assert "x12 wrong, the rest right" not in cases({"r.json": wide})
    assert untried_fields({"r.json": wide}) == ["x12", "x13"]


def test_only_the_first_files_are_damaged():
    found = cases({f"/app/{number:02}.txt": b"Homer\n" for number in range(14)})
    assert "11.txt: the value wrong" in found and "12.txt: the value wrong" not in found


def test_differences_ignore_the_way_a_number_is_written():
    other = TABLE.replace(b"0.7312", b"0.73120").replace(b"0.4185", b"0.9")
    assert differences({"a.csv": TABLE}, {"a.csv": other}) == ["rate: 0.9 instead of 0.4185"]
    assert differences({"a.csv": TABLE}, {}) == ["a.csv is missing"]


def test_a_missing_value_does_not_differ_from_itself():
    before, after = b'{"p": NaN, "n": 3}', b'{"p": NaN, "n": 4}'
    assert differences({"a.json": before}, {"a.json": after}) == ["n: 4 instead of 3"]


def test_zero_is_zero_in_any_form():
    before, after = b"n,x\n0,0.0\n1,1.50\n", b"n,x\n0.0,0\n1.0,1.5\n"
    assert not differences({"a.csv": before}, {"a.csv": after})
    assert right_part({"a.csv": before}, {"a.csv": after}) == 1


@pytest.mark.parametrize(
    ("leaf", "number"),
    [
        ("12", 12),
        (" 1.5e-3 ", 0.0015),
        (True, None),
        ("007", None),
        ("e5", None),
        ("", None),
        ("9" * 5000, None),
        (10**400, None),
    ],
)
def test_as_number(leaf, number):
    assert as_number(leaf) == number
