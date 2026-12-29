"""Collect findings and print them."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field

OK, NOTE, PROBLEM, SKIPPED = "ok", "note", "PROBLEM", "skipped"


@dataclass(frozen=True)
class Finding:
    section: str
    status: str
    what: str
    detail: str = ""


@dataclass
class Report:
    task: str
    command: str
    summary: str = ""
    findings: list[Finding] = field(default_factory=list)

    def add(self, section: str, status: str, what: str, detail: str = "") -> None:
        self.findings.append(Finding(section, status, what, detail))

    @property
    def problems(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.status == PROBLEM]

    def as_dict(self) -> dict:
        return asdict(self) | {"problems": len(self.problems)}

    def as_text(self) -> str:
        lines = [f"{self.task}: {self.summary}" if self.summary else self.task]
        section = None
        for finding in self.findings:
            if finding.section != section:
                section = finding.section
                lines += ["", section]
            lines.append(f"  {finding.status:<8} {finding.what}")
            lines += [f"           {line}" for line in finding.detail.splitlines()]
        notes, skipped = (
            sum(finding.status == status for finding in self.findings) for status in (NOTE, SKIPPED)
        )
        total = plural(len(self.problems), "problem").capitalize()
        total += f", {plural(notes, 'note')}" if notes else ""
        total += f", {plural(skipped, 'check')} skipped" if skipped else ""
        lines += ["", total]
        return "\n".join(lines)


def plural(count: int, noun: str) -> str:
    return f"{count or 'no'} {noun}{'' if count == 1 else 's'}"


def listed(items: Iterable[str], limit: int = 5) -> str:
    """`a, b, c and 4 more`, so that one finding stays readable."""
    items = list(items)
    shown = ", ".join(items[:limit])
    return f"{shown} and {len(items) - limit} more" if len(items) > limit else shown
