"""The command line."""

from __future__ import annotations

import argparse
import io
import json
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from foilcheck import __version__, grader, leaks, new, spec
from foilcheck.brief import Brief
from foilcheck.harbor import Harbor
from foilcheck.report import NOTE, OK, SKIPPED, Report
from foilcheck.task import FoilcheckError, Task


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="foilcheck",
        description="Create Harbor tasks from a one-page brief, and check their graders.",
        epilog="Exit code: 0 no problems, 1 problems found, 2 the check could not be done.",
    )
    parser.add_argument("--version", action="version", version=f"foilcheck {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    command = commands.add_parser("new", help="write a complete task from a one-page brief")
    command.add_argument("brief", type=Path, help="TOML file that describes the task")
    command.add_argument(
        "-o", "--output", type=Path, default=Path(), metavar="FOLDER",
        help="where to create the folder of the task (default: here)",
    )  # fmt: skip

    checks = argparse.ArgumentParser(add_help=False)
    checks.add_argument("task", nargs="+", type=Path, help="folder of a Harbor task")
    checks.add_argument("--json", action="store_true", help="print the findings as JSON")
    checks.add_argument("--strict", action="store_true", help="exit with 1 on notes too")
    checks.add_argument(
        "-n", "--concurrent", type=_positive, default=4, metavar="N",
        help="runs at the same time (default: 4)",
    )  # fmt: skip
    checks.add_argument(
        "--harbor", default="harbor", metavar="COMMAND", help="Harbor to use (default: harbor)"
    )
    checks.add_argument(
        "--keep", type=Path, metavar="FOLDER", help="keep the submissions and Harbor's logs here"
    )

    command = commands.add_parser(
        "grader", parents=[checks], help="does the grader tell right work from wrong work?"
    )
    command.add_argument(
        "--repeat", type=_positive, default=3, metavar="N",
        help="how many times each solution runs (default: 3)",
    )  # fmt: skip
    commands.add_parser(
        "leaks", parents=[checks], help="can the agent read the answer, the solution or the grader?"
    )
    commands.add_parser(
        "spec", parents=[checks], help="does the grader demand something the instructions omit?"
    )
    return parser


def _positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def _create(arguments: argparse.Namespace) -> int:
    folder = new.create(Brief.load(arguments.brief), arguments.output)
    print(f"Created {folder}. Next:")
    for check in ("grader", "leaks", "spec"):
        print(f"  foilcheck {check} {folder}")
    return 0


def _run_check(arguments: argparse.Namespace, folder: Path) -> Report:
    task = Task.load(folder)
    harbor = Harbor(arguments.harbor, arguments.concurrent, arguments.keep)
    if arguments.command == "grader":
        return grader.check(task, harbor, arguments.repeat)
    return {"leaks": leaks.check, "spec": spec.check}[arguments.command](task, harbor)


def main(argv: Sequence[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):  # a file name may not be UTF-8
        sys.stdout.reconfigure(errors="backslashreplace")
    arguments = _parser().parse_args(argv)
    try:
        return _create(arguments) if arguments.command == "new" else _check(arguments)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        return _give_up(error)


def _give_up(error: Exception) -> int:
    """Explain why something could not be done. Only a bug needs the traceback."""
    if not isinstance(error, FoilcheckError):
        traceback.print_exception(error)
    print(f"foilcheck: {str(error) or type(error).__name__}", file=sys.stderr)
    return 2


def _check(arguments: argparse.Namespace) -> int:
    """Check every task, even if one of them cannot be checked."""
    code = 0
    reports = []
    fine = {OK, SKIPPED} if arguments.strict else {OK, SKIPPED, NOTE}
    for folder in arguments.task:
        try:
            report = _run_check(arguments, folder)
        except Exception as error:
            code = _give_up(error)
            continue
        reports.append(report)
        if any(finding.status not in fine for finding in report.findings):
            code = max(code, 1)
        if not arguments.json:
            print(report.as_text(), end="\n\n" if folder != arguments.task[-1] else "\n")
    if arguments.json:
        print(json.dumps([report.as_dict() for report in reports], indent=2))
    return code
