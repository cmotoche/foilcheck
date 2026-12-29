"""Reading instructions, Dockerfiles and the code of graders."""

from __future__ import annotations

import pytest

from foilcheck import tolerances
from foilcheck.image import base_image
from foilcheck.wording import (
    describes,
    gives_name,
    mentions,
    mentions_file,
    mentions_folder,
    paths,
    paths_in_code,
    wants_a_score,
    wants_an_order,
)


def test_paths():
    text = "Read `/app/data/a.csv`. Write to /app/out/b.json, not to and/or https://x.org/y."
    assert paths(text) == ["/app/data/a.csv", "/app/out/b.json"]


@pytest.mark.parametrize(
    "code",
    [
        'OUT = "/app/out.json"  # the submission',
        'Path("/app") / "out.json"',
        'os.path.join("/app/", "out.json")',
        'APP = Path("/app")\nOUT = APP / "out.json"',
        'APP: Path = Path("/app")\nOUT = APP / "out.json"',
        'APP = "/app"\nopen(os.path.join(APP, "out.json"))',
        'APP = "/app/"\nopen(f"{APP}/out.json")',
        'APP=/app\ncat "$APP/out.json"',
        'APP="/app"\ncat ${APP}/out.json',
        'APP = "/app"\nopen(Path(APP) / "out.json")',
        'APP: Final[Path] = Path("/app")\nAPP.joinpath("out.json")',
        'APP = Path(os.environ.get("APP_DIR", "/app"))\nOUT = APP / "out.json"',
    ],
)
def test_paths_in_code(code):
    assert "/app/out.json" in paths_in_code(code)


@pytest.mark.parametrize("code", ['# not "/app/out.json"', 'ratio = total / "out.json"'])
def test_no_paths_in_code(code):
    assert paths_in_code(code) == []


def test_the_mode_of_an_open_file_is_no_part_of_its_path():
    assert paths_in_code('open("/app/out.json", "r")') == ["/app/out.json"]


@pytest.mark.parametrize(
    ("text", "mentioned"),
    [
        ("Write /app/out/result.json.", True),
        ("Write out/result.json, or ./out/result.json.", True),
        ("Write result.json there", True),
        ("Write /app/out/*.json", True),
        ("Write out/<name>.json", True),
        ("Write out/{name}.csv", False),
        ("Write **sult.json**", False),
        ("Write your files to /app/out/", False),
        ("Write /srv/out/result.json", False),
        ("Write /app/out/result.jsonl", False),
        ("Write my_result.json", False),
    ],
)
def test_mentions_file(text, mentioned):
    assert mentions_file(text, "/app/out/result.json") is mentioned


@pytest.mark.parametrize(
    "text",
    [
        "/app/logs/*.log",
        "logs/YYYY-MM-DD_<service>.log",
        "one file for each day and service, {day}_{service}.log",
        "`2025-07-01_*.log`",
    ],
)
def test_mentions_file_with_a_pattern(text):
    assert mentions_file(text, "/app/logs/2025-07-01_api.log")
    assert not mentions_file(text, "/app/logs/notes.txt")
    assert not mentions_file("Read logs/SSN.log", "/app/logs/2025-07-01_api.log")


@pytest.mark.parametrize(
    ("path", "mentioned"),
    [
        ("/app/runs/a.csv", True),
        ("/app/total.csv", False),  # the text calls it totals.csv
        ("/srv/backup/final.csv", False),
    ],
)
def test_a_pattern_is_about_the_folders_of_the_text(path, mentioned):
    text = "Read `/app/runs/`, with one `<run>.csv` for each run. Write `/app/totals.csv`."
    assert mentions_file(text, path) is mentioned


@pytest.mark.parametrize(
    ("text", "path", "mentioned"),
    [
        ("Read `data/`, one `<day>.csv` for each day.", "/app/data/monday.csv", True),
        ("Read `data/`, one `<day>.csv` for each day.", "/srv/old/monday.csv", False),
        ("Read `data/days.txt` and one `<day>.csv` for each day.", "/srv/old/monday.csv", False),
        ("Read /app/data. Write one `<day>.csv` in the current directory.", "/work/a.csv", True),
        ("Read /app/data. Write one `<day>.csv` in the current directory.", "/app/a.csv", False),
        ("Write one `<day>.csv` for each day.", "/work/out/monday.csv", True),
        ("Write one `<day>.csv` for each day.", "/srv/old/monday.csv", False),
        ("Read `**/*.csv` in `/app/data`.", "/app/data/may/monday.csv", True),
        ("Read `/app/data/**/*.csv`.", "/app/data/may/monday.csv", True),
        ("Read `/app/data/**/*.csv`.", "/app/data/monday.csv", True),
        ("Read `/app/data/**/*.csv`.", "/app/old/monday.csv", False),
        ("Write **`<day>.csv`** to /app/out.", "/app/out/monday.csv", True),
    ],
)
def test_where_a_pattern_applies(text, path, mentioned):
    assert mentions_file(text, path, start="/work") is mentioned


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Write /app/out/part_1.json to /app/out/part_4.json", [1, 2, 3, 4]),
        ("For each k, write out/part_k.json", [0, 1, 2, 3, 4, 5]),
        ("For each k, write /srv/app/out/part_k.json", []),
        ("Write /app/out/part_3.json", [3]),
        ("Write /srv/part_1.json to /srv/part_4.json", []),
    ],
)
def test_mentions_a_series_of_files(text, numbers):
    named = [n for n in range(6) if mentions_file(text, f"/app/out/part_{n}.json")]
    assert named == numbers


@pytest.mark.parametrize(
    ("text", "path", "mentioned"),
    [
        ("Write your files to /app/out/", "/app/out/result.json", True),
        ("Write your files to /app/out/", "/app/out/june/result.json", True),
        ("Everything is in /app", "/app/result.json", True),
        ("Everything is in /app", "/app/out/result.json", False),
        ("Write your files to `out/`.", "/app/out/result.json", True),
        ("Write your files to the folder `out`.", "/app/out/result.json", True),
        ("Write your files to the `out` directory.", "/app/out/june/result.json", True),
        ("Write `out/result.json`.", "/app/out/other.json", False),
        ("Work out the result.", "/app/out/result.json", False),
        ("Write your files to `out/`.", "/app/about/result.json", False),
    ],
)
def test_mentions_folder(text, path, mentioned):
    assert mentions_folder(text, path) is mentioned


def test_mentions_whole_words_only():
    assert mentions("columns `rate`, `tax_rate`", "rate")
    assert not mentions("a column `tax_rate`", "rate")


@pytest.mark.parametrize(
    ("text", "given"),
    [
        ("Report how many hours people worked.", False),
        ("The crews' hours differ. Add days, hours, and minutes.", False),
        ("Write `hours`.", True),
        ('Write {"hours": 3}', True),
        ("hours: the total", True),
        ("- hours (number), the total", True),
        ("Start with shift,hours.", True),
        ("| shift | hours |", True),
        ("```\nshift hours\n```", True),
        ("Write the columns shift and hours.", True),
        ("Read `/app/hours.csv` and `hours.csv`.", False),
        ("Add an hours column.", True),
    ],
)
def test_gives_name(text, given):
    assert gives_name(text, "hours") is given


def test_a_name_that_is_no_word_only_has_to_be_there():
    assert gives_name("Report totalHours and n_shifts.", "totalHours")
    assert gives_name("Report totalHours and n_shifts.", "n_shifts")


@pytest.mark.parametrize(
    ("text", "told", "untold"),
    [
        ("Use one key per month, as `YYYY-MM`.", ["2025-01"], ["2025-1", "north", "2025-01-01"]),
        ("Write the columns `day_<n>`.", ["day_3"], ["day_", "night_3"]),
        ("Write a column `{town}_mean` for each town.", ["oslo_mean"], ["oslo", "mean"]),
        ("Write `part_k` for each k.", ["part_3"], ["part_x"]),
        ("Write `shop` and `q1` to `q4`.", ["q2", "q3"], ["q0", "q5"]),
        ("Write `day_1`, `day_2`, ..., `day_7`.", ["day_5"], ["day_8"]),
        ("Write one column per year from 2010 to 2020.", ["2015"], ["2009", "2021"]),
        ("Give a SUMMARY of `<name>`.", [], ["a12", "SU12ARY", "oslo"]),
    ],
)
def test_a_name_may_be_described_by_its_form(text, told, untold):
    assert [name for name in told + untold if describes(text, name)] == told


HEREDOC = """\
FROM python:3.12-slim
RUN python - <<'EOF'
from calendar import month_name
EOF
"""


@pytest.mark.parametrize(
    ("dockerfile", "base"),
    [
        ("FROM python:3.12-slim\nRUN x", "python:3.12-slim"),
        ("ARG TAG=24.04\nFROM --platform=linux/amd64 ubuntu:${TAG}", "ubuntu:24.04"),
        ("FROM golang:1 AS build\nFROM debian:12\nCOPY --from=build /a /b", "debian:12"),
        ("FROM debian:12 AS base\nFROM base", "debian:12"),
        ("FROM scratch", None),
        ("ARG IMAGE\nFROM $IMAGE", None),
        (HEREDOC, "python:3.12-slim"),
        ("FROM debian:12\nRUN python -c '\\\nfrom math import pi'", "debian:12"),
    ],
)
def test_base_image(dockerfile, base):
    assert base_image(dockerfile) == base


@pytest.mark.parametrize(
    ("code", "found"),
    [
        ("assert abs(x - 5.5) <= 0.01 * 5.5", [(0.01, None), (5.5, None)]),
        ("RIGHT = 5.5\nassert abs(x - RIGHT) <= 0.01 * RIGHT", [(0.01, None)]),
        ("GAP = 0.3\nassert abs(x - y) < GAP", [(0.3, None)]),
        ("assert 0.09 > abs(x - y) / y", [(0.09, True)]),
        ("assert abs((x - y) / y) < 0.09", [(0.09, True)]),
        ("assert 100 * abs(x - y) / y < 5", [(5, None)]),
        ("if not rel_err > 0.12: ok()", [(0.12, True)]),
        ("TOLERANCE = {'b': {'rel': 0.01}, 'c': {'abs': 0.5}}", [(0.01, True), (0.5, False)]),
        ("rules = {'tolerance': 0.07, 'name': 3}", [(0.07, None)]),
        ("def close(a, b, tol=0.004, *, margin=0.6): ...", [(0.004, None), (0.6, None)]),
        ("assert x == pytest.approx(4, rel=0.05)", [(0.05, True)]),
        ("assert np.allclose(a, b, rtol=0.08, atol=1e-9)", [(0.08, True)]),
        ("TOL = 0.02\nassert math.isclose(a, b, abs_tol=TOL)", [(0.02, False)]),
        ("TOL = 0.02\nassert math.isclose(a, b, rel_tol=TOL, abs_tol=TOL)", [(0.02, None)]),
        ("REL_TOL = 0.03\nassert abs(a - b) <= REL_TOL * b", [(0.03, True)]),
        ("TOL = 0.01\nTOL = TOL * 2", [(0.01, None), (2, None)]),
        (f"assert abs(x - y) < {'9' * 400}", []),
        ("assert len(rows) >= 10 and abs(x) == 13", []),
        ("this is not Python", []),
        ("x = 1\0", []),
    ],
)
def test_applied_tolerances(tmp_path, code, found):
    file = tmp_path / "grader.py"
    file.write_text(code)
    assert [(value, relative) for _, value, relative in tolerances.applied(file)] == found


@pytest.mark.parametrize(
    ("text", "value", "relative", "is_told"),
    [
        ("within 1%", 0.01, True, True),
        ("within 0.5 per cent", 0.005, True, True),
        ("within 0.01", 0.01, True, False),
        ("a relative error of 0.01", 0.01, True, True),
        ("within 0.01 or 1e-3", 0.001, False, True),
        ("within 1%", 0.01, False, False),
        ("within 1%", 1, False, False),
        ("within 1%", 0.01, None, True),
        ("within 5%", 5, None, True),
        ("within 0.01", 0.01, None, True),
        ("within 0.01", 0.1, None, False),
    ],
)
def test_a_tolerance_that_a_text_gives(text, value, relative, is_told):
    assert tolerances.Tolerance(1, value, relative).is_in(text) is is_told


@pytest.mark.parametrize(
    ("text", "n", "depth"),
    [
        ("Both must be within 1% of the right value.", (0, 0.01), (0, 0.01)),
        ("`n` must match exactly, `depth` must be within 5.", (0, 0), (5, 0)),
        ("Come within 5 for `depth`, and match `n` exactly.", (0, 0), (5, 0)),
        ("Come within 5 for `depth`, and exactly for `n`.", (0, 0), (5, 0)),
        ("`n` must be within 2 and `depth` within 0.5 of the right one.", (2, 0), (0.5, 0)),
        ("Come within 2 for `n` and within 0.5 for `depth`.", (2, 0), (0.5, 0)),
        ("- `n`: a number\n- `depth`: a number, within 5%\n  or 0.5", (0, 0), (0.5, 0.05)),
        ("`depth` must be within 1% or within 0.5 of the right value.", (0, 0), (0.5, 0.01)),
        ("`depth` must be within 5 m.", (0, 0), (5, 0)),
        ("- `depth` (m): ±5 m", (0, 0), (5, 0)),
        ("- `depth`: within 5 m", (0, 0), (5, 0)),
        ("- `n`: a number.\n- `depth`: a number. It must be within 5 m.", (0, 0), (5, 0)),
        ("Write `n` and `depth`. `n` must be within 2, `depth` within 0.5.", (2, 0), (0.5, 0)),
        ("- `depth`: the mean of the n wells. It must be within 5.", (0, 0), (5, 0)),
        ("The n wells and their depth must be right within 5%.", (0, 0.05), (0, 0.05)),
        ("`depth` may differ by at most 3 m.", (0, 0), (3, 0)),
        ("All must be within 3 m of the right values.", (3, 0), (3, 0)),
        ("The tolerance is a factor of 2.", (0, 1), (0, 1)),
        ("Come within an order of magnitude.", (0, 9), (0, 9)),
        ("Come within a factor of two.", (0, 1), (0, 1)),
        ("The list was thinned by a factor of 4.", (0, 0), (0, 0)),
        ("Stop at a relative tolerance of 10^-8, or 2 x 10^-9.", (0, 0), (0, 0)),
        ("Your script must finish within 90 seconds.", (0, 0), (0, 0)),
        ("`depth` is the mean of all wells within 90 km.", (0, 0), (0, 0)),
        ("Write `n`. To count, a well must be within 90 km of a town.", (0, 0), (0, 0)),
        ("Within 90 km of a town, `n` is the number of wells.", (0, 0), (0, 0)),
        ("The two clocks differ by up to 90 seconds.", (0, 0), (0, 0)),
        ("Match the peaks with a tolerance of 10 ppm.", (0, 0), (0, 0)),
        # Some numbers have to be exact.
        ("- `n` (exact)\n- `depth`\n\nAll must be within 5%.", (0, 0), (0, 0.05)),
        ("`n` must be exact.\n\nAll must be within 5%.", (0, 0), (0, 0.05)),
        ("- `n`: how many wells. It must match exactly.\n- `depth`: within 5%", (0, 0), (0, 0.05)),
        ("All must be within 5%, except `n`, which must match exactly.", (0, 0), (0, 0.05)),
        ("All must be within 5% of the right value, but `n` must be exact.", (0, 0), (0, 0.05)),
        ("`depth` must be within 5% of the exact value.", (0, 0), (0, 0.05)),
        # Two margins for the same number.
        ("`depth` must be within 1% or 0.5, whichever is larger.", (0, 0), (0.5, 0.01)),
        ("`depth` must be within 0.5 (absolute) or 1% (relative).", (0, 0), (0.5, 0.01)),
        (
            "`depth` needs an absolute tolerance of 0.5 or a relative tolerance of 0.01.",
            (0, 0),
            (0.5, 0.01),
        ),
        ("`depth` must be within 1% of the right value, with 2 decimals.", (0, 0), (0, 0.01)),
    ],
)
def test_allowed_errors(text, n, depth):
    assert tolerances.allowed(text, ["n", "well.depth"]) == {"n": n, "well.depth": depth}


@pytest.mark.parametrize(
    ("text", "is_sure"),
    [
        ("Both must be within 1% of the right value.", True),
        ("`n` must be within 2 and `depth` within 0.5 of the right one.", True),
        ("- `depth` (m): the depth of the well. It must be within 0.01 of the right value.", True),
        ("Each number may differ by at most 0.001 from the reference.", True),
        ("Your answers must be within a factor of two of the right ones.", True),
        ("`depth` must have a relative tolerance of 0.01.", True),
        ("All must be within 3 m of the right values.", True),
        ("`depth` must be within 5 m.", False),  # it may be a number of kilometers
        ("The first must match exactly and the second must be within 1%.", False),
        ("Come within 1% for `depth`.", False),
        ("For each `n`, `depth` must sum to 1 within 0.01.", False),
        ("If they are within 0.01, keep the first.", False),
        ("Fit until the change is below a relative tolerance of 0.01.", False),
        ("`depth` must be within 1% or 0.5 of the right value, whichever is larger.", True),
        ("`depth` must be within 1% or 0.5 of the right value, whichever is smaller.", False),
        ("All must be within 1% of the right value, except for the number of wells.", False),
        ("All must be within 1% of the right value; counts must be exact.", False),
        ("`depth` must be within 2 of the right one.\n\n`depth` must be within 1%.", False),
    ],
)
def test_errors_that_are_allowed_beyond_doubt(text, is_sure):
    guessed, sure = (tolerances.allowed(text, ["n", "well.depth"], sure) for sure in (False, True))
    assert guessed != {"n": (0, 0), "well.depth": (0, 0)}
    assert sure == (guessed if is_sure else {"n": (0, 0), "well.depth": (0, 0)})


def test_an_error_of_its_own_counts_more_than_a_general_one():
    text = "All must be within 5% of the right value.\n\n`depth` must be within 2 of the right one."
    allowed = tolerances.allowed(text, ["n", "depth"], sure=True)
    assert allowed == {"n": (0, 0.05), "depth": (2, 0)}


@pytest.mark.parametrize(
    ("text", "depth"),
    [
        ("`depth` must have a relative tolerance of 0.01.", (0, 0.01)),
        ("`depth` must be within 0.01 (relative).", (0, 0.01)),
        ("`depth` must be within 0.01, absolute or relative.", (0.01, 0.01)),
        ("The relative humidity `depth` must be within 2.", (2, 0)),
        ("`depth` must be accurate to within 3 decimal places.", (0, 0)),
        ("`depth` must be within 2 standard deviations of the mean.", (0, 0)),
        ("`depth` must be within 5-10 of the right value.", (0, 0)),
        ("`depth` must be within 5 percentage points.", (5, 0)),
    ],
)
def test_kinds_of_error(text, depth):
    assert tolerances.allowed(text, ["n", "well.depth"])["well.depth"] == depth


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("Your list needs an F1 score of at least 0.7.", True),
        ("The mean absolute error of the forecast must be below 25%.", True),
        ("Reach an accuracy ≥ 0.9.", True),
        ("Your labels must have a macro-F1 of at least `0.80`.", True),
        ("The Spearman correlation with the measurements must exceed 70%.", True),
        ("The RMSE must be at most 1.5 K.", True),
        ("At least 90% of the labels must be right.", True),
        ("The leave-one-out accuracy must be at least 0.8.", True),
        ("Give the values with a precision of at least 4 digits.", False),
        ("Report the mean error and the median.", False),
        ("Take the mean of the shops with more than 3 orders.", False),
        ("Give the accuracy of every shop with at least 50 orders.", False),
        ("Give the mean error of every shop with less than 50 orders.", False),
        ("Leave out the fixes with an accuracy above 50 m.", False),
        ("Keep the shops with an accuracy of at least 0.5.", False),
        ("At least 18 of the 20 labels must be correct.", True),
        ("At most two rows may be wrong.", True),
        ("The labels must be at least 90% correct.", True),
        ("Your mask needs a Dice coefficient of at least 0.85.", True),
        ("The predictions must have an R-squared above 0.9.", True),
        ("The word error rate must be below 10%.", True),
        ("The error must be below 5% on average.", True),
        ("Count the sensors whose mean error is below 2%.", False),
        ("A sensor is reliable if its mean absolute error is below 0.5 degrees.", False),
        ("`good` (true or false): whether its precision is above 0.8.", False),
    ],
)
def test_wants_a_score(text, wanted):
    assert bool(wants_a_score(text)) == wanted


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("Sort the rows by date.", True),
        ("List the shops from the largest to the smallest.", True),
        ("Give the shops by descending share.", True),
        ("Write the newest at the top.", True),
        ("Keep the rows in the order of the input.", True),
        ("Write them in the same sequence as the input.", True),
        ("Give each shop and its rank.", True),
        ("`orders.csv` has one row per order.", False),
        ("Write the order number and the total of each order.", False),
        ("Give the mean amount of an order.", False),
        ("The rows may be in any order.", False),
        ("Fit a second-order reaction.", False),
        ("Come within an order of magnitude.", False),
        ("Read the file in order to find the total.", False),
    ],
)
def test_wants_an_order(text, wanted):
    assert bool(wants_an_order(text)) == wanted
