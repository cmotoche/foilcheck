# The four commands

Every output on this page is real. [`tests/test_docs.py`](../tests/test_docs.py) runs the commands again and compares.

- [`foilcheck new`](#foilcheck-new) writes a complete task from a brief
- [`foilcheck grader`](#foilcheck-grader) checks that right work scores 1 and wrong work scores 0
- [`foilcheck leaks`](#foilcheck-leaks) checks that the agent cannot read the answer
- [`foilcheck spec`](#foilcheck-spec) checks that the grader demands nothing the instructions omit
- [Options and exit codes](#options-and-exit-codes)

## How the checks read a task

A task is a normal [Harbor task folder](https://docs.harborframework.com/tasks/overview) plus two optional folders. Harbor ignores them, and they never reach the agent or the grader.

```
night-shifts/
├── instruction.md
├── task.toml
├── environment/                  what the agent sees
├── solution/                     the reference solution
├── tests/                        the grader
├── foils/same-zone/              a credible wrong method: must score 0
└── alternatives/skipped-hour/    another right method: must score 1
```

The files of a foil or an alternative replace the files with the same names in `solution/`, so a folder with only a `solve.py` is enough.

The checks copy the task to a temporary folder, once per submission, and run many copies in each Harbor job, with its `oracle` agent. The original task is never changed.

The answer is what the reference solution leaves for the grader. A separate grader only receives the `artifacts` in `task.toml` and, for now, the folder `/logs/artifacts/`. A shared grader works in the agent's container and can read anything there, so foilcheck collects the files that the code of the grader names. A file that the instructions do not name and the grader does not miss, such as a log, is no part of the answer. If the instructions name its folder, `grader` mentions it in a note. When the grader only misses some files together, because any four of five are enough for it, all of them stay in the answer.

## `foilcheck new`

Writes a task from a brief: a TOML file with the text of the request, the path and the fields of the output, and how exact each one has to be. It also names the files next to it: the data, the answer, a script that solves the task and at least one that solves it in a wrong way. This is [`examples/briefs/night-shifts/brief.toml`](../examples/briefs/night-shifts/brief.toml), without its comments:

```toml
name = "foilcheck-examples/night-shifts"
description = "Hours worked by the crews of an invented bakery, from its time clock"

data = ["shifts.csv"]

ask = """
`/app/data/shifts.csv` comes from the time clock of a bakery in Chicago and covers four weeks of \
2026, one row per shift. `clock_in` and `clock_out` are the date and the time that the clock on \
the wall showed. When `clock_out` is empty, somebody forgot to clock out.

Leave out the shifts without a `clock_out`. For all the others together, report how many there \
are and how many hours people worked in them.
"""

reference = "utc.py"

answer = "answer.json"

trap = """
The clocks went from 2:00 to 3:00 on 8 March, so the night crew worked an hour less than the \
clock times suggest. Adding the time zone to both times looks like the cure, but Python ignores \
the zone when it subtracts two times that have the same one."""

[foils]
same-zone = "same_zone.py"

[alternatives]
skipped-hour = "skipped_hour.py"

[output]
path = "/app/totals.json"

[output.fields.shifts]
means = "how many shifts have a `clock_out`"
within = "exact"

[output.fields.hours]
means = "the hours worked in those shifts"
within = 0.01
```

```console
$ foilcheck new examples/briefs/night-shifts/brief.toml -o tasks
Created tasks/night-shifts. Next:
  foilcheck grader tasks/night-shifts
  foilcheck leaks tasks/night-shifts
  foilcheck spec tasks/night-shifts
$ cat tasks/night-shifts/instruction.md
`/app/data/shifts.csv` comes from the time clock of a bakery in Chicago and covers four weeks of 2026, one row per shift. `clock_in` and `clock_out` are the date and the time that the clock on the wall showed. When `clock_out` is empty, somebody forgot to clock out.

Leave out the shifts without a `clock_out`. For all the others together, report how many there are and how many hours people worked in them.

Write `/app/totals.json`, a JSON object with these keys:

- `shifts` (integer): how many shifts have a `clock_out`. It must match exactly.
- `hours` (number): the hours worked in those shifts. It must be within 0.01 of the correct value.
$ find tasks/night-shifts -type f | sort
tasks/night-shifts/README.md
tasks/night-shifts/alternatives/skipped-hour/solve.py
tasks/night-shifts/environment/Dockerfile
tasks/night-shifts/environment/data/shifts.csv
tasks/night-shifts/foils/same-zone/solve.py
tasks/night-shifts/instruction.md
tasks/night-shifts/solution/solve.py
tasks/night-shifts/solution/solve.sh
tasks/night-shifts/task.toml
tasks/night-shifts/tests/Dockerfile
tasks/night-shifts/tests/answer.json
tasks/night-shifts/tests/test.sh
tasks/night-shifts/tests/test_outputs.py
```

Apart from the scripts, the output path, the names of the fields and the tolerances are written only once, in the brief. The instructions, `task.toml` and the grader are all made from it, so they cannot disagree.

The brief is checked before anything is written, and every mistake is listed at once:

```console
$ sed -e 's/^.foils/[foil/; s/= 0.01/= "close"/; s/"utc.py"/"utx.py"/' examples/briefs/night-shifts/brief.toml > examples/briefs/night-shifts/draft.toml
$ foilcheck new examples/briefs/night-shifts/draft.toml -o tasks
foilcheck: examples/briefs/night-shifts/draft.toml is not ready:
  - foil is not part of a brief, did you mean foils?
  - reference: there is no file utx.py
  - foils needs at least one credible wrong method
  - output.fields.hours.within must be a percentage such as "1%" or a number
```

| Key | Meaning |
|---|---|
| `name`, `description` | As in `task.toml`. The part of the name after the slash becomes the folder. |
| `data` | Files for the agent. They go to `/app/data/`. |
| `ask` | What to compute. The section about the output is added below it. |
| `reference` | Script that computes the right answer: `.py`, `.sh`, `.R`, `.jl` or `.js`. |
| `answer` | The right answer, in the format of the output. The grader compares with this file and not with the script. |
| `trap` | Optional. What makes the wrong method look right. It goes to the README of the task, not to the agent. |
| `[foils]` | At least one script with a credible wrong method. |
| `[alternatives]` | Optional. Scripts with other right methods. |
| `[output]` | `path` of a `.json` or `.csv` file. A CSV also needs `one_row_per`, the column that names each row. That column has to be `"exact"`. Names that are numbers are compared as numbers, so `3.1` and `3.10` are the same row. |
| `[output.fields.NAME]` | `means` describes the field, and `within` is its tolerance: `"exact"`, a percentage such as `"1%"`, or a number. |
| `[environment]` | Optional. `image` (default `python:3.12-slim`) and pinned pip `packages`. |

[`examples/briefs/parcel-carriers`](../examples/briefs/parcel-carriers/brief.toml) shows a brief for a CSV answer.

## `foilcheck grader`

Grades submissions whose score is known in advance, and reports every surprise.

```console
$ foilcheck grader examples/parcel-carriers
parcel-carriers: 41 submissions graded by Harbor 0.32.0

Right work must score 1
  ok       the reference solution, 3 times
  ok       alternative weighted-orders, 3 times
  ok       Windows line endings
  ok       every value in quotes
  ok       no newline at the end
  ok       a byte-order mark at the start
  ok       a space after each comma
  ok       rows in reverse order
  ok       numbers like 1.5E-1
  ok       numbers off by half of what the instructions allow

Wrong work must score 0
  ok       foil equal-zones (on_time_rate: 0.838914 instead of 0.855996, and 2 more), 3 times
  ok       foil raw-rates (on_time_rate: 0.896875 instead of 0.855996, and 2 more), 3 times
  ok       nothing at all
  ok       an empty file
  ok       the header without any rows
  ok       every number set to 0
  ok       every number set to NaN
  ok       carrier wrong, the rest right
  ok       carrier inside a denial, the rest right
  ok       orders wrong, the rest right
  ok       orders too high, the rest right
  ok       on_time_rate wrong, the rest right
  ok       on_time_rate too high, the rest right
  ok       on_time_rate off by ten times what the instructions allow, the rest right
  ok       orders missing, the rest right
  ok       on_time_rate missing, the rest right
  ok       last row wrong, the rest right
  ok       last row missing
  ok       one row too many
  ok       first row twice, wrong and then right
  ok       first row twice, right and then wrong
  ok       right values in the wrong rows

No problems
```

The submissions come from three places:

- **Whole solutions**: the reference, every foil and every alternative. Each one runs three times, because a verdict that changes is a problem too. The value in brackets shows how a foil's answer differs from the right one.
- **The right answer, rewritten**: with other line endings, quotes or order of keys, with its rows and lists in reverse order, or with long numbers that are off by a trillionth, because two right programs rarely print the same last digits. These must still score 1. Rows and lists are only turned around when the instructions neither ask for an order nor list the same names in the same one. Lists of numbers, labels that repeat and parallel lists stay as they are, because there the place may say what each value is about. So do long numbers that the input already has. If the instructions say something about line endings, quotes, indentation, rounding or steps, a rejected form of that kind is only a note, because they may rule it out. So is a rejected byte-order mark, space after a comma or number like 1.5E-1, because those are unusual.
- **The right answer, damaged**: empty, only the format, zeros, NaN, one field or one row wrong, a column or a key that is missing, a row or a name in a list that is missing or one too many, a row that is there twice, and right values in the wrong rows. These must score 0. A missing key is only a note when the instructions seem to call it optional. If the instructions ask for an order, accepting the opposite one is a note. If there are several files, each one is also left out, which is worth no more than a note for a file that the instructions do not name. When the grader can do without such a file, the same damage is also done to all of them at once. Files that are not JSON, CSV, TSV or one short line of text are only replaced by an empty file. In the others, the first twelve fields and the first three lists of names are damaged one by one.

A wrong value has to look right, or a grader that only checks the format would reject it too. So a number is off by 40% of the largest one in its column, first towards zero where there is room and then away from it, and a word or a label turns into another one from the same column. A text is also tried with *not* in front of it, because a search for the right word accepts that too. When a whole field is wrong, one of its values stays right. The same change in all of them could still be a right answer: groups with other numbers are the same groups. The report has one line about a field that the grader does not check, and not one for each way in which it was wrong.

If the instructions give a margin in a sentence as plain as "`hours` must be within 0.01 of the correct value", two more submissions compare it with that of the grader. An error of half that size must still score 1, and one of ten times that size must score 0. The second one is left out when it is as large as the damage above. As a rule, the small errors keep the numbers of a field in the same order, and those of zero or more do not become negative. They can still change a sum, so when the instructions say what the numbers add up to, a rejection is only a note.

Two things in the instructions can turn a problem into a note:

- **A wide margin.** If they allow an error as large as the damage, accepting it is a note, and a value ten times further off than they allow must be rejected. The margin has to be written as a number, like `within 0.01`, `± 5%` or `within a factor of 2`. It counts for the fields named in front of it, or else for those of the sentence before or those behind it. If there are none, it counts for every field except those that must match exactly. A number with a unit only counts right after the name of a field, as in `depth must be within 5 m`, because most others are about the data.
- **A score for the whole answer**, such as an F1 of at least 0.7 or a mean error below 5%. Then a single row that is wrong, missing or repeated is a note, which quotes the sentence that asks for the score. A field gets one wrong value everywhere, because a score of ranks or groups may not change when all the values move alike. An object with one key per item counts as a single field.

Here the same grader has lost three details that are easy to forget, and one number in its answer is slightly wrong. The first round of the [field notes](field-notes.md) had all four mistakes:

```console
$ cp -r examples/parcel-carriers loose
$ sed -i '/two rows have the same/d; s/, encoding="utf-8-sig"//; s/, skipinitialspace=True//' loose/tests/test_outputs.py
$ sed -i 's/0.886189/0.886198/' loose/tests/answer.csv
$ foilcheck grader loose
loose: 41 submissions graded by Harbor 0.32.0

Right work must score 1
  ok       the reference solution, 3 times
  ok       alternative weighted-orders, 3 times
  ok       Windows line endings
  ok       every value in quotes
  ok       no newline at the end
  note     a byte-order mark at the start: scored 0
           The same answer is rejected. Accept it, or rule it out in the instructions.
           test_rows: KeyError: 'carrier'
           test_column: KeyError: 'carrier'
  note     a space after each comma: scored 0
           The same answer is rejected. Accept it, or rule it out in the instructions.
           test_column: KeyError: 'on_time_rate'
  ok       rows in reverse order
  ok       numbers like 1.5E-1
  ok       numbers off by half of what the instructions allow

Wrong work must score 0
  ok       foil equal-zones (on_time_rate: 0.838914 instead of 0.855996, and 2 more), 3 times
  ok       foil raw-rates (on_time_rate: 0.896875 instead of 0.855996, and 2 more), 3 times
  ok       nothing at all
  ok       an empty file
  ok       the header without any rows
  ok       every number set to 0
  ok       every number set to NaN
  ok       carrier wrong, the rest right
  ok       carrier inside a denial, the rest right
  ok       orders wrong, the rest right
  ok       orders too high, the rest right
  ok       on_time_rate wrong, the rest right
  ok       on_time_rate too high, the rest right
  ok       on_time_rate off by ten times what the instructions allow, the rest right
  ok       orders missing, the rest right
  ok       on_time_rate missing, the rest right
  ok       last row wrong, the rest right
  ok       last row missing
  ok       one row too many
  PROBLEM  first row twice, wrong and then right: scored 1
           The grader accepts two answers for the same row, so a submission can hedge.
  ok       first row twice, right and then wrong
  ok       right values in the wrong rows

The answer stored in the grader
  note     tests/answer.csv has 1 number close to the solution's, not equal
           0.886198 instead of 0.886189
           The tolerance hides the difference.

1 problem, 3 notes
```

The reference solution, both wrong methods and an agent that does nothing still get the right score, so the usual checks would find nothing.

## `foilcheck leaks`

Builds the image of the agent and searches every file that the task adds to its base image, the names of those files, the environment variables, `docker-compose.yaml` and the instructions. It looks for the answer, and for copies of anything in `solution/`, `tests/`, `foils/` or `alternatives/`. A script counts as a copy when it repeats at least 80% of the lines of one of those, short lines and imports aside. If the answer has a table, a list of records or an object with ten entries or more, a file with at least 80% of them counts as a copy too, even when the values are too short to be searched for one by one.

```console
$ foilcheck leaks examples/night-shifts
night-shifts: 1 file added to python:3.12-slim, 2 numbers and no texts to look for

What the agent can read
  ok       no trace of the answer, the solution or the grader

No problems
```

Here somebody left a note next to the data, with rounded numbers:

```console
$ cp -r examples/night-shifts leaky
$ echo "The last draft had 1,235 shifts, and 10126.92 hours in all." > leaky/environment/data/notes.txt
$ foilcheck leaks leaky
leaky: 2 files added to python:3.12-slim, 2 numbers and no texts to look for

What the agent can read
  PROBLEM  /app/data/notes.txt: shifts as 1,235, hours as 10126.92
           The agent can read this, and the instructions never mention it.

1 problem
```

- Numbers are recognised when they are rounded, cut off, written with a unit such as `69.42km2`, an exponent or as a percentage, and decimal numbers also inside pickles, SQLite files and other binary formats. Archives, base64 text, notebooks and the compressed parts of git objects and PDF files are opened.
- Texts are also found in UTF-16 and Latin-1, and as JSON writes them, like `Bogot\u00e1`. The entries of a table are found in upper or lower case.
- A number of a few digits appears by accident in any large table. Each match is weighed against how many similar numbers the file has, and it is a problem only when coincidence is very unlikely.
- Years, numbers with fewer than four significant digits and texts with fewer than eight characters are not searched for one by one. The report lists them.
- The names of the files are only searched for numbers, because an answer may well list some of the files.
- It also lists the texts that the instructions or the input already hold, such as a word from a list of options. Any file may have those for good reasons, so finding one elsewhere is only a note.
- Installed software, such as everything in `/usr`, holds most words and many numbers. There a single word is only a note, and compiled programs are searched for texts but not for raw numbers.
- A file that the instructions name is input. A match there is a note, because finding the value may be the task. They can name it by its path, by the end of its path, by a pattern such as `logs/*.csv`, or as one of a series such as `part_1.csv` to `part_9.csv`. A pattern without a folder, such as `<run>.csv`, only counts in the folders that they name, or below the working directory if they name none. A folder alone is not enough, because a forgotten file can be in it too.
- If the instructions themselves give some of the values, that is a note. If they give all of them, or an example that shows the whole answer, it is a problem. A word may only be one of several options that they list, so words alone never count as given away.

## `foilcheck spec`

Looks at the paths, names, fixed texts and tolerances that nobody gives to the agent, and finds out whether the grader insists on them. It does so by experiment: it takes the right answer, changes only that one thing, and grades it.

The instructions must give the path of every file. Names and texts can also come from the files and environment variables of the container, installed software aside. A name that the instructions only have as a word of a sentence, like the hours in "how many hours people worked", is worth a note.

The instructions can also give a rule instead of a list:

- a form such as `day_<n>` or `YYYY-MM`, or a series such as `q1` to `q4`
- words like *lower case* or *underscores*, which change the letters of a name that the agent can read
- files that are *named after* something in the input

In an object with one key per town or per month, the names are part of the data. They are tried all at once, and it is only a note if the grader insists on them. Of a long answer, `spec` looks up the first 1,000 texts of each field and the first 1,000 of those names.

```console
$ foilcheck spec examples/night-shifts
night-shifts: 3 details in the answer, all given to the agent

What the grader demands, the instructions must say
  ok       file /app/totals.json, name shifts, name hours
  ok       tolerance 0.01 (line 13) in tests/test_outputs.py

No problems
```

Here the file was renamed in the instructions, and nowhere else. The reference solution still scores 1, but an agent that follows the instructions never would:

```console
$ cp -r examples/night-shifts renamed
$ sed -i 's/totals.json/total.json/; s/within 0.01 of/close to/' renamed/instruction.md
$ foilcheck spec renamed
renamed: 3 details in the answer, 1 never given to the agent

What the grader demands, the instructions must say
  ok       name shifts, name hours
  PROBLEM  file /app/totals.json
           The grader rejects an answer without this file, and nobody asked for it.
           The instructions name /app/total.json instead.
  note     tolerance 0.01 (line 13) in tests/test_outputs.py
           The instructions do not give this number.

1 problem, 1 note
```

A tolerance that the instructions omit is a note and not a problem, because some benchmarks keep it to themselves on purpose. Tolerances are read from the code of graders written in Python, and compared by what they mean: for `rel=0.01` the instructions have to say 1%, and for `abs=0.01` they have to say 0.01. A text that the grader insists on is a note too, because finding it may be the task.

## Options and exit codes

`grader`, `leaks` and `spec` accept several tasks at once and share these options:

| Option | Meaning |
|---|---|
| `-n N`, `--concurrent N` | Runs at the same time (default 4) |
| `--json` | Print the findings as JSON |
| `--strict` | Exit with 1 when there are notes too |
| `--keep FOLDER` | Keep the submissions and Harbor's logs |
| `--harbor COMMAND` | How to run Harbor, for example `--harbor "uvx harbor@0.32.0"` |
| `--repeat N` | Only for `grader`: how many times each solution runs (default 3) |

| Exit code | Meaning |
|---|---|
| 0 | No problems |
| 1 | At least one problem |
| 2 | A check could not be done. Docker may not be running, or the reference solution fails, so `leaks` and `spec` do not know the right answer. The other tasks still get their reports. |

| Status | Meaning |
|---|---|
| `ok` | As it should be |
| `note` | Worth a look. It may be on purpose. |
| `PROBLEM` | Right work is rejected, wrong work is accepted, or the agent can read what it should work out |
| `skipped` | Not checked, with the reason |
