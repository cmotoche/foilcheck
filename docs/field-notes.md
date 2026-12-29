# Field notes

A coding agent, Claude, built every task and command described here. The README says who decided what. The notes are about two rounds of work. In the first one there were no commands yet, only a sketch of four, and two small tasks were built with nothing but Harbor 0.32.0. What went wrong in it decided many details of the commands. Those tasks are not in this repository, whose history starts with the finished version, so that round can be read about here but not checked. In the second one, the commands were used to build the two tasks in [`examples/`](../examples).

## First round: what went wrong

| # | What happened | Did `harbor lint` or the run say so? | What answers it now |
|---|---|---|---|
| 1 | The first run of a correct solution scored 0. `artifacts` was still empty in `task.toml`, so the grader never received the answer. | No. `harbor lint` had passed the task, and the run only printed a mean of 0. The reason was in the log of the grader. | `new` fills in the list. `grader` names the path that never arrives. |
| 2 | Some expected numbers were typed into the grader with more decimals than had been printed, so their last digits were wrong. | No. The reference solution still scored 1, because the tolerance hid the error. | `new` takes the answer from a file. `grader` lists numbers that are close to the solution's and not equal. |
| 3 | The first tolerance was too narrow for another valid method, which uses random numbers. It scored 1 in the one run that was tried, but in a simulation with 200 seeds it would have failed 26 times. | No. One lucky run looked like proof. | `grader` runs each method in `alternatives/` several times. It cannot try every seed. |
| 4 | A CSV with the right numbers was rejected when it had a space after each comma, or a byte-order mark at the start. The instructions forbade neither. | No. | `grader` writes the right answer in these and other ways. |
| 5 | A CSV with two rows for the same thing, first a wrong one and then the right one, was accepted. The grader kept the last row. | No. | `grader` repeats a row with other values. |

Two mistakes were made on purpose, to see who would notice:

- The output file was renamed in the instructions only. `harbor lint` passed and the reference solution scored 1. An agent that obeyed the instructions would have scored 0 every time. This is what `spec` looks for.
- The answer was saved in a file next to the input data. `harbor lint` passed, the reference solution scored 1 and an agent that does nothing scored 0, all as they should. Nothing pointed at the leak. This is what `leaks` looks for.

And some things had to be repeated:

- The output path was written in four files per task: the instructions, `task.toml`, the solution and the grader. The tolerances were written in two, and the names of the fields in three. With a brief, each of them is written once, apart from the scripts that solve the task.
- Each extra submission took a copy of the task folder, an edited solution, a run of about half a minute and a look inside a log. Most of that time was Docker waiting for two idle containers to stop.
- Searching for a leaked answer with `grep` is awkward. A short number turns up all over ordinary data, and a long one misses a rounded copy.

## Second round: building the examples with the commands

Both tasks passed `grader`, `leaks` and `spec` at the first attempt. By then their data had already been changed, because of the first three points below. The commands say nothing about those three, and they only showed when somebody looked at the numbers. `grader` does find the fourth:

- **The data did not show the trap.** The orders in `parcel-carriers` are random. According to its README, one carrier is the most punctual in every zone and another one the least. In four of the first six random seeds, chance broke that pattern. The task would still have worked, but the README would have been wrong. Printing the rate of each zone showed it, and no command does that.
- **One wrong method was partly right.** With another seed, the raw rate of one carrier was within the tolerance of the right one. The foil still fails with that seed, thanks to the other two carriers.
- **The answer was too round.** The first version of `night-shifts` added up to exactly 10267.25 hours, so an answer with two decimals was exact, and the tolerance was never put to the test. Another seed gave 10126.9167.
- **The tolerance depends on the wrong method.** Ignoring the clock change adds 13 hours to a total of 10,127, which is only 0.13%. A tolerance of 1%, which looks strict, would accept it. `grader` does find this one, because the wrong method is in `foils/`.

The examples also exposed a fault in `spec`. The instructions of `night-shifts` ask how many hours people worked, so the name `hours` counted as given even when the list of names was taken out. Now a plain word of a sentence is not enough.

After that, the three checks ran on six tasks of Terminal-Bench 2.1: `db-wal-recovery`, `log-summary-date-ranges`, `multi-source-data-merger`, `raman-fitting`, `regex-log` and `sqlite-db-truncate`.

## The same problems elsewhere

These are not beginner slips. The change logs that Terminal-Bench keeps in its public task folders describe the same repairs in reviewed tasks:

| Kind of repair | Examples |
|---|---|
| The grader accepted wrong work | [#2261](https://github.com/harbor-framework/terminal-bench/pull/2261) and [#2494](https://github.com/harbor-framework/terminal-bench/pull/2494), non-finite numbers; [#2459](https://github.com/harbor-framework/terminal-bench/pull/2459), overlapping breaks |
| The grader rejected right work | [#2304](https://github.com/harbor-framework/terminal-bench/pull/2304), spaces around a delimiter; [#2050](https://github.com/harbor-framework/terminal-bench/pull/2050), equivalent sizes |
| The instructions left something out | [#1742](https://github.com/harbor-framework/terminal-bench/pull/1742), a classification that the grader required; [#1627](https://github.com/harbor-framework/terminal-bench/pull/1627), a rule that only the answer key followed; [#2032](https://github.com/harbor-framework/terminal-bench/pull/2032), how strictly to follow the rules |
| The verdict could change between runs | [#2529](https://github.com/harbor-framework/terminal-bench/pull/2529), one slow run; [#2965](https://github.com/harbor-framework/terminal-bench/pull/2965), grading more than a week later |
| Reference values needed protection | [#1863](https://github.com/harbor-framework/terminal-bench/pull/1863) |
