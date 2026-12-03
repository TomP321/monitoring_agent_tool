"""Pure recording list labels and identity."""

from datetime import date, datetime

from .common import Wire, stamp


def video_matches(video: Wire, agent: str | None = None, search: str = "") -> bool:
    """Test the recordings filter."""
    return (
        not agent or video.get("who") == agent
    ) and search.casefold() in f"{video.get('who') or ''} {video.get('name') or ''}".casefold()


def video_when(video: Wire, today: date | None = None) -> str:
    """`14:52` for a recording of today, `28 nov 21:32` for an older one."""
    timestamp = stamp(video.get("t"))
    if timestamp is None:
        return "—"
    today = today or datetime.now().date()
    months = ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")
    hour = timestamp.strftime("%H:%M")
    return hour if timestamp.date() == today else f"{timestamp.day} {months[timestamp.month - 1]} {hour}"


def video_key(video: Wire) -> tuple[object, ...]:
    """What makes a row of the recordings list look different."""
    return video["path"], video.get("bytes"), video.get("seconds"), video.get("active"), video.get("who")
