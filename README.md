# foilcheck

Write [Harbor](https://harborframework.com/docs) tasks from a one-page brief, and check that their graders can be trusted.

In a Harbor task, an AI agent works in a container and a script grades the result. The grader can be wrong while every usual sign looks right. The reference solution scores 1 and an agent that does nothing scores 0, yet a wrong method also passes, or a right answer written another way fails.

foilcheck looks for those cases. Its main idea is the **foil**: a wrong method that looks right, kept as a script next to the right one. If the grader cannot tell them apart, the task does not measure what it says it does.

| Command | What it answers |
|---|---|
| [`foilcheck new`](docs/commands.md#foilcheck-new) | Writes a complete task from a brief |
| [`foilcheck grader`](docs/commands.md#foilcheck-grader) | Does right work score 1 and wrong work score 0, every time? |
| [`foilcheck leaks`](docs/commands.md#foilcheck-leaks) | Can the agent read the answer, the solution or the grader? |
| [`foilcheck spec`](docs/commands.md#foilcheck-spec) | Does the grader demand anything that the instructions omit? |

The checks run the real task with Harbor: its images, its list of artifacts and its grader. They use no language model of their own. They cost nothing and need no API key, unless the grader of the task calls a model.

## Install

You need Linux, Docker and [uv](https://docs.astral.sh/uv/getting-started/installation/). foilcheck runs on Python 3.11 or newer and Harbor on 3.12 or newer; uv downloads Python if it is missing. From a clone of this repository:

```bash
uv tool install harbor
uv tool install .
```

foilcheck has no other dependencies. It was tested with Harbor 0.25.0 and 0.32.0.

## Try it

The repository has two small tasks with invented data. In `night-shifts`, an agent adds up the hours that people worked while the clocks changed for daylight saving time. In `parcel-carriers`, it compares carriers whose raw on-time rates point the wrong way.

```console
$ foilcheck grader examples/night-shifts
night-shifts: 26 submissions graded by Harbor 0.32.0

Right work must score 1
  ok       the reference solution, 3 times
  ok       alternative skipped-hour, 3 times
  ok       JSON on one line
  ok       JSON keys in another order
  ok       numbers like 1.5E-1
  ok       numbers off by half of what the instructions allow

Wrong work must score 0
  ok       foil same-zone (hours: 10139.9167 instead of 10126.9167), 3 times
  ok       nothing at all
  ok       an empty file
  ok       an empty JSON object
  ok       every number set to 0
  ok       every number set to NaN
  ok       shifts wrong, the rest right
  ok       shifts too high, the rest right
  ok       hours wrong, the rest right
  ok       hours too high, the rest right
  ok       hours off by ten times what the instructions allow, the rest right
  ok       shifts missing, the rest right
  ok       hours missing, the rest right

No problems
```

`grader` takes two or three minutes for a task like this one, `leaks` and `spec` about half a minute.

Now break one thing. The foil of this task ignores the hour that the clocks skipped, and ends up 13 hours too high in a total of 10,127. A tolerance of 1% sounds strict. With it the reference solution still scores 1 and an empty submission still scores 0, but the grader can no longer tell the two methods apart:

```console
$ cp -r examples/night-shifts broken
$ sed -i 's/"abs": 0.01/"rel": 0.01/' broken/tests/test_outputs.py
$ foilcheck grader broken | grep -A 1 PROBLEM
  PROBLEM  foil same-zone (hours: 10139.9167 instead of 10126.9167): scored 1, 1, 1
           The grader cannot tell this method from the right one.
--
  PROBLEM  hours off by ten times what the instructions allow, the rest right: scored 1
           The grader allows more than the instructions say.
```

[docs/commands.md](docs/commands.md) explains each command, with the output of real runs.

## What shaped the commands

The plan was to read public tasks from Terminal-Bench and Terminal-Bench-Science, build a few small ones, and then write commands that speed up the work. The four commands were sketched at the start. Claude read the public tasks and built two small tasks with Harbor alone, which are not included here. The commands were written after that, and what went wrong with those tasks decided many of the details.

Those two tasks looked simple, and five things still went wrong. A right solution scored 0 because of an empty list in `task.toml`. The last digits of some expected values were guesses, and the tolerance hid the error. A tolerance was too narrow for another valid method. A right CSV was rejected for a space after a comma, and a contradictory one was accepted. `harbor lint` reported none of this. The details are in the [field notes](docs/field-notes.md), with links to similar repairs in Terminal-Bench.

`foilcheck grader` finds four of those five mistakes: the empty list and the contradictory CSV as problems, and the wrong digits and the rejected CSV as notes, which do not fail the run unless you add `--strict`. The narrow tolerance stays hidden unless the other method happens to land outside it.

The two tasks in [`examples/`](examples) came last, and were built with the commands. Both passed all three checks the first time. By then their data had already been changed, because of flaws that no command reports. The field notes list them.

The commands also ran on six tasks of Terminal-Bench 2.1 that were not written for them. That exposed four false alarms and two slow searches in foilcheck itself, which are fixed. One false alarm is left: a task says only that there is a database in `/app`, so `leaks` warns about a value in that database. `grader` also reports problems in the graders of three of those tasks. Some may be deliberate, and their authors have not been asked.

## What it does not find

- **A wrong reference.** The reference solution and the answer in a brief are taken as the truth. If both are wrong in the same way, every check passes.
- **Wrong methods that nobody thought of.** foilcheck tries your foils and a fixed list of damaged answers.
- **A tolerance that is a little too narrow or too wide.** If the instructions give a margin in plain words, `grader` tries errors of half and of ten times that size. Anything finer shows only when one of your alternatives lands outside, or one of your foils inside.
- **Deliberate cheating.** It does not attack the grader, replace the test tools or look for ways around the task. Most of the tools below do.
- **Whether a task is hard, realistic or new**, and whether its data show the trap that its description promises.
- **Unclear instructions.** The checks look for paths, names, numbers and certain phrases, and do not understand sentences. An unusual wording can hide a fault or cause a false alarm.
- **Some outputs.** Answers that are not JSON, CSV, TSV or one short line of text are only replaced by an empty file, and only searched for as a whole.
- **Partial credit.** Wrong work that earns only a part of the reward is a problem if it gets at least half of it, and more than the part of the answer that is right, within the errors that the instructions allow. With a single wrong field or row it is always a note.
- **Some leaks.** Years, numbers with fewer than four significant digits or with a decimal comma, texts with fewer than eight characters and whole numbers stored as raw bytes are not searched for one by one. Such short values are only found in a copy of a whole table or list with ten entries or more. It does not search scanned pages, Parquet and Feather files compressed with Gzip, Zstandard or Brotli, what your own base image already holds, other services, mounted volumes or anything downloaded while the agent works.
- **Large files.** `leaks` reads each file whole and does not open those over 50 MB. A 50 MB table takes about 2 GB of memory, and a compressed one can take much more.
- **Some tasks.** Tasks with several steps, Windows tasks and environments other than local Docker are not supported.

A clean report means that none of these checks found a problem. It does not prove that the grader is right.

It can also be wrong the other way. A field where any text or any value in a range is fine counts as unchecked. An order counts as free unless the instructions ask for one with words like *sorted* or *largest first*, even if the rows have to follow those of the input. A reference solution that earns less than 1 counts as a failure.

## Similar tools

- **Harbor** already has `harbor init`, `harbor lint` with static rules, `harbor check` for a review by a language model, and the `oracle` and `nop` agents, which submit the reference solution and nothing. foilcheck runs on top of it. `grader` also grades those two submissions, because the other verdicts mean little without them, and `leaks` also looks for copied tests and solutions, but in the built image.
- [**rlgate**](https://github.com/deepak-foundryai/rlgate) is the closest to `foilcheck grader`. It reads Harbor tasks and was made for code changes. It grades the reference solution and an empty submission five times each, looks for copies of the solution and the tests in the agent's container, and tries known cheats. An optional review with language models also writes wrong and alternative solutions.
- [**gradelint**](https://github.com/farming-labs/gradelint) tries general cheats on any task, such as a fake `pytest` in the agent's container. It also accepts your own wrong answers. It complements foilcheck well.
- [**envaudit**](https://github.com/aryanpatel-ctrl/envaudit) is much broader: leaks, damaged outputs, exploits, isolation and difficulty, partly with language models.
- [**nudi**](https://github.com/standardnormal-ai/nudi) and the [**hacker-fixer loop**](https://github.com/few-sh/harden-v0) send agents to break the grader. nudi also looks for valid work that the grader rejects, and the loop patches what it finds.

In December 2026, none of their READMEs mentions a search for rounded copies of an answer, or for copies inside archives and PDF files. rlgate and nudi do look in the history of git. Most of the other ideas exist elsewhere in another form. Keeping wrong solutions next to the right one is not new: gradelint has a folder for them, and so do programming contests, where a [Kattis problem package](https://www.kattis.com/problem-package-format/spec/legacy.html) keeps accepted submissions in one folder and wrong answers in another. envaudit also rewrites right answers, but as text replies for Inspect evals. rlgate also changes a text that the instructions never mention and grades again, but in the code of a solution. `harbor check`, rlgate and nudi look for such faults with language models.

## How it was made

The idea of the kit and the order of the work are mine. Claude Code, the coding agent by Anthropic, proposed the four commands, the name and the license, and I chose them from its options. It also built the tasks, the commands, the tests and these pages, and the commits name Claude as co-author. I audited the code. Other Claude agents, which had not written it, also reviewed it in several rounds and confirmed more than 90 faults. They are fixed, and each one has a test. Those agents did not review the last fixes. The history here starts from the finished version, so it does not show that work.

foilcheck is an independent project. It uses the public task format of Harbor and has no relation to Harbor, Terminal-Bench or Terminal-Bench-Science. The two example tasks were not submitted to any benchmark.

## Development

```bash
uv sync
uv run pytest -n 4            # a few minutes, without Docker
uv run pytest -n 2 -m harbor  # some of the same tests, with Harbor and Docker: an hour or more
```

Many tests damage an example on purpose and expect to be told. The first command uses a small stand-in for Harbor and Docker, [`tests/local.py`](tests/local.py), and it is the only one that GitHub runs. The documentation is tested too: its console examples run again, and the output is compared.

## License

[MIT](LICENSE). The data of both examples are invented, and the scripts that made them are next to their [briefs](examples/briefs).
