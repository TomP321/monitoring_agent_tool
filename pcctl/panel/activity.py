"""Activity row rendering, filtering and retained rows."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from .. import journal
from .common import KINDS, ROW_LIMIT, Wire, number, stamp


@dataclass(frozen=True)
class Activity:
    """Rendered activity journal row."""

    clock: str
    day: str
    who: str
    description: str
    kind: str
    category: str
    focus: str
    error: str
    searchable: str
    text: str
    cwd: str
    duration: str


def activity_row(entry: Wire) -> Activity:
    """Render a journal row, preserving error and full detail text."""
    timestamp = stamp(entry.get("t"))
    who = journal.who(entry)
    kind = entry.get("agent") or who.partition(":")[0]
    if kind not in KINDS and kind != "manual":
        kind = "other"
    try:
        description = journal.describe(entry)
    except (TypeError, ValueError, KeyError, IndexError):
        description = str(entry.get("op") or "")
    focus = entry.get("focus")
    focus = " — ".join(str(focus[k]) for k in ("app", "title") if focus.get(k)) if isinstance(focus, dict) else ""
    error = str(entry.get("err") or "")
    details = entry.get("d")
    details = details if isinstance(details, dict) else {}
    full_text = next(
        (
            str(details[k])
            for k in ("cmd", "text", "message", "arg", "pattern", "query", "url", "desc")
            if details.get(k) is not None
        ),
        description,
    )
    ms = number(entry.get("ms"))
    return Activity(
        timestamp.strftime("%H:%M:%S") if timestamp else "—",
        timestamp.strftime("%Y-%m-%d") if timestamp else "",
        who,
        description,
        kind,
        journal.category(entry),
        focus,
        error,
        " ".join((who, description, focus, error)).casefold(),
        full_text,
        str(entry.get("cwd") or ""),
        f"{ms:g} ms" if ms is not None else "",
    )


def matches(
    row: Activity,
    chip: str = "all",
    show_reads: bool = False,  # noqa: FBT001, FBT002 - existing positional filter API
    agent: str | None = None,
    search: str = "",
) -> bool:
    """Test the current activity filters."""
    return (
        (not agent or row.who == agent)
        and (show_reads or row.category != "look")
        and (chip == "all" or (bool(row.error) if chip == "errors" else row.category == chip))
        and search.casefold() in row.searchable
    )


@dataclass(init=False)
class ActivityBuffer:
    """Track retained rows and return (removed from the front, appended) for the view."""

    limit: int
    rows: deque[Activity]
    pending: deque[Activity]
    pending_count: int
    paused: bool

    def __init__(self, limit: int = ROW_LIMIT) -> None:
        self.limit = max(1, limit)
        self.rows = deque()
        self.pending = deque(maxlen=self.limit)
        self.pending_count = 0
        self.paused = False

    def push(self, rows: Iterable[Activity]) -> tuple[int, list[Activity]]:
        """Append rows or buffer them while paused."""
        return push(self, rows)

    def set_paused(self, paused: bool) -> tuple[int, list[Activity]]:  # noqa: FBT001 - existing positional API
        """Update paused state and flush pending rows."""
        return set_paused(self, paused)


def trim(buffer: ActivityBuffer, incoming: int) -> int:
    """Remove the rows that exceed the retention limit."""
    removed = max(0, len(buffer.rows) + incoming - buffer.limit)
    for unused_index in range(removed):
        buffer.rows.popleft()
    return removed


def push(buffer: ActivityBuffer, rows: Iterable[Activity]) -> tuple[int, list[Activity]]:
    """Queue or append rows and report changes."""
    rows = list(rows)
    if buffer.paused:
        buffer.pending.extend(rows)
        buffer.pending_count += len(rows)
        return trim(buffer, len(buffer.pending)), []
    rows = rows[-buffer.limit :]
    removed = trim(buffer, len(rows))
    buffer.rows.extend(rows)
    return removed, rows


def set_paused(buffer: ActivityBuffer, paused: bool) -> tuple[int, list[Activity]]:  # noqa: FBT001 - existing filter API
    """Set pause state and flush the pending rows on resume."""
    buffer.paused = paused
    if paused:
        return 0, []
    rows = list(buffer.pending)
    buffer.pending.clear()
    buffer.pending_count = 0
    return push(buffer, rows)
