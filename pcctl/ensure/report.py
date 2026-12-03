"""Installation report state and entry recording."""

from dataclasses import dataclass, field


@dataclass
class Report:
    """Changes, problems and ordered output of one command."""

    quiet: bool = False
    check: bool = False
    changed: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    lines: list[tuple[str, str]] = field(default_factory=list)


def ok(rep: Report, what: str) -> None:
    """Record an already correct step."""
    rep.lines.append(("ok", what))


def change(rep: Report, what: str) -> None:
    """Record a change or proposed change."""
    rep.changed.append(what)
    rep.lines.append(("would fix" if rep.check else "fixed", what))


def problem(rep: Report, what: str) -> None:
    """Record an unresolved problem."""
    rep.problems.append(what)
    rep.lines.append(("PROBLEM", what))


def note(rep: Report, what: str) -> None:
    """Record an informational note."""
    rep.lines.append(("note", what))
